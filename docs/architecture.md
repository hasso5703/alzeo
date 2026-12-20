# The stack at a glance

What one command puts on a DGX Spark, how its parts talk to each other, and why it is built this way. The layout of
the repository, its state files and the invariants CI holds are in [repo-map.md](repo-map.md).

## Why this rather than a recipe

**Why this rather than a recipe.** A recipe starts one model. On a Spark the hard part comes
after: eighteen lanes take turns in one 128 GB pool, SGLang's memory accounting misses 25-40 GB of
transient allocations in it, and a pool pushed to zero freezes the box until a power cycle
([the unified-memory trap](gb10-memory.md)). This repo is what lets them live on one box:

- **Pinned and proved.** Images by digest, checkpoints by revision; the lane that serves
  proves it serves before the install ends (`--all-weights` proves every lane it builds), and an
  update is the same command.
- **One pool, lanes that take turns.** The cockpit shows what holds the memory and loads a lane
  with one button, from a laptop or a phone.
- **Clients that work out of the box.** OpenAI- and Anthropic-compatible APIs, opencode wired to
  the local model, Claude Code, VS Code Copilot, Open WebUI and Cursor in [clients.md](clients.md).
- **Measured, not claimed.** GSM8K 99.2% on the 27B and 97.41% on the flash, tool calling
  91/100, every number with its method in [BENCHMARKS.md](BENCHMARKS.md).

## What the box serves

One command installs a boot-persistent, hardened serving stack on a single DGX Spark,
and it is not one model: **large language models** (the Qwen3.8 family, nine
switchable targets, 27B at 74.1 to 77.4 tok/s on SGLang 1.0.0 and Qwen3.8 Flash-Next (176B) on one box), **typed decisions**
(a System One endpoint speaking TypeSafe's Jev contract: calibrated probabilities
instead of generated text), **image generation** (Qwen-Image 2.1) and **video generation**
(MiniMax-H3), and on vLLM **Aleph Alpha's Kolibri-1** since v1.29, **NVIDIA's Nemotron 3.5
Bolt** since v1.34, **Nemotron 3.5 Super VL** since v1.35, **NVIDIA's FP4-Local build of the
Flash-Next** since v1.37, **Ornith AI's Ornith 1.5 122B** since v1.38 and **Liquid AI's LFM3 1.7B** since
v1.51, with, on SGLang, **Liquid AI's LFM2.5 24B-A2B** since v1.51 too and **Thinking Machines' Inkling 2 Mini**
since v1.59 and **Qwen's Qwen4 35B-A3B** since v1.62, on TensorFold as MiaAI-Lab's recipe builds it **Qwen's Qwen4 35B-A3B FP8** and **Blackfrost AI's Cyber-Frost 35B FP8** since v1.65, with **ATH-MaaS's OvisOCR3**, which reads documents on the GPU
beside the lane that serves, since v1.62 too. The one command installs
all of it: the lane that serves, proved before the run ends, and every other lane on demand,
built at its first Load from the cockpit (`--all-weights` builds and proves them all at install). One cockpit drives the twenty-three lanes, one Load button moves between the nineteen that take turns on the GPU, and text answers on the same OpenAI-compatible API.

Also on the box: Aleph Alpha's **Kolibri-1** for German and English (48 tok/s, 166 at 8
streams), NVIDIA's **Nemotron 3.5 Bolt**, which reads images and video (140 tok/s alone on code,
about 200 at 16 streams), its big sibling **Nemotron 3.5 Super VL** with a 1M-token window (70 tok/s
alone on code, 82 at 4 streams), NVIDIA's **FP4-Local** build of the Flash-Next on vLLM (the
flash lane's quality in about half its disk, with twice its KV cache), Ornith AI's **Ornith 1.5 122B**,
a mixture of experts with vision and a 1M-token window (42 tok/s alone, 90 in all at 8 streams),
**MiniMax-H3** video with sound, Liquid AI's **LFM2.5 24B-A2B** with its own draft and its small **LFM3 1.7B**
(87.7 tok/s alone and 3,912 in all at 128 requests, measured before its memory share was set), Thinking
Machines' **Inkling 2 Mini** (a looped mixture of experts, its KV cache holding its whole 1M-token window, images in), Qwen's
**Qwen4 35B-A3B** (a mixture of experts with 3B active and a DFlash2 draft, its KV cache holding its whole 1M-token window, text, images and video in),
ATH-MaaS's **OvisOCR3**, which reads PDFs, scans and photos beside the lane that serves, **speech** on
the CPU (Qwen3-ASR hears 30 languages, Kokoro speaks seven), and a **System One** endpoint that answers with calibrated
probabilities instead of text.

Whatever the target, you get the same surface: an **OpenAI-compatible API** and the Anthropic protocol on port 30001 for every text lane, through a keepalive proxy built for agent CLIs (the engine itself answers on `127.0.0.1:30000`, on the box only), and **[opencode](https://opencode.ai) works out of the box** (the installer writes a ready-to-use provider config; the chat template ships pre-patched for agentic clients; OpenCode 2 is the default since v1.56.0 (2.5.1 since v1.67.0), `./install.sh --opencode 1` stays on or goes back to 1.19.6, [opencode.md](opencode.md)). The stack is built to grow: more targets, engines and drafters will slot into the same switch surface.

## The parts, and how they talk

In words, what the diagram below draws:

- **Agent CLIs and SDKs** (opencode, Claude Code) talk to the **keepalive proxy** on port 30001, which adds keepalives,
  aborts and guards and forwards each request.
- The proxy forwards to the **text engine** on `127.0.0.1:30000`, which serves one lane at a time (the 27B, the flash,
  FP4-Local, Kolibri, Bolt, Super VL or Ornith, among the text lanes), in the OpenAI and Anthropic dialects.
- **You, from a browser** on a desk or a phone, reach the **Alzeo cockpit** on port 30090 and its Agent view (opencode's
  own web interface): health that is real, actions, jobs, the registry, recipes and logs.

```
                         +-----------------------------+
  agent CLIs / SDKs ---> | keepalive proxy :30001      |  keepalives, aborts, guards
  (opencode, Claude)     +-------------+---------------+
                                       | forwards
                         +-------------v---------------+
                         | text engine :30000          |  27B, flash, FP4-Local, Kolibri, Bolt,
                         | (one lane at a time)        |  Super VL or Ornith, OpenAI + Anthropic
                         +-----------------------------+
  you, from a browser -->| Alzeo cockpit :30090        |  health that is real, actions,
  (desk or phone)        | + Agent view (opencode web) |  jobs, registry, recipes, logs
                         +-----------------------------+
```

The engine answers `/health` even when it is wedged, so the cockpit runs a real generation canary and reports `ready`, `loading`, `wedged` or `stopped` from that. Everything privileged the cockpit can do (unit start/stop/restart, lane switch, GPU clock cap) goes through an exact-argv sudoers allowlist, flush and abort are calls with the box's key, and every action is audited. The Agent view frames opencode's own web interface behind the cockpit login, so sessions on the box run from a laptop or a phone with no terminal. Full tour: [cockpit.md](cockpit.md). Since v1.12 it is **installed by the one-liner like everything else**: when the installer finishes it prints the URL, and that page is where this box is meant to be driven from. `--no-cockpit` opts out, and the choice sticks.

[Back to the documentation index](README.md)
