// A draft can propose tokens, never bypass Qwen's prediction.
// The full continuous utterance is encoded in one native mtmd prompt.
#include "llama.h"
#include "mtmd.h"
#include "mtmd-helper.h"
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdint>
#include <cstring>
#include <memory>
#include <string>
#include <vector>
#include <cmath>
#include <sys/socket.h>
#include <stdexcept>
using namespace std;
using Clock = std::chrono::steady_clock;
using Tokens = std::vector<llama_token>;
static void quiet(ggml_log_level, const char *, void *) {}
// Keep cancellation and non-speech out of the hardware failure path.
struct Cancelled {};
struct Unfinished {};
static void require(bool ok) {
    if (!ok)
        throw runtime_error("local recognition");
}
struct Decoder {
    llama_model *model = nullptr;
    llama_context *ctx = nullptr;
    mtmd_context *audio = nullptr;
    const llama_vocab *vocab = nullptr;
    Decoder(const char *m, const char *proj, bool gpu) {
        llama_log_set(quiet, nullptr);
        mtmd_helper_log_set(quiet, nullptr);
        llama_backend_init();
        auto mp = llama_model_default_params();
        ggml_backend_dev_t cpu_devices[] = {nullptr};
        if (gpu)
            require(llama_supports_gpu_offload());
        else
            mp.devices = cpu_devices;
        mp.n_gpu_layers = gpu ? 99 : 0;
        model = llama_model_load_from_file(m, mp);
        require(model);
        vocab = llama_model_get_vocab(model);
        auto cp = llama_context_default_params();
        cp.n_ctx = 8192;
        cp.n_batch = 2048;
        cp.n_ubatch = 512;
        cp.n_threads = 5;
        cp.n_threads_batch = 5;
        cp.offload_kqv = gpu;
        cp.op_offload = gpu;
        ctx = llama_init_from_model(model, cp);
        require(ctx);
        auto mc = mtmd_context_params_default();
        mc.use_gpu = gpu;
        mc.print_timings = false;
        mc.n_threads = 5;
        audio = mtmd_init_from_file(proj, model, mc);
        require(audio && mtmd_get_audio_sample_rate(audio) == 16000);
    }
    ~Decoder() {
        if (audio)
            mtmd_free(audio);
        if (ctx)
            llama_free(ctx);
        if (model)
            llama_model_free(model);
        llama_backend_free();
    }
    Tokens tokenize(const string &s) const {
        Tokens v(s.size() + 4);
        int n = llama_tokenize(vocab, s.data(), s.size(), v.data(), v.size(), false, true);
        require(n >= 0);
        v.resize(n);
        return v;
    }
    int match(const Tokens &out, const Tokens &draft, int old) const {
        // Re-anchor on a suffix after an ASR discrepancy. Even a poor
        // anchor can only cost extra work: every draft token is checked.
        int last = std::min<int>(out.size(), 10);
        for (int n = last; n >= 1; --n) {
            if (n < 2 && out.size() > 6)
                break;
            int best = -1, score = 100000;
            for (int j = n; j <= int(draft.size()); ++j) {
                if (abs(j - old) > 32 && n < 4)
                    continue;
                if (abs(j - old) >= score)
                    continue;
                if (std::equal(out.end() - n, out.end(), draft.begin() + j - n)) {
                    best = j;
                    score = abs(j - old);
                }
            }
            if (best != -1)
                return best;
        }
        return -1;
    }
    int get(int i) const {
        auto logits = llama_get_logits_ith(ctx, i);
        require(logits);
        auto it = std::max_element(logits, logits + llama_vocab_n_tokens(vocab));
        require(std::isfinite(*it));
        return it - logits;
    }
    string run(const float *pcm, int n, const char *suggest, int limit, int block, int *stats,
               int peer) {
        require(pcm && n > 0 && n <= 16000 * 65 && limit <= 1200 && limit > 0 && block > 0 &&
                block <= 52);
        auto start = Clock::now();
        auto mem = llama_get_memory(ctx);
        require(mem);
        llama_memory_clear(mem, true);
        unique_ptr<mtmd_bitmap, decltype(&mtmd_bitmap_free)> bitmap(
            mtmd_bitmap_init_from_audio(n, pcm), mtmd_bitmap_free);
        unique_ptr<mtmd_input_chunks, decltype(&mtmd_input_chunks_free)> chunks(
            mtmd_input_chunks_init(), mtmd_input_chunks_free);
        require(bitmap && chunks);
        auto prompt = string("<|im_start|>system\n<|im_end|>\n<|im_start|>user\n") +
                      mtmd_default_marker() + "<|im_end|>\n<|im_start|>assistant\n";
        mtmd_input_text text = {prompt.c_str(), prompt.size(), true, true};
        const mtmd_bitmap *img = bitmap.get();
        require(mtmd_tokenize(audio, chunks.get(), &text, &img, 1) == 0);
        llama_pos past = 0;
        require(mtmd_helper_eval_chunks(audio, ctx, chunks.get(), 0, 0, 2048, true, &past) == 0);
        require(past >= 1 && (int)past + limit + block < 8192);
        auto next = get(-1);
        stats[0] =
            std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - start).count();
        stats[1] = past;
        stats[2] = 0;
        stats[3] = 0;
        stats[4] = 0;
        stats[5] = 0;
        Tokens out;
        Tokens draft = tokenize(suggest);
        // n_keep verified tokens are committed to the KV cache. The boundary
        // token is re-evaluated in the next batch; all unused suffix KV is removed.
        int cursor = 1;
        bool end = false;
        while (int(out.size()) < limit) {
            if (llama_vocab_is_eog(vocab, next)) {
                end = true;
                break;
            }
            if (peer >= 0) {
                char unused;
                if (::recv(peer, &unused, 1, MSG_PEEK | MSG_DONTWAIT) == 0)
                    throw Cancelled{};
            }
            out.push_back(next);
            int i = block > 1 ? match(out, draft, cursor) : -1;
            Tokens batch(1, next);
            if (i >= 0)
                for (int j = i; j < (int)draft.size() && int(batch.size()) < block; ++j)
                    batch.push_back(draft[j]);
            auto seq = llama_batch_get_one(batch.data(), batch.size());
            std::vector<int8_t> logits(batch.size(), 1);
            seq.logits = logits.data();
            require(llama_decode(ctx, seq) == 0);
            ++stats[2];
            stats[3] += batch.size() - 1;
            int keep = 1;
            for (int j = 0; j < int(batch.size()); ++j) {
                next = get(j);
                if (j + 1 == (int)batch.size() || batch[j + 1] != next ||
                    llama_vocab_is_eog(vocab, next))
                    break;
                out.push_back(next);
                ++keep;
                ++stats[4];
            }
            past += keep;
            if (keep < int(batch.size()))
                require(llama_memory_seq_rm(mem, 0, past, -1));
            cursor = (i >= 0 ? i : cursor) + keep;
        }
        if (!end || out.size() >= static_cast<size_t>(limit))
            throw Unfinished{};
        stats[5] = int(out.size());
        string value(out.size() * 128 + 1024, '\0');
        int len =
            llama_detokenize(vocab, out.data(), out.size(), value.data(), value.size(), true, true);
        require(len >= 0);
        value.resize(len);
        return value;
    }
};
extern "C" Decoder *create_asr(const char *model, const char *proj, int gpu) {
    try {
        return new Decoder(model, proj, gpu != 0);
    } catch (...) {
        return nullptr;
    }
}
extern "C" void close_asr(Decoder *model) { delete model; }
extern "C" int decode_asr(Decoder *model, const float *pcm, int count, const char *forecast,
                          int limit, int block, int *stats, char *out, int capacity, int peer) {
    if (!model || !pcm || !forecast || !out || capacity <= 0 || !stats)
        return -1;
    try {
        string s = model->run(pcm, count, forecast, limit, block, stats, peer);
        if (int(s.size()) >= capacity)
            return -2;
        std::memcpy(out, s.data(), s.size());
        out[s.size()] = 0;
        return s.size();
    } catch (const Cancelled &) {
        return -4;
    } catch (const Unfinished &) {
        return -3;
    } catch (...) {
        return -5;
    }
}
