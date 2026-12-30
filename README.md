<a id="alzeo-one-command-turns-a-dgx-spark-into-a-private-ai-server"></a>

# Alzeo

One command turns a DGX Spark into a private AI server.

<p align="center"><a href="https://alzeo.ai">Website</a> · <a href="docs/README.md">Documentation</a> · <a href="https://github.com/hasso5703/alzeo/releases">Releases</a> · <a href="https://github.com/hasso5703/alzeo/discussions">Discussions</a></p>

<p align="center"><a href="CONTRIBUTING.md"><img src="https://img.shields.io/badge/pull%20requests-welcome-brightgreen?style=for-the-badge" alt="Pull requests welcome"></a></p>

<a id="alzeo-gb10-engine-quality-first"></a>

## Alzeo GB10 Engine: quality first

[Mistral 5 Nano](docs/mistral-5-nano-lane.md) runs on one 128 GB Spark at **60.68 tok/s** for one stream, twice
Mistral's preview engine (29.49 tok/s), with up to **1M tokens per request** and **32 requests** at once. One click in
the cockpit loads it.

- **Lossless speed, zero extra quantization.** The model keeps Mistral's original weights and precision. Only the MTP
  drafter is quantized, and the full model verifies every token it proposes.
- **Built for GB10 and for this model.** Our own CUDA kernels on top of Mistral's vLLM fork, and deeper speculative
  decoding that the full model verifies.
- **Measured, not claimed.** Both engines ran with the GPU capped at 2,000 MHz, and every speed number comes with
  quality checks against Mistral's engine: [the evidence](docs/mistral-5-nano-evidence.md).
- **On [Spark Arena](https://spark-arena.com/benchmark/48ba4499-7a53-4af8-8e51-85d1ced41599), the community leaderboard of DGX Spark runs.**
  112 tok/s with two requests and 187 with ten on a 16K context, GPU clock uncapped.
  [All 28 cases and the raw results](docs/mistral-5-nano-evidence.md#spark-arena-25-december-2026).

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/img/tour-still.webp">
    <img src="docs/img/tour.webp" width="270" alt="The cockpit in ten seconds (a still for a reader who asks for less motion): a laptop and a phone driving the box, the live memory, a coding agent whose test passes, an image and a video made on the box, the rack of lanes">
  </picture>
</p>

<a id="see-it-in-49-seconds"></a>An older tour: [a 49-second video of the cockpit](https://github.com/user-attachments/assets/dce6294e-4fbd-4337-a0e6-360d552eaf29), filmed on 17 October 2026, when
the project had seven lanes and was named dgx-spark-qwen38. Everything in it ran on one DGX Spark: the agent wrote
its service and ran its test on the 27B, Qwen-Image 2.1 made the image and MiniMax-H3 the video with its sound. The
cockpit and the lanes have grown since.

<details>
<summary>What the tour shows, scene by scene</summary>

1. "Your own AI lab. In one box.": the title.
2. "One command.": a terminal runs the install command of the time, and the installer's lines scroll by: the pinned serving image, the 27B's checkpoint (22 files, 21.9 GB), the systemd service, the keepalive proxy on :30001, the engine serving RadixArk/Qwen3.8-27B-NVFP4, the cockpit, then the image, video, Kolibri, Nemotron and Nemotron Super lanes, and "Installed, verified, and enabled at boot."
3. "Drive it from any screen.": the cockpit's Now view, on a laptop and on a phone.
4. "Every gigabyte. Live.": the unified memory, read live from the box: about 103 of 121.6 GiB in use, the 27B's weights and KV pool holding 86.7 GiB of it, and about 18 GiB available, 15 above the 3 GiB floor.
5. "A coding agent. 100% local.": in the cockpit's Agent view, the agent on the 27B is asked for a small FastAPI service with a /health endpoint and a pytest test, and to run the test; it writes both files and the test passes, sped up as a pill in the corner says. Four clients are named: opencode, Claude Code, Hermes and pi.
6. "Images. On your box.": the Image view makes a picture in 40 steps, a neon sign reading LOCAL AI over a wet city street at night.
7. "Video too. No cloud.": the Video view makes a clip with its sound, sped up (a pill says 26 min of real time), a fox running through a snowy forest.
8. "7 AI lanes. One cockpit.": the seven lanes of the time, from Qwen3.8 27B to MiniMax-H3.
9. "dgx-spark-qwen38": the project's name then, open source, MIT, a one-line install, on an NVIDIA DGX Spark and an ASUS Ascent GX10.

</details>

## About

<a id="in-detail"></a><a id="the-cockpit-installed-by-default"></a>

Alzeo installs, pins and proves a private AI server on an NVIDIA DGX Spark, for whoever wants their models on their
own desk: a DGX Spark with 128 GB of unified memory, a 64 GB DGX Spark with the lanes that fit it, or another GB10
box such as the ASUS Ascent GX10, the box it is measured on.

- **Twenty-four lanes** of text, vision, images, video with sound, speech, OCR and embeddings. The engine lanes take
  turns on the GPU. Choose **Load** in the cockpit to change models. Its steps name any service that has to stop first.
- **OpenAI- and Anthropic-compatible APIs** for every text lane, through a keepalive proxy built for agent clients:
  opencode, Claude Code, pi, Hermes, LiteLLM and the SDKs point at the box instead of a cloud.
- **A cockpit** in the browser, from a laptop or a phone: what holds the memory, the lanes, an Agent view, and views
  to make images and videos, transcribe speech and read documents.
- **Private.** The models run on the box: no prompt, image or video leaves it, unless you pick one of opencode's
  hosted models yourself in the Agent tab ([what an agent sends](docs/agents-and-network.md)).
- **Proven at each release.** Images by digest, checkpoints by revision, the lane that serves proved by a real
  generation before the install ends, and real clients run on real lanes before a release is published.

<a id="quickstart"></a>

## Quick start

```bash
curl -fsSL https://get.alzeo.ai | bash
```

- **The box**: a DGX Spark or another GB10 box on stock DGX OS, with its Docker CE and NVIDIA Container Toolkit.
- **Disk space** depends on the lanes you use. On a new 128 GB box the default Qwen4 35B-A3B setup downloads
  about 64 GB. Allow about 2061 GB of disk for `--all-weights`, including Nano's build space.
  [Check space for individual lanes](docs/install.md#free-disk).
- **You, not root**: run it in a terminal on the box or over SSH, with no `sudo` in front; it asks for your password
  once, for its own `sudo` steps.

Its last lines give the cockpit's address, `http://<address>:30090` (`http://localhost:30090` on the box's own screen)
and a sign-in code of eight digits, valid once for 10 minutes; the API key in `~/.config/qwen38/api-key` signs in too,
and `~/dgx-spark-qwen38/dashboard/cockpit-code.py` gives another code. get.alzeo.ai is only a redirect to get.sh on
GitHub: to trust GitHub alone, run `curl -fsSL https://raw.githubusercontent.com/hasso5703/alzeo/main/get.sh | bash`.

<a id="on-a-64-gb-dgx-spark"></a>On a 64 GB DGX Spark the same command installs the lanes that fit it and serves Nemotron 3.5 Bolt: [On a 64 GB DGX Spark](docs/install.md#on-a-64-gb-dgx-spark).

<a id="️-the-gb10-unified-memory-trap-read-this-before-changing-anything"></a>The GB10 unified-memory trap: SGLang's accounting misses 25-40 GB of transient allocations, and a pool pushed to zero freezes the box until a power cycle. Read [the unified-memory trap](docs/gb10-memory.md) before changing anything.

<a id="your-choices-and-how-they-combine"></a>Every requirement, what a run installs, what an update does and every choice: [Install and update](docs/install.md).

## Now building

**Available today**

- [Recipes (beta)](docs/cockpit.md#preview-a-recipe) lets you compare the built-in 27B and
  Flash-Next profiles before a download. Check whether this Spark lists the engine image
  and model revision, then copy the selection to another cockpit. Your model keeps running.
- [Mistral 5 Nano](docs/mistral-5-nano-lane.md) has run on [Alzeo's GB10 Engine](docs/mistral-5-nano-building.md)
  since v1.70.0. [Codex CLI text sessions](docs/mistral-5-nano-lane.md#text-and-tool-results-on-the-responses-api)
  have worked through the proxy since v1.73.10. In these sessions the proxy now shortens
  [long connector names](docs/mistral-5-nano-lane.md#long-connector-names-in-codex-cli)
  to fit Nano's 64-character limit and restores them in replies (v1.73.11).
- [Machine suggestions](docs/cockpit.md#machine-suggestions) can flag sustained GPU heat and
  memory safeguards worth checking. Open a card to review the setting or dismiss it.
  With GPU lanes and both CPU embedding lanes stopped, [check the model file cache](docs/cockpit.md#check-model-cache)
  and choose whether to ask Linux to release clean pages for one eligible model.
- The [reasoning loop guard](docs/clients.md#what-the-guard-checks) checks all 17 text lanes by default
  when Chat streams reasoning separately. It also checks Messages on the 11 non-SGLang lanes.
  A stop affects one request. Check the last completed action before
  [asking your client to resume](docs/clients.md#when-a-client-reports-a-reasoning-loop).
- [Muse Glimmer 1.5 30B](docs/muse-glimmer-lane.md) has been available on 128 GB Sparks since v1.72.0.
  [@erikvullings](https://github.com/erikvullings) contributed [the NVFP4 lane](https://github.com/hasso5703/alzeo/pull/107).
- In v1.75.0, open [Multi-Spark (beta)](docs/multi-spark.md) to see this Spark and its paired machines.
  Enable controls on both Sparks, then request access and approve it on the receiving Spark.
  You can start Qwen on one Spark and Nano on another from the same cockpit.
  Each model runs on its own GPU.
  A switch waits for active requests to finish by default.
- [v1.73.12](https://github.com/hasso5703/alzeo/releases/tag/v1.73.12) guards against starting 27B
  or Flash-Next with the wrong chat template after an interrupted update.
  It also fixes an [Agent tab issue](https://github.com/hasso5703/alzeo/security/advisories/GHSA-p2j5-33x2-j6jj)
  that could return the box's API key to a signed-in session. Back up any custom 27B chat template
  before [updating Alzeo](docs/operations.md#upgrading-from-an-earlier-version).

**In development and testing**

| Project | What we are checking |
|---|---|
| [Nano performance and quality](docs/mistral-5-nano-evidence.md) | Comparing individual kernels and the full engine with Mistral's reference on the same weights. We check speed, numerical differences and task scores separately. |
| [Reasoning loops](docs/clients.md#which-streams-can-stop) | Checking how quickly engines free a stopped request and how to distinguish a loop that changes wording from a legitimate repetitive task. |
| [Loading large models](https://github.com/hasso5703/alzeo/pull/134) | Measuring startup time and peak memory with different ways of reading Nemotron 3.5 Super VL and Muse Glimmer weights. |
| [Multi-Spark field tests](docs/multi-spark.md#connect-two-to-eight-sparks) | We tested with one physical GB10 and simulated peers. If you have two to eight Sparks, [tell us how pairing and switching went](https://github.com/hasso5703/alzeo/discussions/45). |
| Granite Docling V2 | Working on a second engine for the OCR lane to read page layouts, tables, formulas and pictures. |

## Coming next

These are plans, with no release dates yet. New lanes need measurements on the reference box before release.
[Contributions](CONTRIBUTING.md) and reports from other Spark owners are welcome.

| Model | Status | What it will bring |
|---|---|---|
| [**Nemotron-Labs Cascade 3**](https://huggingface.co/nvidia/Nemotron-Labs-Cascade-3-30B-A3B) (NVIDIA, 30B MoE with 3B active) | ![Status: planned](https://img.shields.io/badge/status-planned-blue?style=for-the-badge) | A lane for coding and agents, built for its combination of Mamba, MoE and attention, with tool calling and a 1M-token context, measured on the reference box before it ships. |
| [**Qwen4 35B-A3B FP4-Local**](https://huggingface.co/nvidia/Qwen4-35B-A3B-FP4-Local) (NVIDIA, 35B MoE with 3B active, text and images in) | ![Status: planned](https://img.shields.io/badge/status-planned-blue?style=for-the-badge) | NVIDIA's own mixed 4-bit and 8-bit build of a model Alzeo already serves, distilled to stay close to the original: 34 GB of weights, and at most 1 point under it on the six benchmarks of its card. Measured against today's Qwen4 35B-A3B lane before it ships. |
| **GLM-5.3-Flash** (Z.ai, 321B with 18B active) | ![Status: planned](https://img.shields.io/badge/status-planned-blue?style=for-the-badge) | Evaluate a 3-bit build on one Spark and an experimental NVFP4 setup across two. |
| **LFM3-Audio-2B** (Liquid AI, speech in and out) | ![Status: studying](https://img.shields.io/badge/status-studying-yellow?style=for-the-badge) | Spoken questions and spoken answers, once an engine serves its speech output on the Spark. |

### Cockpit, deployment and hardware

| Feature | Status | What it will bring |
|---|---|---|
| **Better authentication** | ![Status: planned](https://img.shields.io/badge/status-planned-blue?style=for-the-badge) | One key for each user, with roles and sessions, managed from the cockpit. |
| **Update in one click** | ![Status: planned](https://img.shields.io/badge/status-planned-blue?style=for-the-badge) | Update the box from the cockpit, once its sudo step is safe enough to start from a web page. |
| **One model across Sparks** | ![Status: experimental](https://img.shields.io/badge/status-experimental-orange?style=for-the-badge) | Test a separate prototype that splits one model across two Sparks. Validate on real hardware before trying larger rings or a switch. |
| [**Several models on one Spark**](https://github.com/hasso5703/alzeo/discussions/109) | ![Status: studying](https://img.shields.io/badge/status-studying-yellow?style=for-the-badge) | Keep a smaller model available alongside a larger lane when both fit. Account for each model's weights, context and runtime memory. |
| **Custom recipes** | ![Status: planned](https://img.shields.io/badge/status-planned-blue?style=for-the-badge) | Extend the [Recipes beta](docs/cockpit.md#preview-a-recipe) to Hugging Face models, engine versions and custom launch settings. Estimate memory needs and flag incompatible choices before downloading. |
| **Codex on more lanes** | ![Status: studying](https://img.shields.io/badge/status-studying-yellow?style=for-the-badge) | Check the Responses API and tool calls on other engines with real Codex sessions. |
| **Muse Glimmer on the GB10 Engine** | ![Status: studying](https://img.shields.io/badge/status-studying-yellow?style=for-the-badge) | Evaluate which kernels can be reused and compare with the current lane. |
| **LoRA adapters** | ![Status: planned](https://img.shields.io/badge/status-planned-blue?style=for-the-badge) | A supported way to add a LoRA adapter to a lane, which updates keep. |
| **Talk to the agent** | ![Status: studying](https://img.shields.io/badge/status-studying-yellow?style=for-the-badge) | Speak to the agent in the cockpit and hear its answers, through the speech lane. |
| **Podman and quadlet** | ![Status: planned](https://img.shields.io/badge/status-planned-blue?style=for-the-badge) | The same pinned commands in Podman containers, for boxes without Docker. |
| **A GB10 optimizer** | ![Status: studying](https://img.shields.io/badge/status-studying-yellow?style=for-the-badge) | System settings for the GB10 chip, each one measured on the reference box and reversible. |
| **A complete contributor kit** | ![Status: planned](https://img.shields.io/badge/status-planned-blue?style=for-the-badge) | Everything needed to develop Alzeo the way it is built: the project's rules for pull requests written with an AI agent, the setup, which tests to run for a change, and how to measure it on a box. |
| **A public roadmap kept current** | ![Status: planned](https://img.shields.io/badge/status-planned-blue?style=for-the-badge) | One page that says what is being worked on and what comes next, updated with each release. |
| **A community GB10 matrix** | ![Status: planned](https://img.shields.io/badge/status-planned-blue?style=for-the-badge) | A table of GB10 machines (maker, OS, measurements) filled from owners' reports. |

## Lanes

<a id="what-speed-and-quality-to-expect"></a>

Twenty-four lanes, each pinned, and measured on the reference box unless its row says otherwise. The speed column gives one result per lane.
See [how we measure speed and quality](docs/performance.md) for the workloads and settings.

| Lane | Model | Engine | Speed | 64 GB | Page |
|---|---|---|---|---|---|
| **Mistral 5 Nano** (preview) | Mistral AI’s 95B model with 7B active, original MXFP4 weights, text and images | Alzeo GB10 Engine, MTP3 | [60.68 tok/s](docs/mistral-5-nano-evidence.md#decode-speed) solo, six tasks at temperature 1 | no | [Load Nano](docs/mistral-5-nano-lane.md) |
| <a id="qwen4-35b-a3b-qwens-first-qwen4-with-a-dflash2-draft-on-sglang"></a>Qwen4 35B-A3B | Qwen's Qwen4-35B-A3B in RadixArk's NVFP4, RadixArk's DFlash2 draft; text, images and video in, 1M window | SGLang | 118 tok/s, one stream (code and reasoning) | no | [The Qwen4 35B-A3B lane](docs/qwen4-35b-lane.md) |
| Qwen3.8 27B | six targets, RadixArk's NVFP4 by default, DFlash2 draft; 1M window | SGLang 1.0.0 | 74.1 and 77.4 tok/s, greedy median | yes, in NVFP4 | [The Qwen text lanes](docs/qwen38-lanes.md) |
| <a id="the-flash-lane-qwen38-flash-next-176b-on-one-spark"></a>Qwen3.8 Flash-Next | the 176B in NVFP4, three targets, its own draft head | SGLang | 47.9 tok/s on code | no | [The flash lane](docs/flash-lane.md) |
| <a id="qwen38-flash-next-fp4-local-nvidias-fp4-build-of-the-flash-model-on-vllm"></a>Qwen3.8 Flash-Next FP4-Local | NVIDIA's FP4-Local build of the 176B | vLLM | 47.4 tok/s alone | no | [The FP4-Local lane](docs/flash-local-lane.md) |
| <a id="qwen38-flash-next-unsloth-gguf-the-flash-model-on-llamacpp"></a>Qwen3.8 Flash-Next Unsloth GGUF | Unsloth's UD-IQ3_XXS GGUF of the 176B (or UD-Q4_K_XL), DFlash2 draft | llama.cpp | 69.4 tok/s on code | no | [The Unsloth GGUF lane](docs/flash-unsloth-lane.md) |
| <a id="kolibri-1-aleph-alphas-german-and-english-model-on-the-same-box"></a>Kolibri-1 | Aleph Alpha's 78B for German and English, in FP8 or NVFP4 (named Bienenelfe-1 on Hugging Face since December 2026) | vLLM | 48.0 tok/s, one stream | no | [The Kolibri lane](docs/kolibri-lane.md) |
| <a id="nemotron-35-bolt-nvidias-74b-that-reads-images-and-video-in-24-gb"></a>Nemotron 3.5 Bolt | NVIDIA's 74B in 24 GB; text, images and video in | vLLM | 140 tok/s rewriting code | yes | [The Nemotron lane](docs/nemotron-lane.md) |
| <a id="nemotron-35-super-vl-nvidias-120b-with-vision-and-a-1m-token-window"></a>Nemotron 3.5 Super VL | NVIDIA's 120B in NVFP4; text, images and video in, 1M window | vLLM | 69.5 tok/s rewriting code | no | [The Nemotron Super lane](docs/nemotron-super-lane.md) |
| <a id="ornith-15-122b-ornith-ais-122b-with-vision-and-a-1m-token-window"></a>Ornith 1.5 122B | Ornith AI's 122B in NVFP4; text, images and video in, 1M window | vLLM | 42.2 to 42.4 tok/s, greedy median | no | [The Ornith lane](docs/ornith-lane.md) |
| <a id="the-liquid-ai-lanes-lfm25-24b-a2b-on-sglang-and-lfm3-17b-on-vllm"></a>Liquid AI LFM2.5 24B-A2B | Liquid AI's FP8 with its DSpark draft | SGLang 1.0.0 | 102.2 tok/s, one request | no | [The LFM2.5 lane](docs/lfm25-lane.md) |
| Liquid AI LFM3 | Liquid AI's LFM3 1.7B in NVFP4 | vLLM | 90.7 tok/s, one stream | no | [The LFM3 lane](docs/lfm3-lane.md) |
| <a id="inkling-2-mini-a-looped-mixture-of-experts-and-its-1m-window-on-sglang"></a>Inkling 2 Mini | Thinking Machines' looped mixture of experts, its DSpark draft head; text and images in, 1M window | SGLang | 62.6 tok/s, greedy median | no | [The Inkling lane](docs/inkling-lane.md) |
| Muse Glimmer 1.5 30B | Meta Models' 30B in NVFP4 with its DFlash-2 assistant; text, images and video in, a window of up to 1M, reasoning on every request. An option, never a default: [Blackfrost AI's DERISKED version](docs/muse-glimmer-lane.md#the-derisked-version), its refusals removed, for authorized security research | SGLang | 57.7 tok/s, greedy median | no | [The Muse Glimmer lane](docs/muse-glimmer-lane.md) |
| Qwen4 35B-A3B FP8 | Qwen's FP8 of Qwen4-35B-A3B, RadixArk's DFlash2 draft; text and images in, a window of 524,288 tokens for each of 16 requests (recipe by [MiaAI-Lab](https://github.com/MiaAI-Lab/Qwen4-35B-FP8-DGX-Spark), two settings changed by Alzeo) | TensorFold | 135.2 tok/s, greedy median (study, 2026-12-07) | no | [The TensorFold lanes](docs/tensorfold-lanes.md) |
| Cyber-Frost 35B FP8 | Blackfrost AI's variant of Qwen4-35B-A3B for authorized security work, its refusals reduced (its card), never a default | TensorFold | 144.1 tok/s, greedy median (study, 2026-12-07) | no | [The TensorFold lanes](docs/tensorfold-lanes.md) |
| DeepSeek V4.1 Flash 1214 (beta) | DeepSeek's mixture of experts in Baekpica's hVQ pack, DeepSeek's own Engram tables read from the disk; text and images, reasoning and tool calls, a window of 524,288 tokens, the box its own, never a default | ds4-dfm-rs | 32.2 tok/s, one request, under a 2,000 MHz clock cap | no | [The DeepSeek V4.1 Flash 1214 lane](docs/deepseek-v41-lane.md) |
| <a id="images-qwen-image-21-on-the-same-box"></a>Qwen-Image 2.1 | Qwen's image model, and its Turbo | SGLang Diffusion | 1024×1024 in 34.3 s, 7.5 s with its Turbo | no | [The image lane](docs/image-lane.md) |
| MiniMax-H3-Image | MiniMax's image model, up to 16.9 megapixels | SGLang Diffusion | 2048×2048 in 15.6 s | no | [The MiniMax-H3-Image lane](docs/image-h3-lane.md) |
| <a id="videos-minimax-h3-on-the-same-box"></a>MiniMax-H3 | MiniMax's video model, video and sound made together | SGLang Diffusion | 4 s of 480P video in 623 s, 127 s with its Turbo | no | [The video lane](docs/video-lane.md) |
| NVIDIA Nemotron Transcribe | NVIDIA's speech recognizer in GGUF | llama.cpp | about ten times faster than real time | no | [The Transcribe lane](docs/transcribe-lane.md) |
| pplx-embed v1 0.6B | Perplexity's text embeddings, on the CPU | this repo's server | 736 to 741 tokens/s, 16 texts at once | no | [The embeddings lane](docs/embed-lane.md) |
| Mistral Multimodal Embed 1B | Mistral's embeddings of texts and images, on the CPU | this repo's server | 960 tokens/s indexing short texts | no | [The Clipstral lane](docs/clipstral-lane.md) |
| OvisOCR3 | ATH-MaaS's OCR model, PDFs, scans and photos read | SGLang 1.0.0 | 1.10 pages a second, 32 at a time | no | [The OCR lane](docs/ocr-lane.md) |

<a id="speech-qwen3-asr-and-kokoro-on-the-cpu-beside-any-lane"></a>The [speech lane](docs/speech-lane.md) uses the CPU and also runs on 64 GB boxes.
Qwen3-ASR hears 30 languages and Kokoro speaks seven.
<a id="typed-decisions-a-system-one-endpoint"></a>The Qwen3.8 lanes also answer typed decisions with calibrated
probabilities instead of text ([System One](docs/systemone.md)). Which model to run: [one page per model](docs/models/README.md).

## Documentation

<a id="where-everything-is"></a><a id="the-whole-stack-at-a-glance"></a><a id="the-nine-targets-of-the-qwen-lanes-and-switching-between-them"></a><a id="opencode-integration"></a><a id="the-1m-context-mode"></a><a id="four-tools-worth-knowing-about"></a><a id="operations"></a>

[The documentation index](docs/README.md) lists every page. The main ones:

- **Install and update**: [install and update](docs/install.md), [a 64 GB DGX Spark](docs/install.md#on-a-64-gb-dgx-spark),
  [models on an external disk](docs/external-disk.md), [the ASUS Ascent GX10](docs/asus-gx10.md)
- **Lanes**: [which model to run](docs/models/README.md), [what speed and quality to expect](docs/performance.md),
  [the Qwen text lanes and their nine targets](docs/qwen38-lanes.md), [the 1M context mode](docs/context-1m.md),
  [the licence of everything a box installs](docs/licenses.md)
- **Clients**: [Claude Code, VS Code Copilot, Open WebUI, Cursor](docs/clients.md), [opencode integration](docs/opencode.md),
  [pi and omp](docs/pi.md), [Mistral Vibe](docs/vibe.md), [typed decisions](docs/systemone.md), [one endpoint for paired Sparks](docs/pair.md), [Multi-Spark controls](docs/multi-spark.md),
  [what an agent runs and sends](docs/agents-and-network.md)
- **Cockpit**: [the cockpit, view by view](docs/cockpit.md)
- **Operations**: [day-to-day commands, four tools worth knowing, upgrades](docs/operations.md),
  [the stack at a glance](docs/architecture.md), [every number and its method](docs/BENCHMARKS.md), [what changed in each release](CHANGELOG.md)
- **Troubleshooting**: [when an engine stops](docs/engine-restarts.md), [the GB10 unified-memory trap](docs/gb10-memory.md)
- **Accessibility**: [what the cockpit and these pages do for a screen reader and the keyboard](docs/accessibility.md)

## Contributing

Questions and ideas go to [the discussions](https://github.com/hasso5703/alzeo/discussions), a bug or a measurement
from your own box to [an issue](https://github.com/hasso5703/alzeo/issues/new/choose), with the template that fits it.
How to propose a change: [CONTRIBUTING.md](CONTRIBUTING.md). A security problem goes to the private channel of
[SECURITY.md](SECURITY.md), never to an issue. An accessibility barrier, in the cockpit or in these pages, is a bug:
open an issue with the Accessibility template, or a discussion, and say the page or view, the screen reader, the
browser and the system ([accessibility](docs/accessibility.md)).

<a id="credits"></a><a id="license"></a>

## Credits and license

Alzeo packages the work of others: SGLang, vLLM and llama.cpp, and the makers of every model and draft it serves.
Who did what: [credits](docs/credits.md); the licence of each model, engine and package a box installs: [licenses](docs/licenses.md).

MIT, see [LICENSE](LICENSE). Performance numbers are point-in-time measurements on one machine; your acceptance lengths (and therefore tok/s) vary with workload and language, see [BENCHMARKS.md](docs/BENCHMARKS.md).
