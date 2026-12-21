# NemoChonk-Nano-95B-A7B-Preview, served as Mistral 5 Nano, on a DGX Spark (beta)

Mistral AI's `mistralai/NemoChonk-Nano-95B-A7B-Preview` (Mistral 5 Ecosystem Open-Weight License): 95.2B parameters
with 6.7B active per token, a hybrid of sliding-window attention and Gated DeltaNet, its routed experts in MXFP8 and its
dense projections taken to INT4 in groups of 32 as they load, with its MTP head drafting three tokens. It is served here
as **Mistral 5 Nano** by [Mistral's own fork of vLLM](https://github.com/mistralai/vllm) at the commit this lane pins —
the only engine that runs these weights on a GB10, whose `sm_121` the fork's Blackwell MoE kernel is built for. The
community recipe [`tonyd2wild/Mistral5-NemoChonk-Nano-DGX-Spark`](https://github.com/tonyd2wild/Mistral5-NemoChonk-Nano-DGX-Spark)
(Apache-2.0) found the settings and the patch this lane builds from.

**In beta, never a box's default, the box its own.** The lanes beside every lane do not start beside it, and its Load
stops them first. A 64 GB DGX Spark refuses it: its five weight files are 63.3 GB.

## One command

```bash
./switch-model.sh mistral-5-nano
```

The one-line install sets up its unit; its first Load prepares it: the base image by its digest, then the engine image
this box builds from the fork and the kernels the recipe pins, then the checkpoint, fetched and hashed file by file.
`./install.sh --with-mistral-5-nano` does all of that at install and proves it. Its clients then ask the proxy on
:30001 with the box's key for model `mistral-5-nano`, in the OpenAI and Anthropic dialects.

## What it takes, and what it answers with

- **Reasoning at `low`, `high` or `max`, never off.** The fork reads `reasoning_effort` at the top of a request and
  its tekken settings allow those three alone, so the proxy moves a client's level to where the fork reads it and drops
  the `chat_template` and `chat_template_kwargs` keys the fork refuses by their presence
  ([`servers/keepalive-proxy.py`](../../servers/keepalive-proxy.py), `mistral_nano_effort` and `mistral_nano_template`).
- **Tool calls**, parsed by the fork's mistral parser.
- **A window of 1,048,576 tokens and sixteen requests at once**, the recipe's own shape, at 0.85 of the GPU. The
  sixteen share a KV pool, a ceiling on how many run and not a window each: at the lane's first shape (0.90,
  524,288 tokens, twelve) this box's pool held 8,335,245 tokens and its usage peaked at 7.7% under up to eleven
  agents, and 0.90 left only 3.3 GiB of memory free, so the share moved to 0.85, which gives back about 6 GiB.
- **No images in practice.** The checkpoint ships a vision encoder and the recipe runs it on `TORCH_SDPA`; this lane
  has not exercised it, so its card says text.

## Measured on our box (DGX Spark, 128 GB)

The first run, 2026-12-20, at the lane's first shape (0.90, 524,288 tokens, twelve requests): answering **202 s** after systemd started it, of which 49.7 s reading
the weights; **54.63 GiB** of weights in memory with the MTP head; a KV pool of **50.61 GiB**, **8,335,245 tokens**;
the drafter's mean acceptance length **1.88 to 2.65** over the requests it carried. The online quantization is what the
fork says it is: `VLLM_ML5_ONLINE_INT4=1 (g32): loading unscaled DeltaNet and latent-MoE projections as online INT4`,
the `lm_head` quantized to `int4_per_group_32_asym`, `Using indexed gemm for humming moe`, and `Routed MoE side stream
not used: the routed experts are HummingIndexedExperts, not FlashInfer's CuTe-DSL experts` — the fork's whole point in
one line.

No speed figure is this box's yet: it carried a handful of requests, not a benchmark. The concurrency table, the GSM8K
score and the needle results on the [lane's page](../mistral-5-nano-lane.md) are the recipe's, on its box and its shape,
and are said as theirs.

## In the repo

- [docs/mistral-5-nano-lane.md](../mistral-5-nano-lane.md), the lane's page: why it needs the fork and why that fork
  is patched, the shape, the settings its unit runs, what the recipe measured, what this box recorded of its own boot,
  and what the lane does not have
- [`lanes/install-mistral-5-nano.sh`](../../lanes/install-mistral-5-nano.sh), its installer, with
  [`lanes/mistral-5-nano/`](../../lanes/mistral-5-nano/): the fork's patch for the GB10 (`all_patches.diff`, pinned by
  its sha256), the checkpoint's five files by the sha256 of each (`weights.sha256`), the pins
  (`constraints.txt`) and the `Dockerfile` of the engine image
- [`servers/keepalive-proxy.py`](../../servers/keepalive-proxy.py), the two rewrites the fork needs, and
  [`tests/test_proxy_mistral_nano_effort.py`](../../tests/test_proxy_mistral_nano_effort.py), what they do to a request
- [`clients/oc-mistral-5-nano.py`](../../clients/oc-mistral-5-nano.py), the entry opencode is given: its name, its
  limits and its three levels
