# The DeepSeek V4.1 Flash 1214 lane (beta): DeepSeek's mixture of experts on ds4-dfm-rs, the box its own

**In beta.** DeepSeek's `DeepSeek-V4.1-Flash-1214` (MIT) in Baekpica's hVQ pack for ds4-dfm-rs,
`Baekpica/DeepSeek-V4.1-Flash-1214-VQ-GGUF` (MIT), served by ds4-dfm-rs's own server (MIT) from the image its project
publishes, pinned by its digest. It serves on the text lanes' port, behind the same proxy and key, as model
`deepseek-v4.1-flash`, OpenAI or Anthropic dialect alike: text and images in, its reasoning returned apart, its tool
calls parsed, one request at a time with a window of 524,288 tokens. It takes the box alone, and it is never a box's
default: a box serves it only once its operator loads it.

The pack fits one DGX Spark by its own design. Its 384 routed experts are vector-quantized by 8 dimensions, about 1.6
bits a weight (one codebook per layer, 13 bits a code on layers 0 to 13 and 12 on 14 to 39), the rest of the model in
Q4_K with DeepSeek's three MTP draft towers: 113.6 GB, all of it resident in memory. DeepSeek's own two Engram tables
(203.1 GB, the checkpoint's own shards) stay on the disk, and the engine reads their rows as the tokens need them.

The numbers on this page were measured on the reference box (an ASUS Ascent GX10: GB10, 128 GB) with the pinned image
and files: on 2026-12-16 and 2026-12-17 with the engine run by hand at the unit's settings, and on 2026-12-17 through
the lane itself (its unit started by the cockpit's Load, the requests sent through the proxy), said as such. All of
them with the GPU clock capped at 2,000 MHz and every other lane stopped: its speeds are a floor.

## The files

The lane takes the pack at its pinned revision (`bf762e52`, 2026-12-15), each file pinned by its sha256 and its size as
the Hub's LFS pointers give them, equal to the pack's own `SHA256SUMS` (`lanes/deepseek-v41-files.txt`; `check-pins.sh`
asks them every day), fetched by `gguf-fetch.py` into a cache of their own in the lane's folder,
`~/.local/share/qwen38-deepseek-v41` unless `DEEPSEEK_V41_DIR` names another (kept for the runs after, the Loads from the
cockpit included):

| file | what it holds | size |
|---|---|---|
| `DeepSeek-V4.1-Flash-vq8sh14-q4k-mtpnative.gguf` | the model, which the pack ships as 40 byte ranges: assembled on the box in their order, each range deleted once appended (one range of disk more, not the model twice), and checked whole against its own sha256 | 113.6 GB |
| `DeepSeek-V4.1-Flash.vision.gguf` | the vision tower | 1.0 GB |
| `deepseek-engram/model-00047-of-00048.safetensors`, `-00048-` | DeepSeek's two Engram tables, as DeepSeek publishes them | 203.1 GB |

317.6 GB in all, and 3.7 GB of image: 322 GB for the lane, and up to 16 GiB more in its folder as it serves, the
conversations' KV checkpoints its engine keeps on disk (`kv/`, below), which the room asked before a download counts. A
file already in the folder, or a link there to the same file on another disk (a box that keeps the pack elsewhere), is
checked against its pin once (its sha256, recorded with its size and its date) and used where it lies: the model's
window is written in it there (below), a link's file too, which its install says. A link whose file is not the one its
pin names (a pin moved, or its file gone) is never replaced by a download, which would leave its file on the other disk
and the new one in the folder: the install stops before fetching anything and says what to do (that file put there, or
the link removed). The lane's unit names a mark of the pins its version sets (`.checked/pins-...` in the folder), made
once its files are found checked against them: it does not start without it, and a version that moves a pin names
another mark, so that an update leaves its new unit waiting for the lane's Load, which fetches what moved. The marks
stay through that download and go only as a file the unit in place serves is replaced, or found changed since its check
(its size or its date not its record's: a copy cut short, a disk's error): a download that fails or is cut short leaves
the lane serving what it served, its unit still starting after a crash or a reboot, and the cockpit's Load checks its
files against the pins whenever the mark is missing.

**The Engram on a fast disk.** The engine reads Engram rows for every token, prefill and decode alike. From the box's
internal NVMe disk it computed a prompt of 128,885 tokens at 1,687 tokens/s; from a USB disk, at 157 (2026-12-16). The
install refuses tables on a USB or a rotating disk (`DEEPSEEK_V41_SLOW_DISK=1` serves from one anyway, kept for the runs
after as the folder is, and forgotten when given as anything else). The model itself is read once, at the start, from
any disk.

**The seccomp profile.** The engine reads those rows with io_uring, which Docker's default profile refuses: it then
reads them one at a time, and a prefill ran ten times slower again (51 tokens/s, 2026-12-16). The lane's container runs
under Docker's own default profile with the three io_uring calls allowed, which the install writes to
`~/.config/qwen38/seccomp-deepseek-v41.json` from Docker's file at a pinned commit, checked against its sha256, nothing
else changed.

## The window: 524,288 tokens

ds4-dfm-rs reads V4.1's window from the model's header alone (`deepseek4.context_length`, 1,048,576 as the pack
publishes it) and refuses `--ctx` for it. Before each request it asks the box twice the prefill's peak of available
memory (`MemAvailable`), and it counts that peak on the whole prompt, a turn that reuses the conversation's KV included:
3,210 MiB for a prompt past 524,288 tokens at the pack's window, 276 MiB less below it (its index draft halves) and less
again for a shorter one, and 904 bytes less per token the window is shorter (its KV).

Measured at the pack's window on 2026-12-16, the engine started at the unit's memory gate: a first prompt of 1,000,004
tokens ran (22 tok/s, 2.30 GiB left at the lowest), but its next turn was refused, short by 1.2 GiB; at 515,604 tokens
a conversation's next turn passed with 0.4 GiB to spare, and a second prompt of that size with 0.3. On 2026-12-17 a
conversation of 64,000 tokens with one image asked 7.4 GiB, about all the box has beside the model once the lane has
served. So the lane gives its clients 524,288 tokens and writes that window in the model's header, in place
(`lanes/gguf-window.py`, the 8 bytes of one value; the model's size does not change), then checks the file as it serves
it against its own pin: each request asks 904 MiB less (6.5 GiB for that conversation). That key bounds the engine's
context and sizes what it allocates, and nothing it computes reads it (its RoPE reads the model's original context, a
constant of 65,536).
`./lanes/install-deepseek-v41.sh --uninstall` and `./uninstall.sh` write 1,048,576 back, the model as the pack publishes
it, when they keep the files.

A conversation the admission refuses gets the engine's own error (an HTTP 500, or an error event in a stream that has
started): "prefill needs N MB peak (admission 2x), only M MB available". The proxy logs it once, and keeps the images
it can out of the next turns (below).

## The engine and its settings

`cr.hf.co/baekpica/ds4-dfm-rs@sha256:ef6b6729...` (arm64, CUDA 13.5.1, built for the GB10, created 2026-12-16), read in
the registry; it ran on the reference box's driver of the 580 branch (CUDA 13.0).

| setting | why |
|---|---|
| `--seccomp` the profile above | the Engram's rows read with io_uring |
| `--ipc host --ulimit memlock=-1`, no memory limit | as its project's reference container runs it: the engine reads the model through the host's page cache, which a cap would evict |
| `--user` the box's user, `HOME=/tmp` | not the image's root |
| the model, the vision tower and each Engram table mounted read-only by its own path | where the install found them whole |
| `--model-id deepseek-v4.1-flash` | the name it serves under |
| `--mem-budget-mb 110000 --mem-floor-gb 4` | the memory the model may hold (its project's figure for a 128 GB box), and the 4 GiB of the box the engine keeps free |
| `--kv-disk-dir /kv --kv-disk-space 16G` | the conversations' KV checkpoints kept on disk, in the lane's folder: a conversation an agent comes back to after another one starts from its checkpoint |
| no `--ctx` | the window is the header's, one request at a time (the engine's serial lane for V4.1) |

The unit starts it only when the box has 116 GiB available (`DEEPSEEK_V41_MEM_GATE_GIB`, kept for the runs after): it
waits 10 minutes at most for memory still coming back, then stops and says why. The lane takes 107.6 to 109.2 GiB once
ready (twelve starts, 2026-12-16 and 2026-12-17), and a start from 116.0 GiB served a prompt of 515,543 tokens. The sampling
a request does not set is DeepSeek's (temperature 1.0, top_p 1.0), the engine's own default. The engine has no key of
its own: it listens on the loopback only, behind the proxy.

The engine drafts with the model's own MTP towers (`mtp=auto`): the pack's maker measured no acceptance on this
checkpoint; the engine's log of 2026-12-16 gives 2.69 tokens a round on one request.

## Memory: the box its own

| what | measured |
|---|---|
| MemAvailable before the start | 116.0 to 117.8 GiB |
| once ready | 9.5 GiB (9.46 GiB at rest 30 s later) |
| lowest seen | 4.3 GiB (4.26), under prompts of 518,269 tokens, sampled every half second through its whole proof |

That leaves nothing for another lane: the lanes beside every lane (embeddings, Clipstral, OvisOCR3) and the speech lane
refuse to start beside it or while it is the boot lane (their units' heads, the speech lane's launcher), its Load from
the cockpit stops them first, `./switch-model.sh deepseek-v41` names them to stop, and its proof refuses to run while
one of them serves (`./install.sh`'s proof of it stops them, then starts them again, a run cut short included, once the
lane is stopped, a minute and a half at most, or says the command that does it). The speech lane's card keeps its Start
disabled then, and says why. Its unit conflicts with every other engine unit, as each engine unit does. A 64 GB DGX
Spark refuses it: its model alone holds 105.8 GiB.

## Speed and tool calls

| what | measured |
|---|---|
| ready, from its start | 169 s, its model read from a USB SSD (its Engram tables on the internal NVMe disk) |
| decode, one request (median of three) | 32.2 tok/s (31.4 to 33.5), its first token in 0.47 to 0.50 s |
| prefill, its Engram rows read from the NVMe disk | 1,653 tok/s at 204,660 tokens, 1,434 at 518,269 and 1,433 at 518,207 (1,674 at 29,688 with the engine by hand, 2026-12-16) |
| needles at 204,660, 518,269 and 518,207 tokens | found, two needles |
| a conversation's next turn at 518,284 tokens | its first token in 0.89 s (its KV reused) |
| an image after a conversation of 204,660 tokens | read, its answer in 6.7 s |
| 24 tool-call tasks, effort 75, three passes | 24 of 24 each pass |

## Reasoning

DeepSeek V4.1 reasons only when a request asks, and ds4-dfm-rs reads the clients' fields its own way. The proxy (v6.73)
sets what a client means on this lane alone:

- ds4 reads a chat request's level at its top alone (`reasoning_effort`: max, high, low, none, or an integer from 1 to
  100) and never `chat_template_kwargs`, where opencode's variants put it on every lane of the box: the proxy moves it
  to the top, and `enable_thinking` there (or DeepSeek's own `thinking`) becomes ds4's own switch;
- a chat request that names no level and no switch (opencode without a variant, Hermes, pi, the SDKs) gets
  `reasoning_effort` "high": the lane serves a reasoning model with its reasoning on unless asked off;
- Claude Code (2.1.345, through `claude-local`) asks `thinking {"type": "adaptive", "display": "omitted"}` and the
  effort high, and ds4 reads a thinking field as a switch that keeps the effort from turning the reasoning on: the
  field goes, and the effort decides (none turns it off). Claude Code keeps the reasoning that comes back all the
  same, in its own stream: in three runs of one task with an image (its Read, then its answer, 2026-12-17), the model
  reasoned on three turns of six and answered straight on the others, by its own choice;
- Claude Code with its thinking off (`MAX_THINKING_TOKENS=0` or `CLAUDE_CODE_DISABLE_THINKING=1`) sends the effort and
  no thinking field, which ds4 would take as a request to think: that request gets thinking disabled, as the Messages
  API means it;
- a level or a switch of the client's own goes as it came.

opencode's entry for this lane lists four variants by the engine's names (high, max, low, none) and sends the
reasoning of the turns before back in `reasoning_content` (`interleaved`). Its limits: a context of 435,000 tokens and
64,000 of answer on opencode 1.x; on opencode 2, 519,000, 518,000 of input and 64,000 (`clients/oc-limits.sh`).

## Images

The vision tower reads PNG and JPEG images, up to 1,024 tokens an image (a patch of 14 pixels, merged 3 by 3). The
engine refuses a whole request it cannot take, at every turn after an image it refused, which an agent's conversation
keeps: a WebP or a GIF, an image of more than 10 MiB or 20 MiB of images in one request, more than 16,384 pixels a side
or 128 MiB of pixels decoded, an image it cannot decode, and an image its memory admission refuses (about 1.1 GiB of
peak an image, 2.2 GiB of what it asks). On this lane alone the proxy says each such image to the model in words, in the
image's place and the same words at every turn, so that the conversation goes on and its KV stays reusable:

- a format it does not read, on the turn the person sends it, gets the engine's own 400, which says so; an image
  declared as another type than its bytes say goes with the type its bytes say;
- an image past its size or its decoder's limits, or past the request's 20 MiB from the oldest;
- from the oldest, the images the admission would refuse beside the prompt, by the engine's own account of their bytes
  against `MemAvailable` at the window the engine says, while no other request is on it (the engine reads its memory as
  it starts each request, one at a time: read during another one's prefill, the memory is short by that one's peak, and
  the image then goes, the engine deciding; another request is one the proxy relays, or one the engine still holds by
  its `/metrics`, as a request whose client left until its next prefill chunk of 2,048 tokens), or that it did refuse,
  for memory (the oldest of its images, as many as the others need, by its own account of its peak and of the memory it
  read) or with its 400 (the proxy reads the engine's answer as it relays it): kept out of the conversation's later
  turns too.

The DeepSeek image token written as text in a prompt (an agent reading DeepSeek's or ds4's own code) made the engine
refuse every request after it: the proxy escapes it.

## What it does not have

- No second request at a time: one window, one request. Its KV checkpoints on disk bring a conversation back after
  another one.
- No System One, no cache flush route: the cockpit and the proxy name the SGLang lanes for the first, and the engine
  keeps its checkpoints itself.
- No `/tokenize` and no count route: the proxy counts a prompt's tokens itself for `/v1/messages/count_tokens`.
- No window past 524,288 tokens on a 128 GB box (above).

## Installing, loading, removing

A plain install puts the lane's unit in, and its first Load from the cockpit pulls its image (about 3.7 GB), fetches its
files (about 318 GB), assembles its model, writes its window and its seccomp profile, stops the lanes beside every lane
and starts it; `--with-deepseek-v41` does all of it at install and proves it serves, `--no-deepseek-v41` leaves it out
of that run. From a terminal: `./lanes/install-deepseek-v41.sh --prepare`, then `./switch-model.sh deepseek-v41` and the
commands it prints. `./switch-model.sh deepseek-v41 --clients` writes opencode's limits.
`./lanes/install-deepseek-v41.sh --uninstall` removes its unit and its container, gives the boot back to the text lane
it took it from, writes the model's window back, and keeps the pack's files and the image, said, for you to delete: in
a folder of your choosing, the command it prints names the lane's own files alone, and the records of that folder and
of the settings you gave the lane stay in `~/.config/qwen38` for a next install (`./uninstall.sh` takes them with the
config).
