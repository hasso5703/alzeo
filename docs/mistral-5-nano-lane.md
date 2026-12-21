# The Mistral 5 Nano lane

Mistral's `NemoChonk-Nano-95B-A7B-Preview` (Mistral 5 Ecosystem Open-Weight License) on one DGX
Spark: 95.2B parameters, 6.7B active per token, 1,048,576 tokens of context, text and images in,
text out, tool calls and reasoning effort `low`/`high`/`max` (`high` unasked; the model's own settings refuse any other,
and its reasoning cannot be switched off). Served as `mistral-5-nano` on the text
lanes' port, behind the proxy and the box's key, OpenAI and Anthropic dialects alike.

It is the box's **agent lane**, at the recipe's own shape: sixteen requests at once and the model's whole
window of 1,048,576 tokens. The sixteen share a pool and the window is the most one of them may hold; what
agents hold is a fraction of it (see "What it did under real agents").

## Why this lane needs a fork, and why that fork is patched

Mistral's reference engine for the model is its own vLLM fork
([mistral/Mistral5-NemoChonk-Preview](https://github.com/mistral/Mistral5-NemoChonk-Preview)), and
that fork supports Hopper (sm_90) and the datacenter Blackwells (sm_100/103) only. The DGX Spark's
GB10 is **sm_121**: it has no `tcgen05`, so the fork's Blackwell MoE kernel — a CuTe-DSL W4A8
kernel — cannot run at all.

The lane follows the community recipe
[tonyd2wild/Mistral5-NemoChonk-Nano-DGX-Spark](https://github.com/tonyd2wild/Mistral5-NemoChonk-Nano-DGX-Spark)
(Apache-2.0), whose combined patch is vendored here at `lanes/mistral-5-nano/all_patches.diff`
(+446 −27 across 11 files) and pinned by its sha256, against the fork at `16916ca8d8`. It

- sends GB10 down the **Hopper route with Humming's SM12x kernels** (`moe_backend="humming"` on the
  SM12x family, `Mxfp4MoEMethod` for the packed experts, sparse MQA on its Triton kernels), since
  Humming is the only MoE backend that implements the experts' clamped ReLU²;
- fuses the MTP draft decode into **one CUDA graph**;
- adds **opt-in online quantization** at load (`VLLM_ML5_ONLINE_INT4` / `MXFP8` / `NVFP4`), which is
  what the unit's `VLLM_ML5_*` env turns on;
- runs the MoE activation in a bit-exact Triton kernel and lowers the `prompt_logprob` warmup's
  memory.

Nothing is compiled on the box: the fork is installed editable on the precompiled aarch64 CUDA 13.2
kernels the model card pins (`5443de9e97`; its `_C` carries sm_120 SASS, which runs on sm_121).

## Why this image

The fork wants torch 2.14.0 and FlashInfer 0.7.6.post1 with its sm121a JIT cache for aarch64. The
`vllm/vllm-omni` nightly the recipe names has exactly those, plus `humming-kernels` and
`nvidia-cutlass-dsl`, so the lane pulls that image **by its arm64 manifest digest** and builds the
engine on top of it: `lanes/mistral-5-nano/Dockerfile` takes the fork at its pinned commit, applies
the patch, makes a venv with `--system-site-packages` on the base's own packages, and installs the
fork editable on the precompiled kernels under `lanes/mistral-5-nano/constraints.txt` so nothing
under it is upgraded. The image is `qwen38-mistral-5-nano-engine:<fork commit 12>-<patch sha 12>`
— its name says which fork and which patch are inside it, so a pin that moves names an image that
has to be built again, exactly as a digest-pinned base does for every other lane. Nothing of the
fork is on the host: the unit is a `docker run` of a pinned image, like every other lane here. (The
first cut of the lane kept the fork, its patches and the venv in `~/.config/qwen38/mistral-5-nano-work`
and mounted them at `/work` with the image's entrypoint overridden. Building them as root into a
layer is what git's "dubious ownership" and pip's cache ownership complained about on the host, and
the image is the house's shape anyway, so the folder, the override and the two failures went with
it.)

The build proves the engine it made: it asserts the fork is the `vllm` that imports (`/src/vllm`, not
the image's own) and that the precompiled `vllm._C` is in the checkout. `vllm --version` is *not* run
there: a build container sees no GPU and vLLM refuses to infer a device type without one (its own
`RuntimeError`, measured building on this box, 2026-12-20), so the installer runs the CLI after the
build, with the GPU.

Six things the model card's own install does not cover, each said in the recipe, the unit or the
installer:

1. the patches above, applied in the build and pinned by their sha256;
2. this base image, for the torch and FlashInfer the fork wants;
3. `VLLM_MAIN_CUDA_VERSION=13.2` beside `VLLM_USE_PRECOMPILED=1`, so the build takes the aarch64 cu132 wheel;
4. `PYTHONPATH=/src`, else the image's own vLLM wins over the editable install (the image's `ENV` says it and the unit says it again, so the command reads whole);
5. `VLLM_PLUGINS=""`, else the vllm-omni and LMCache plugins in the image load;
6. `--mm-encoder-attn-backend TORCH_SDPA`: the precompiled FlashAttention for the 30-layer vision
   encoder is PTX built by CUDA 13.2 while this box's driver is CUDA 13.0, which fails with
   `cudaErrorUnsupportedPtxVersion`.

## The shape: sixteen requests, the whole window

| | the lane | the recipe's default |
|---|---|---|
| `--gpu-memory-utilization` | **0.85** | 0.75 |
| `--max-model-len` | 1,048,576 | 1,048,576 |
| `--max-num-seqs` | 16 | 16 |
| `--max-num-batched-tokens` | 8,192 | 8,192 |
| MTP draft tokens | 3 | 3 |
| the container's cap | `--memory 116g` | none (long-lived container) |
| the quantization | E32: INT4-g32 + MSE clip on the GDP projections, dense FFNs, shared experts, MTP linears and `lm_head`; MXFP8 kept on SparseMQA and the latent MoE projections | same |

The lane first ran with a smaller window and fewer requests (524,288 tokens, twelve) at 0.90, counted against
the pool: the engine reported **8,335,245 tokens of KV pool** (50.61 GiB) and "Maximum concurrency for
524,288 tokens per request: **15.90×**" (`kv_cache_utils.py:1200`, 2026-12-20), so twelve whole windows fitted
with a quarter of the pool spare. That counted the wrong thing. Sixteen whole windows are 16,777,216 tokens,
twice any pool this GPU can hold beside 54.63 GiB of weights, and no requests hold whole windows: the pool
is shared by what each request holds, its prompt and the answer so far. The sixteen are a ceiling on how many
run at once, as in the recipe (whose own boot at 0.75 reported 5,060,578 tokens, five windows, for the same
sixteen), not a reservation. The model's whole window is what one request may reach, and one whole window fits
the pool with six to spare.

What the pool actually held, over 110 samples of the engine's own log at 0.90 (2026-12-20, 17 minutes, up to
eleven requests running, none waiting, no preemptions): its usage peaked at **7.7%**, about 640,000 tokens, which
is about 80,000 for each of eight running requests.

And 0.90 was too much. The engine's own line said `keeping 3.32 GiB of free device memory out of the KV
cache`, which is 0.3 GiB above the keepalive proxy's memory floor of 3.0 GiB (`PROXY_MEM_FLOOR_GIB`): when
ten agents ran at once, MemAvailable went under it and the proxy stopped all ten generations and refused new
ones for a minute. A hundredth of the share is about 1.22 GiB on this box, so **0.85** gives back about 6 GiB
and leaves a pool of about 7.3M tokens, seven whole windows (projected from the 0.90 boot; the first boot at
0.85 reports the real figure on its `GPU KV cache size` line). The share is the box's to move, as on the
[Qwen3.8 Flash-Next FP4-Local lane](flash-local-lane.md). The installed unit's share outranks the installer's
pin, so a box that ran at 0.90 keeps it until a run is given the share:

```bash
cd ~/dgx-spark-qwen38 && MISTRAL_5_NANO_MEMORY_SHARE=0.85 ./lanes/install-mistral-5-nano.sh --units-only   # then restart or Load the lane
```

0.5 to 0.92, one to four decimals, refused by name before anything is fetched; the unit's
`garbage_collection_threshold` follows the share, `(share − 0.04)` over the ceiling of 0.95, for the
reason `flash-local-lane.md` gives — a collection that lands inside a CUDA graph capture is refused by
CUDA and the boot dies after its memory check has passed. A Load from the cockpit, which carries
none of your environment, keeps the share the installed unit already names.

What the recipe measured, on its own box and with its own 0.75 and 1M shape (its `results/concurrency`,
2026-12-17; this repo has not re-measured them, and they are upstream's until this box runs them):

| Users at once | Aggregate tok/s | Per-user tok/s | TTFT median (s) |
|---|---|---|---|
| 1 | 60 | 72 | 0.36 |
| 4 | 126 | 37 | 0.53 |
| 8 | 168 | 25 | 0.67 |
| 16 | 220 | 16 | 0.84 |

Weights in memory 53.9 GiB with the MTP head (58.1 GiB stock); GSM8K-300 294/300, ahead of stock's
291/300; 17/17 functional checks; needle retrieval PASS at 131K and 523K.

### What this box recorded of its own boot

The first run, 2026-12-20, at the lane's first shape (0.90, 524,288 tokens, twelve requests, E32; the lane now
runs 0.85, 1,048,576 and sixteen, and its first boot at that shape is not recorded here yet):

| | |
|---|---|
| started to answering | **202 s**, of which 49.7 s reading the weights (`default_loader.py:581`) |
| weights in memory | **54.63 GiB** with the MTP head |
| KV pool | **50.61 GiB**, **8,335,245 tokens**, "Maximum concurrency for 524,288 tokens per request: 15.90×" |
| the drafter | mean acceptance length **1.88 to 2.65** over the requests it carried, 29 to 55 % of drafted tokens accepted |
| the quantization, as the engine said it | `VLLM_ML5_ONLINE_INT4=1 (g32): loading unscaled DeltaNet and latent-MoE projections as online INT4 asym W4A16 instead of serving them`, `Quantized the lm_head to int4_per_group_32_asym … HummingLinearKernel`, `Using indexed gemm for humming moe`, the experts on `HummingIndexedExperts [w=float4e2m1]` — and `Routed MoE side stream not used: the routed experts are HummingIndexedExperts, not FlashInfer's CuTe-DSL experts`, which is the fork's whole point in one line |

None of that is a speed figure: the box carried a handful of requests, not a benchmark, so the
concurrency table above stays the recipe's until this box runs its own.

### What it did under real agents

Up to a dozen agent requests at a time from another machine on the network (192.168.1.10), the same afternoon
(2026-12-20, at the first shape):

- **The KV pool was never the limit.** 110 samples of the engine's log: usage peaked at 7.7% (about 640,000
  tokens), up to eleven requests running, none waiting, no preemptions. The pool is what the prefix cache lives in
  as much as what requests hold.
- **The proxy's memory floor was.** At 0.90 the box had 3.8 to 4.6 GiB of MemAvailable idle, and 3.0 GiB (the
  floor) at ten generations beside a parallel test run: ten generations stopped, new ones refused for 60 s. The
  margin, not the test run, is the finding: 0.3 GiB above the floor leaves a box nothing to spend. That is what
  moved the share to 0.85.
- **The prefix cache served 91% of the prompt tokens** (12.2M of 13.4M since the boot), the engine's counter,
  which is what the cockpit shows as "Prompt tokens from the cache". 253 requests averaged 50,509 prompt
  tokens and computed 3,806 of them; the median computed 1 to 2 thousand. Three things set the rest, tested
  against a unique 8,640-token prompt through the proxy:
  - The cache keeps whole blocks of **1,408 tokens** (the engine sets that block size so an attention page is not
    smaller than the Gated DeltaNet's state page), so a request recomputes its tail past the last whole block:
    8,448 of 8,640 tokens came from the cache on the second send, six blocks.
  - **The effort is part of the prompt.** The same text at `low` after `high` found 0 tokens cached, so changing
    the level mid-session re-reads the whole conversation. `chat_template_kwargs` and the top-level
    `reasoning_effort` render the same request (8,448 cached either way), and the proxy's map (`medium` to `high`,
    `xhigh` to `max`) shares caches between the names that land on one level.
  - **Anything that changes at the start of the prompt loses the rest**: one word added in front found 0
    cached, 40 words added at the end still found 8,448.


## Installing, loading, removing

```bash
./lanes/install-mistral-5-nano.sh              # base image, engine, checkpoint, unit, proof
./lanes/install-mistral-5-nano.sh --prepare    # the engine image alone: no sudo, no unit
./switch-model.sh mistral-5-nano               # or Load on Mistral 5 Nano in the cockpit's Lanes view
./lanes/install-mistral-5-nano.sh --uninstall  # the unit goes; the checkpoint and the images are kept, said
```

Its first Load pulls the base image (about 30 GB), builds the engine on it (about 33 GB all
together), and fetches the checkpoint (about 64 GB: the four `consolidated-*.safetensors` shards and
`tekken.json`, each checked against `lanes/mistral-5-nano/weights.sha256`; a file that does not hash
to its pin is deleted and fetched once more, and refused on the second failure). A 64 GB DGX Spark is
refused before anything is downloaded.

vLLM's compile cache, FlashInfer's, Triton's, torch.compile's and the CUDA JIT's are this lane's own
folder, `~/.config/qwen38/mistral-5-nano-cache/{vllm,flashinfer,triton,inductor,nv}`, mounted and
named in the unit, so a boot after the first computes nothing again. The first boot fills them; the
ones after it do not.

## What its clients are told

opencode and pi get the lane's own pair, `959,000` tokens of prompt and `64,000` of answer, from
`clients/oc-limits.sh` — the whole window, 1,048,576 tokens, less the worst agent step and the answer — and on OpenCode 2
the limit triple `oc-fit-limits.py` derives from it, with the global compaction point kept under it.
The picker offers the three levels the model takes, `high` (its default) first, then `low` and `max`.
Those are written in the house's shape, `chat_template_kwargs.reasoning_effort`, because every tool
that reads a lane's levels reads them there; this engine reads its effort at the top of the request
and hands that block to the tekken template, which knows no such keyword, so the proxy moves the
level to the top for it (`servers/keepalive-proxy.py`, `mistral_nano_effort`), as it does on the
DeepSeek V4.1 lane's engine. pi sends its own ladder, mapped onto the model's three by
`clients/pi-gen.py`; the fourth thing it would offer, "off", has nothing to turn off.

## Live numbers

The lane reports through the cockpit's telemetry as every other engine does — its load, its KV cache
and its acceptance on `/api/state`, the boot milestones in its card, its /metrics and `/v1/loads`
reads and the deprecated `/get_load` fallback the cockpit already negotiates. Nothing about the
telemetry API is lane-specific and nothing here changes it.

## What it does not have

- **No key of its own.** The fork loads no middleware of ours, so the engine listens on 127.0.0.1
  alone, whatever `ENGINE_BIND` says, exactly as the DeepSeek V4.1 lane's does; the proxy on :30001
  asks the box's key before anything reaches it. Do not expose the engine's port.
- **Not a 64 GB box lane.** 63.3 GB of weights plus a 5 GiB drafter: refused there, like
  Ornith 1.5 122B.
- **Not sixteen whole windows.** The pool does not hold 16 × 1,048,576 tokens, only what the requests hold
  (about 7.3M tokens at 0.85, projected). When enough long prompts overlap, the engine queues the last of them
  or preempts one instead of failing it, and every agent's speed drops as more run (the checkpoint's card
  measured 25 tok/s to each of eight and 16 each at sixteen). Watch the cockpit's KV usage; if prompts of several
  hundred thousand tokens become routine, the pins are `MISTRAL_5_NANO_SEQS` and `MISTRAL_5_NANO_MAXLEN` in
  `lanes/install-mistral-5-nano.sh`. The recipe measured one 1,048,085-token prompt passing at 0.75 with
  22.2 GiB of MemAvailable left, 810 s to its first token.
- **Not benchmarked here.** The concurrency table and the GSM8K and needle figures above are the
  recipe's, on its box and its shape. What this box has measured of itself is its boot alone; a
  concurrency sweep of its own, and one real agent session, are owed.

## Sources

- The model: [mistralai/NemoChonk-Nano-95B-A7B-Preview](https://huggingface.co/mistralai/NemoChonk-Nano-95B-A7B-Preview),
  at revision `8b1fcd46eae2`, under the Mistral 5 Ecosystem Open-Weight License.
- The engine: [mistral/Mistral5-NemoChonk-Preview](https://github.com/mistral/Mistral5-NemoChonk-Preview)
  at `16916ca8d8` (Apache-2.0), on the precompiled kernels at `5443de9e97`.
- The patches, scripts and measurements: [tonyd2wild/Mistral5-NemoChonk-Nano-DGX-Spark](https://github.com/tonyd2wild/Mistral5-NemoChonk-Nano-DGX-Spark)
  at `340d87d` (Apache-2.0, © Tech2wild), vendored at `lanes/mistral-5-nano/` and pinned by sha256.
  The vendored `all_patches.diff` contains short excerpts of Mistral's fork as diff context, nothing
  else, as its `NOTICE` says.
