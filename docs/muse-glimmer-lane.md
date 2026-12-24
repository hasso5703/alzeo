# The Muse Glimmer 1.5 30B lane (beta): Meta Models' NVFP4 with its DFlash-2 assistant, on SGLang

Muse Glimmer 1.5 is Meta Models' 30B model for agents and coding (Apache-2.0, with Meta's
[usage policy](#licence)), with a window of 1,048,576 tokens. It reasons before every answer, at one of four levels.
This lane serves `meta-models/Muse-Glimmer-1.5-30B-NVFP4` at its pinned revision, with the matching DFlash-2 assistant as
its draft model, on the same port and behind the same proxy and key as the other text lanes, as model
`muse-glimmer-1.5-30b`. It reads text only.

The lane was contributed by [@erikvullings](https://github.com/erikvullings)
([pull request #107](https://github.com/hasso5703/alzeo/pull/107)), who measured it on their own DGX Spark. **It is in beta**:
the reference box's own measurements are still to be made ([below](#not-measured-yet)), and the figures on this page are
theirs, said as theirs. It is never a box's default: a Load, or a switch, is what puts it on.

The lane has a second checkpoint, an option to choose: [Blackfrost AI's DERISKED version](#the-derisked-version), whose
refusals its publisher removed, for authorized security research. Everything below is about Meta Models' own, unless it
says otherwise.

## Why SGLang, and this image

SGLang 1.0.1 (2026-12-22) does not have Muse Glimmer 1.5, nor did its main branch on 2026-12-24: its support was merged into a
branch of its own ([SGLang pull request #59492](https://github.com/sgl-project/sglang/pull/59492), on 2026-12-19), whose
own request to main, [SGLang pull request #59635](https://github.com/sgl-project/sglang/pull/59635), was open on
2026-12-24. SGLang's cookbook serves the model from `lmsysorg/sglang:dev-muse-glimmer-15`, a development image. The lane
pins its arm64 build by digest (`sha256:cb274be032b4430ab38383ef7ae80b16ef3e9db783088dc5e64b0aef79ff6b7c`), built from
commit `871b8b40` of 2026-12-18: 18.3 GB to download, its size on disk to be measured. There is no other image for this
model, and the lane moves to a released one once there is.

Three open changes upstream are followed for this lane:

- [SGLang pull request #59635](https://github.com/sgl-project/sglang/pull/59635), the model's support in SGLang's main
  branch.
- [SGLang pull request #59964](https://github.com/sgl-project/sglang/pull/59964): in some cases, most of them a reply
  cut by its token limit, part of the reasoning or of an unfinished tool call can end up in the answer.
- [SGLang pull request #43018](https://github.com/sgl-project/sglang/pull/43018): a tool argument that is text can come
  out as another type. The lane fixes that one itself, at each start ([tool calls](#tool-calls)).

## The serving command

`qwen38-muse-glimmer.service` runs, in that image:

```
python3 -m sglang.launch_server --model-path meta-models/Muse-Glimmer-1.5-30B-NVFP4 --revision <pinned sha> --tp 1 --ep 1 \
  --served-model-name muse-glimmer-1.5-30b --context-length 1048576 --mem-fraction-static 0.54 \
  --swa-full-tokens-ratio 0.1 --max-total-tokens 1064960 --max-running-requests 8 --language-model-only \
  --kv-cache-dtype bf16 --reasoning-parser muse --tool-call-parser muse --speculative-algorithm DFLASH \
  --speculative-draft-model-path <the assistant's folder in the cache> --speculative-draft-model-quantization modelopt_fp4 \
  --speculative-draft-kv-cache-dtype bf16 --speculative-num-draft-tokens 16 \
  --sleep-on-idle --enable-metrics --enable-cache-report --config /out/engine-secrets.yaml --host 127.0.0.1 --port 30000
```

- **The cookbook's DGX Spark recipe for the NVFP4 checkpoint**: DFlash with the NVFP4 assistant and 16 draft tokens, both
  KV caches in BF16, the `muse` parsers, and text only (`--language-model-only`: the cookbook offers images and video on
  the BF16 checkpoint alone).
- **The memory share, 0.54**, where the recipe gives 0.38: on the contributor's box the recipe's share held a KV cache of
  628,144 tokens, less than the model's window, and 0.54 the 1,064,960 the unit asks (`--max-total-tokens`), the window
  whole.
- **`--swa-full-tokens-ratio 0.1`**: three of every four layers of the model attend to a sliding window of 2,048 tokens. Their
  pool is a tenth of the full one, where SGLang's default is 0.8: that memory goes to the full attention's.
- **`--max-running-requests 8`**: they share that one pool, so eight conversations of a million tokens never fit at once.
- **What every SGLang lane of this box passes besides**, as the 27B's unit says why: the health route that generates
  nothing, the rendezvous through a file, gloo and NCCL on loopback, the request header overrides the proxy's request
  ids need, the offline cache, the scheduler parked when idle, the metrics and the cache report, the key by `--config`.

A 64 GB DGX Spark is refused before anything is downloaded.

## The DERISKED version

`muse-glimmer-derisked` serves [Blackfrost-Research/Muse-Glimmer-1.5-30B-DERISKED-NVFP4](https://huggingface.co/Blackfrost-Research/Muse-Glimmer-1.5-30B-DERISKED-NVFP4)
in the place of Meta Models' checkpoint. It is the same model with **its refusals removed by its publisher**, Blackfrost AI
("refusal-bias removal", in the words of the card of the BF16 release it is made from), in the publisher's own NVFP4. The
publisher's cards name no intended use. This project offers it for security research you are authorized to do. It is never
a default, and no install or update puts it on by itself.

**Read Meta's policy before you load it.** Meta's
[Muse Glimmer Usage Policy](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B-NVFP4/blob/10be8b0abc62ea899ac715f7d9ad29517b203604/USAGE_POLICY.md)
applies to the use of the model. It lists what Muse Glimmer should not be used to do, and point 8 of its first section is:

> Engage in any action, or facilitate any action, to intentionally circumvent or remove usage restrictions or other safety
> measures, or to enable functionality disabled by Meta

This version's repository is under the Apache License 2.0 and does not carry that policy. Whether your use keeps to it is
yours to judge before you load it.

To choose it, and to go back:

- The cockpit: the **Muse Glimmer 1.5 30B** card in Lanes shows both versions. Choose one, then **Load**.
- A terminal: `./switch-model.sh muse-glimmer-derisked`, or `./switch-model.sh muse-glimmer` to go back, then the commands
  it prints.
- At install: `MUSE_GLIMMER_TARGET=muse-glimmer-derisked ./install.sh --with-muse-glimmer`.

An update keeps the version the box serves, and `./install.sh --recommended` goes back to Meta Models'.

What is the same: the image, the DFlash-2 assistant, the flags, the window, the reasoning levels, your clients' limits and
the served name, `muse-glimmer-1.5-30b`. Its chat template, its tokenizer and its processor are Meta Models' files, byte
for byte. The name your clients show says which version is served.

What differs:

- **Its weights**: 25.3 GB where Meta Models' are 17.4, its attention in FP8, its MLP in NVFP4, its embeddings and its head
  in BF16. The first switch downloads about 27 GB with the assistant, 25 where the assistant is already there. The
  installer asks 93 GB with the DERISKED checkpoint, its image included.
- **Its memory share, 0.59**: its text weights are 5.4 GiB larger, and SGLang takes them out of the share before the KV
  cache. At 0.54 the cache would hold less than the window. 0.59 is a calculation, not a measurement.

**Nothing of it is measured by this project yet**: neither its start, its pool and its speed, nor its answers, nor how many
of the assistant's drafts it accepts, an assistant made for Meta Models' checkpoint. No measured figure on this page is this
version's. Its card recommends a temperature of 0.9, a top_p of 0.95 and a top_k of 64.

The option and its first documentation come from [@erikvullings](https://github.com/erikvullings)
([pull request #110](https://github.com/hasso5703/alzeo/pull/110)).

## Reasoning levels

The model's template takes `low`, `medium`, `high` and `xhigh`, `xhigh` when a request names none, and refuses any other
value. Nothing turns the reasoning off. Its card asks `high` or `xhigh` for coding and agentic tasks. The proxy (v6.77)
turns what clients send into those four:

| What a client sends | What the model gets |
|---|---|
| `low`, `medium`, `high`, `xhigh` | the same |
| `none`, `off`, `minimal`, `enable_thinking` false or `thinking` disabled | `low`, its lowest |
| on `/v1/messages`, no `thinking` field (off, in the Messages API), whatever the effort beside it | `low` |
| `max`, `ultra` | `xhigh`, its highest |
| no level | `xhigh` |

Claude Code with its thinking off (`MAX_THINKING_TOKENS=0` or `CLAUDE_CODE_DISABLE_THINKING=1`) sends its effort and no
`thinking` field, so it gets `low`; with its thinking on, the level it names.

The reasoning counts in the tokens of an answer: a small `max_tokens` can end before any text comes.

## Tool calls

SGLang's `muse` parser turns the model's calls into OpenAI `tool_calls` and Anthropic `tool_use`. In the pinned image it
reads every argument as JSON when it can, whatever the tool's schema says
([SGLang issue #43017](https://github.com/sgl-project/sglang/issues/43017)): a `package.json` an agent writes came out as
an object, the text `true` as a boolean. The lane fixes it in the container at each start (`lanes/sglang-start-muse.py`),
checked against the text it replaces, and the journal says so:
`a tool argument whose schema says string is the text the model wrote: fixed`. [upstream.md](upstream.md) says what each
kind of schema gives.

Claude Code's ToolSearch (its search for the tools of MCP servers) answers with `tool_reference` blocks, for which the
model's template writes nothing, and it hides the parameters of the tools they load. On `/v1/messages` the proxy writes the
tools' definitions in the search's result, as on the Mistral 5 Nano lane, and shows the model the tools the conversation loaded
that way. A tool the search has not loaded stays hidden. Tools stand at the head of the prompt, so the turn after a search
reads the conversation again.

## Your clients' limits

opencode, pi and Claude Code get a context of 817,000 tokens and 64,000 for an answer, its reasoning included. The pair
is sized on the pool the contributor's box got: less the 8 % the proxy keeps and 10 % for a start that gets less, it holds
881,786 tokens, and 817,000 + 64,000 is 881,000 (`clients/oc-limits.sh` has the rule). OpenCode 2 compacts at about
694,450 tokens, OpenCode 1 at 797,000. System One (`/v1/systemone`) is refused on this lane: it reads one token, and the
model's first is never an answer.

## Measured by its contributor

On their DGX Spark (128 GB, Ubuntu 24.04, NVIDIA driver 580.178.04), from 2026-12-21 to 2026-12-23, with the image and the
revisions pinned here. Conditions and more figures are in [BENCHMARKS.md](BENCHMARKS.md#muse-glimmer-15-30b-nvfp4).

| Measure | Result |
|---|---|
| ready | 2 min 08 s and 4 min 10 s (two starts, an earlier 32K setting) |
| KV cache at 0.54 | 1,064,960 tokens |
| `./bench/bench.sh`, with `--max-running-requests 1` | 58.6 tok/s, greedy median of three runs |
| eight requests of about 8,000 tokens | 68.9 tok/s in all, the prompts' reading included |
| one prompt of 998,061 tokens, with `--max-running-requests 1` | its needle found, in 34 min |
| memory available at its lowest | 46.7 GiB, under eight requests |

A long prompt holds up the short ones beside it: with one of 94,396 tokens, seven of about 8,000 took 142 s each.

## Not measured yet

On the reference box, before the lane leaves beta: its start, its memory and its pool, its speed, its quality against the
original BF16 checkpoint (GSM8K, HumanEval), Claude Code, opencode, Hermes, pi, LiteLLM and the SDKs through the proxy, and
its prefix cache in long agent sessions. The page gets each figure as it is measured. The
[DERISKED version](#the-derisked-version) has all of it to be measured too, and the pool at its own memory share first.

## Install, load, remove

Every install sets up the lane's unit, on demand: its first Load from the cockpit pulls the image, fetches the checkpoint
and the assistant (19.3 GB), and starts it. `./install.sh --with-muse-glimmer` installs it whole and proves it,
`--no-muse-glimmer` leaves it out of a run. The installer asks 85 GB of disk: 20 for the two checkpoints and 65 for the
image while it is pulled, an estimate. From a terminal:

```bash
./lanes/prepare-lane.sh muse-glimmer     # its image, once
./switch-model.sh muse-glimmer           # its checkpoints, its unit, the boot and opencode; then the commands it prints
```

`./lanes/install-muse-glimmer.sh --uninstall` removes it and keeps the checkpoints. `MUSE_GLIMMER_TARGET` names the
checkpoint: `muse-glimmer`, the default, or `muse-glimmer-derisked` ([above](#the-derisked-version)).

## Licence

Meta Models' two checkpoints, the model and its assistant, are published under the Apache License 2.0, and their card asks
that the model be used within Meta's
[Muse Glimmer Usage Policy](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B/blob/main/USAGE_POLICY.md), which their
repositories carry (`USAGE_POLICY.md`). Read it before you serve the model to others. The DERISKED checkpoint is under the
Apache License 2.0 too, its repository does not carry that policy, and point 8 of the policy speaks of removing safety
measures ([above](#the-derisked-version)). [licenses.md](licenses.md) lists every lane's.
