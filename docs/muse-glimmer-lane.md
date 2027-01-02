# The Muse Glimmer 1.5 30B lane: Meta Models' NVFP4 with its DFlash-2 assistant, on SGLang

Muse Glimmer 1.5 is Meta Models' 30B model for agents and coding (Apache-2.0, with Meta's
[usage policy](#licence)), with a window of 1,048,576 tokens. It reads text, [images and videos](#images-and-videos), and
reasons before every answer, at one of four levels. This lane serves `meta-models/Muse-Glimmer-1.5-30B-NVFP4` at its pinned
revision, with the matching DFlash-2 assistant as its draft model, on the same port and behind the same proxy and key as the
other text lanes, as model `muse-glimmer-1.5-30b`. You choose [the window of a request and the memory](#context-and-memory)
of the cache its requests share.

The lane was contributed by [@erikvullings](https://github.com/erikvullings)
([pull request #107](https://github.com/hasso5703/alzeo/pull/107)), who measured it on their own DGX Spark, and
[measured since on the reference box](#measured-on-the-reference-box). It is never a box's default: a Load, or a switch, is
what puts it on.

The lane has a second checkpoint, an option to choose: [Blackfrost AI's DERISKED version](#the-derisked-version), whose
refusals its publisher removed, for authorized security research. Everything below is about Meta Models' own, unless it
says otherwise.

Both variants also need the [DFlash assistant](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B-NVFP4-assistant).
If the main model is in the cache but the assistant returns HTTP 403, check
access to the assistant's files in your browser. The two repositories may
have different access requirements. Keep the main model in the cache.
See the [download checks](operations.md) before retrying.

## Context and memory

The Load asks two things: the longest conversation a request may hold, and how much memory goes to the cache every request
shares. The model's weights, its speed on one request and its answers are the same in every choice.

| Window of a request | Compact | Balanced | Maximum |
|---|---|---|---|
| 128K (131,072 tokens) | a cache of 154,624 tokens, 74.3 GiB left free | 1,235,968 tokens, 35.7 | 1,498,442 tokens, 25.7 |
| 256K (262,144) | 309,248 tokens, 68.8 | the same | the same |
| 512K (524,288) | 603,136 tokens, 58.4 | the same | the same |
| **1M (1,048,576), the default** | no: it would not hold one request | **the default** | the same |

The free memory is the lowest measured on the reference box, 16 requests writing while images and a short video are read, on a
box that serves nothing else (117 GiB free before the start). It is 2 to 3 GiB less once the largest pictures have been read. **Compact** is made for one long conversation at a time, or a few
shorter ones, and leaves room for other programs. **Balanced** holds 1.2 million tokens, whatever the window: one conversation
of 1M, or nine of 128K. **Maximum** takes what the box can give, for many long conversations at once. A smaller window does not
take less memory by itself: the cache does. What does not fit waits its turn, and the conversations not used for the longest
leave the cache first: they are read again when they come back.

**Each choice needs its memory free before it starts**: what it takes at its lowest, a video of five minutes included
([below](#images-and-videos)), and 4 GiB for the box: 57 GiB for 128K on Compact, 96 for Balanced. With less, the cockpit
refuses the Load before it stops anything, says what holds the memory, and shows the choices that fit; a start waits ten
minutes for the memory to come back, then stops and says why. Maximum starts with a smaller cache, down to 100 GiB free: it
held 1,183,676 tokens there. The DERISKED checkpoint takes 8.2 GiB more, and 110 GiB free at least for 1M on Maximum.

- The cockpit: **Lanes**, the **Muse Glimmer 1.5 30B** card, then **Load** (or **Change context & memory** while it serves).
- A terminal: `./switch-model.sh muse-glimmer --profile 256k compact`, then the commands it prints. The window is `128k`,
  `256k`, `512k` or `1m`, the memory `compact`, `shared` (Balanced) or `dedicated` (Maximum).

An update, and a switch to the other checkpoint, keep your choice. The lane's unit names it, and your clients' limits follow
it ([below](#your-clients-limits)).

## Images and videos

Send an image as any client does, on `/v1/chat/completions`, `/v1/messages` or `/v1/responses`: opencode, pi and Claude Code
attach them. PNG, JPEG, WebP and GIF were tried, several images in one message, and an image in the result of a tool. A video
goes on `/v1/chat/completions`, as a `video_url`.

An image counts for one token by cell of 28 × 28 pixels, 4,096 at most (a larger one is reduced), and two more around it: a
1920 × 1080 screenshot is about 2,700 tokens. A video is read at two images a second, 600 at most: 4 seconds of 480 × 270 are
213 tokens, 10 of 1280 × 720 are 2,601. The proxy counts an image the same way, so a conversation with images is refused or
compacted at the right place.

**A long video costs memory and time.** Five minutes at 1280 × 720 are 78,162 tokens, answered in 4 min 14 s on the reference
box, during most of which the lane writes nothing else, and take about 10 GiB of the box's memory until then. The pinned image
took 20 GiB for it, and encoded it again for each part of the prompt: the lane fixes that too, at each start
([upstream.md](upstream.md)). It keeps what it encoded of two such videos in one conversation. With a third, each part of the
prompt encodes them all again: ask about it in a new conversation. On Maximum, ask about one at a time: two together can
pass what its container may hold, and the lane starts again.

**SGLang's cookbook serves this checkpoint with its vision cut off** (`--language-model-only`). That rule comes from its page
for Muse Glimmer 1.0, whose NVFP4 build had no vision weights. Meta Models' NVFP4 of 1.5 has them (1,159 tensors), and Meta's
own command for SGLang keeps them, so the lane does not pass that flag.

The pinned image leaves out the two tokens the model was trained to find around each picture
([SGLang pull request #56401](https://github.com/sgl-project/sglang/pull/56401), open): the end of a text in a small, wide
image was read twice. The lane puts them back at each start, in the container (`lanes/sglang-start-muse.py`), and the journal
says so. Measured on the reference box on 2026-12-25: 72 codes of seven letters, in pictures of six shapes, were read right 46
times without the fix and 72 with it. Counts, tables, charts, small text, several images in order, formats and videos: 33
right of 38 without it, 38 with it.

## Why SGLang, and this image

SGLang 1.0.1 (2026-12-22) does not have Muse Glimmer 1.5: its support was merged into a branch of its own
([SGLang pull request #59492](https://github.com/sgl-project/sglang/pull/59492), on 2026-12-19), whose own request to main,
[SGLang pull request #59635](https://github.com/sgl-project/sglang/pull/59635), was open on 2026-12-25. SGLang's cookbook
serves the model from `lmsysorg/sglang:dev-muse-glimmer-15`, a development image. The lane pins its arm64 build by digest
(`sha256:cb274be032b4430ab38383ef7ae80b16ef3e9db783088dc5e64b0aef79ff6b7c`), built from commit `871b8b40` of 2026-12-18:
18.3 GB to download, 41.8 GB on disk. There is no other image for this model, and the lane moves to a released one once there
is.

Six open changes upstream are followed for this lane (their state on 2026-12-25):

- [SGLang pull request #59635](https://github.com/sgl-project/sglang/pull/59635), the model's support in SGLang's main
  branch.
- [SGLang pull request #56401](https://github.com/sgl-project/sglang/pull/56401), the two tokens around an image. The lane
  fixes that one itself, at each start ([above](#images-and-videos)).
- [SGLang pull request #43018](https://github.com/sgl-project/sglang/pull/43018): a tool argument that is text can come
  out as another type. The lane fixes that one itself too ([tool calls](#tool-calls)).
- [SGLang pull request #49682](https://github.com/sgl-project/sglang/pull/49682): with its vision on, the engine began a
  conversation without an image with two `<|begin_of_text|>`, where the model was trained with one and where a conversation
  with an image has one. The lane fixes that one itself too, on the chat, Messages and Responses routes: the first image of
  a conversation finds in the cache what was read before it (6,160 tokens of 6,361 here, where it found 149).
- [SGLang pull request #59964](https://github.com/sgl-project/sglang/pull/59964): in some cases, most of them a reply
  cut by its token limit, part of the reasoning or of an unfinished tool call can end up in the answer.
- [SGLang pull request #61070](https://github.com/sgl-project/sglang/pull/61070): the assistant only looks at the last 2,048
  tokens of a conversation, and the image keeps a cache for all of them. At the default choice that is 23.6 GB, more than the
  model's own cache (19.9 GB): the change would give most of it back.

## The serving command

`qwen38-muse-glimmer.service` runs, in that image, at the default choice:

```
python3 -m sglang.launch_server --model-path meta-models/Muse-Glimmer-1.5-30B-NVFP4 --revision <pinned sha> --tp 1 --ep 1 \
  --served-model-name muse-glimmer-1.5-30b --context-length 1048576 --mem-fraction-static 0.85 \
  --swa-full-tokens-ratio 0.1 --max-total-tokens 1235968 --max-running-requests 16 \
  --kv-cache-dtype bf16 --reasoning-parser muse --tool-call-parser muse --speculative-algorithm DFLASH \
  --speculative-draft-model-path <the assistant's folder in the cache> --speculative-draft-model-quantization modelopt_fp4 \
  --speculative-draft-kv-cache-dtype bf16 --speculative-num-draft-tokens 16 \
  --sleep-on-idle --enable-metrics --enable-cache-report --config /out/engine-secrets.yaml --host 127.0.0.1 --port 30000
```

- **The cookbook's DGX Spark recipe for the NVFP4 checkpoint**: DFlash with the NVFP4 assistant and 16 draft tokens, both
  KV caches in BF16, the `muse` parsers. Its sampling is the model's own, which SGLang applies to a request that names none:
  temperature 1.0, top_p 0.95, top_k 64.
- **Without the recipe's `--language-model-only`**, which cuts the vision off ([above](#images-and-videos)).
- **The cache, 1,235,968 tokens** (`--max-total-tokens`): a whole request of the window, with the 8 % of a cache the proxy never
  gives one prompt. The recipe names none, and sizes it by its share of the memory, 0.38: on the contributor's box that held
  628,144 tokens, less than the window. The other choices of [context and memory](#context-and-memory) have their own cache
  (`clients/oc-muse-glimmer.py`).
- **The memory share, 0.85**: SGLang counts it on what the box has free as the engine starts, and takes the model's weights out
  of it before the cache. It only has to be enough for the cache asked, which bounds what the lane takes. Maximum asks no
  number of tokens: there the share, 0.67, is the lane's size.
- **`--swa-full-tokens-ratio`**: three of every four layers of the model attend to a sliding window of 2,048 tokens and have a
  pool of their own, this part of the full attention's. SGLang's default is 0.8. The lane gives that pool 120,000 tokens or
  more in every choice, a little over what 16 requests need at most, and the rest of the memory goes to the full attention.
- **`--max-running-requests 16`**: the recipe sets none. On the reference box 32 requests write no more in all than 16
  (196 against 194 tokens/s), and SGLang's graphs for them take 6 GB more.
- **`--memory 28g`** on its container, 21 on Maximum: its processes hold 7 GiB of the box's own memory, 11 once they have read
  several videos, and a video of five minutes 7 more while it is read. Past the bound the lane is stopped and starts again,
  before the box runs out of memory. It does not count the GPU's memory, which the cache and the share bound.
- **`SGLANG_VLM_CACHE_SIZE_MB=2048`**: what the vision encoder made of the videos of a request is kept while the prompt is read,
  8,192 tokens at a time. In SGLang's 100 MB more than 30 seconds do not fit, and each part of the prompt encoded them whole
  again.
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

What is the same: the image, the DFlash-2 assistant, the flags, the choices of window and memory, the images, the reasoning
levels, your clients' limits and the served name, `muse-glimmer-1.5-30b`. Its chat template, its tokenizer and its processor
are Meta Models' files, byte for byte. The name your clients show says which version is served.

What differs:

- **Its weights**: 25.3 GB where Meta Models' are 17.4, its attention in FP8, its MLP in NVFP4, its embeddings and its head
  in BF16. The first switch downloads about 27 GB with the assistant, 25 where the assistant is already there. The
  installer asks 93 GB with the DERISKED checkpoint, its image included.
- **Its memory**: 8.2 GiB more on Compact and Balanced, for its weights are heavier. Maximum takes as much with both, and
  holds a smaller cache with this one.
- **Its sampling**, when a request names none: a temperature of 0.9 where Meta Models' has 1.0, as its card says.

**Slower than Meta Models' checkpoint**, for its attention is in FP8 where Meta's is in NVFP4: 39.4 tok/s on one request
against 57.7, and 239 in all with 16 writing code at once against 354. On the same problems as Meta's, 197 right of 200
(GSM8K) and 161 of 164 (HumanEval). [The whole table](#measured-on-the-reference-box).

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
tools' definitions in the search's result, as on the other lanes, and shows the model the tools the conversation loaded
that way. A tool the search has not loaded stays hidden. Tools stand at the head of the prompt, so the turn after a search
reads the conversation again.

## Your clients' limits

opencode, pi and Claude Code take their limits from the choice the lane's unit names, so a conversation is compacted before it
reaches what the box holds. An answer's tokens include its reasoning.

| Window | Context | Answer | OpenCode 2 compacts at |
|---|---|---|---|
| 128K, any memory | 74,000 tokens | 32,000 | about 58,000 |
| 256K, any memory | 173,000 | 64,000 | 147,000 |
| 512K, any memory | 435,000 | 64,000 | 370,000 |
| **1M, any memory (the default)** | 959,000 | 64,000 | 815,000 |

The window decides, less the room a client's own prompt and its margin of error take (`clients/oc-limits.sh` has the rule):
every cache holds a whole request of its window. System One (`/v1/systemone`) is refused on this lane: it reads one token, and
the model's first is never an answer.

## Measured on the reference box

On 2026-12-25, on an ASUS Ascent GX10 (128 GB, NVIDIA driver 580.196.07), with this lane's image, revisions and flags, and
the GPU clock capped at 2,000 MHz where it can run at 2,411: these speeds are a floor. Both checkpoints at the default choice,
with their own sampling where a tool names none. The long videos and Maximum were measured on the lane as it ships. The memory
of the other choices, the speeds, the long texts and the tool calls came a few hours before its last two fixes (one
`<|begin_of_text|>`, a video prepared in parts), the speeds on a cache of 1,064,960 tokens. The pictures, GSM8K and HumanEval
came with the first of the two, and one more run of `./bench/bench.sh` then gave 59.7 and 45.3 tok/s.

| Measure | Meta Models' | DERISKED |
|---|---|---|
| one request, `./bench/bench.sh`, greedy median, three runs | **57.7 tok/s** (57.0, 59.4, 57.7) | 39.4 (44.7, 39.1, 39.4) |
| the same by kind: reasoning, code, math, free prose | 59.9 to 66.5, 47.9 to 58.9, 64.3 to 103.5, 31.7 to 35.9 | 44.2 to 48, 33.7 to 45.2, 42.8 to 57, 24.7 to 27.6 |
| 1, 2, 4, 8 and 16 requests at once, all writing code | 67, 110, 196, 297 and 354 tok/s in all | 46, 62, 110, 175 and 239 |
| 1, 8 and 16 at once, each a page of prose of its own | 41, 142 and 197 tok/s in all | not measured |
| reading a new prompt of 5,800 and of 22,700 tokens | 1,032 and 1,050 tok/s | 1,154 and 1,122 |
| the next turn of an agent, at 15,900 tokens | 1.0 s: only what it adds is read | 1.2 s |
| a sentence to find in 60,000, 200,000 and 800,000 tokens | found in each, in 62 s, 240 s and 26 min 29 s | found in the first two, in 57 s and 221 s |
| pictures and videos whose answer is known; codes in pictures | 38/38; 72/72 | 38/38; 72/72 |
| GSM8K, 200 problems, `low` effort | 195 and 195 right, in two passes | 197 |
| HumanEval, 164 problems, `low` effort | 162 and 160 right, in two passes | 161 |
| tool calls (`tools/tools-check.py`) | 15 cases of 15 | 15 of 15 |
| ready after its start | 131 to 170 s, 267 the first time | 204 s |

Claude Code, opencode, Hermes, pi, LiteLLM, the OpenAI and Anthropic SDKs and fetch from Node and from Bun answered through the
proxy. None of them sent a temperature of its own, so the model kept Meta's.

## Measured by its contributor

On their DGX Spark (128 GB, Ubuntu 24.04, NVIDIA driver 580.178.04), from 2026-12-21 to 2026-12-23, with the image and the
revisions pinned here, text only and eight requests at most, as the lane was then. More figures, with their conditions, are
in [BENCHMARKS.md](BENCHMARKS.md#muse-glimmer-15-30b-nvfp4).

| Measure | Result |
|---|---|
| `./bench/bench.sh`, with `--max-running-requests 1` | 58.6 tok/s, greedy median of three runs |
| eight requests of about 8,000 tokens | 68.9 tok/s in all, the prompts' reading included |
| one prompt of 998,061 tokens, with `--max-running-requests 1` | its needle found, in 34 min |
| memory available at its lowest | 46.7 GiB, under eight requests |

## Install, load, remove

Every install sets up the lane's unit, on demand: its first Load from the cockpit pulls the image, fetches the checkpoint
and the assistant (19.3 GB), and starts it. `./install.sh --with-muse-glimmer` installs it whole and proves it,
`--no-muse-glimmer` leaves it out of a run. The installer asks 85 GB of disk: 20 for the two checkpoints and 65 for the
image while it is pulled. From a terminal:

```bash
./lanes/prepare-lane.sh muse-glimmer     # its image, once
./switch-model.sh muse-glimmer           # its checkpoints, its unit, the boot and opencode; then the commands it prints
```

`./lanes/install-muse-glimmer.sh --uninstall` removes it and keeps the checkpoints. `MUSE_GLIMMER_TARGET` names the
checkpoint: `muse-glimmer`, the default, or `muse-glimmer-derisked` ([above](#the-derisked-version)).

## Testing slow weight loads

If reading the checkpoint takes minutes on a local SSD, time that step separately from compilation and graph capture.
To test buffered reads on an idle box with this lane already installed, run
`MUSE_GLIMMER_LOAD=eager ./lanes/install-muse-glimmer.sh --units-only`.
To undo it, use `MUSE_GLIMMER_LOAD=default ./lanes/install-muse-glimmer.sh --units-only`.
Both commands refresh the whole service definition from this checkout and can replace a pending update.
The loader changes at the next start with the new definition. The restart policy can change as soon as
systemd reloads the unit, even while the old process is running. If the installer reports a waiting update,
check it in the cockpit and use **Load** once its prerequisites are present.
A fresh install or `./install.sh --recommended` uses the engine default unless explicitly overridden.

The experimental mode pairs SGLang’s `--weight-loader-disable-mmap` with
`--model-loader-extra-config '{"enable_multithread_load":false}'`. The loader reads shards sequentially.
Disabling mmap alone can leave several full shards and their decoded tensors in host memory at once.
Even sequential reads can overlap in memory while a shard replaces its predecessor. The container still has
28 GiB on Compact and Balanced, 21 GiB on Maximum. An update keeps the experiment when the engine image,
model and drafter revisions, memory settings and remaining engine arguments are unchanged.

On one 128 GB GB10 box with driver 580.196.07, the base checkpoint at 128k Compact and a warm file cache,
we compared 16 starts in both orders with a fresh compilation cache at each start. The GPU clock was capped at
2,000 MHz and the CPU ran with its factory limits. Mean time to a healthy service fell from 276 to 233 seconds.
The main and draft weight loaders together went from 59 to 13 seconds. The mean peak memory charged to the
container rose from 8.2 to 16.5 GiB. These timings cover startup only. Other drivers, profiles and storage
conditions can give different results.

The two checkpoints and three memory settings have different memory requirements. A successful load on Compact
does not establish headroom on Maximum or with a different checkpoint. A switch to a different checkpoint or profile requires
an explicit choice while experimental loading is selected. For the cockpit, restore the default with the installer
before switching. In a terminal, prefix the switch with `MUSE_GLIMMER_LOAD=default` or, only for a monitored
test, `MUSE_GLIMMER_LOAD=eager`.

This can raise peak host memory during startup. Watch available
memory and the container’s memory events. In eager mode the generated unit sets
`Restart=no`. This disables automatic restarts by systemd even after unrelated crashes.
The cockpit also withholds automatic recovery if it detects the experiment, a
local override, or cannot verify the running container and the next start. Local
systemd overrides can still change its own restart policy. Boot and manual
starts remain available. Check the journal and memory events before trying again
from Lanes. Restore the default to resume normal recovery. Keep the memory
limits in place.

## Licence

Meta Models' two checkpoints, the model and its assistant, are published under the Apache License 2.0, and their card asks
that the model be used within Meta's
[Muse Glimmer Usage Policy](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B/blob/main/USAGE_POLICY.md), which their
repositories carry (`USAGE_POLICY.md`). Read it before you serve the model to others. The DERISKED checkpoint is under the
Apache License 2.0 too, its repository does not carry that policy, and point 8 of the policy speaks of removing safety
measures ([above](#the-derisked-version)). [licenses.md](licenses.md) lists every lane's.
