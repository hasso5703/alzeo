# The cockpit

The full tour: what the cockpit is, how it is installed and what it binds to, the table of its views, then what it looks like and everything else.

## Installing it, and what it binds to

A local dashboard for this stack: what is served right now, whether it is
healthy for real, and the handful of actions you would otherwise type by hand.
A stdlib backend (cockpit.py and six modules beside it), no pip and no venv. Since v1.12 `install.sh`
installs it as step 10/10, once the engine has answered a real generation, and
prints its URL as the last thing it says. You do not run anything else:

```bash
curl -fsSL https://get.alzeo.ai | bash
# ... ends with:  ▶ OPEN THE COCKPIT:  http://<address>:30090
#                 on this box's own screen: http://localhost:30090
#                 and a sign-in code of eight digits, valid once for 10 minutes
# the login is that code, or the API key from ~/.config/qwen38/api-key;
# ~/dgx-spark-qwen38/dashboard/cockpit-code.py gives another code
```

On a first install it binds the box's **tailnet address** when there is one, so
the page opens from your laptop or your phone over a private network, and
`127.0.0.1` otherwise. Since v1.59.1 it answers on the box's own `127.0.0.1`
whatever that address is, so `http://localhost:30090` opens it on the box's own
screen and through an SSH tunnel, and an address that is not there yet (Tailscale
slower than the cockpit at boot) no longer ends it: the box is served at once, the
address as soon as it exists, and a banner says which one does not answer.
A re-run never changes the bind: `install-dashboard.sh`
converges on the installed unit, so an upgrade cannot flip a reachable cockpit
back to loopback. Install it alone, or change the bind, with the same script:

```bash
dashboard/install-dashboard.sh          # DASH_PORT=30090 by default
```

To open a loopback-bound cockpit from another machine, set `DASH_BIND` and
re-run it:

```bash
DASH_BIND=0.0.0.0 dashboard/install-dashboard.sh        # every interface
DASH_BIND=$(tailscale ip -4) dashboard/install-dashboard.sh   # that interface only
```

Then browse `http://<the box's tailnet or LAN address>:30090`. The login is the same API key, or a sign-in code of eight
digits that `dashboard/cockpit-code.py` gives on the box, in a field of its own (valid once within 10 minutes, five at
most, kept in the config folder at mode 600; a code goes after 30 wrong codes tried during its life, from every address
together, and one drawn before the cockpit last started signs nothing in). "Keep me signed in on this browser for 30
days" keeps the session that long on that browser, where it lasts 12 hours and the browser's run otherwise; Sign out
ends it for good (when the config folder cannot be written, it signs this browser out all the same, and the sign-in page
says a copy of its cookie elsewhere still signs in), and Settings has "Sign out on every browser", asked first, which
ends every session, the kept ones, the page's open streams and the Agent's open terminals too (a terminal within 5
seconds, the Agent's event stream and its downloads at their next piece of data, a document's pages before their next
page), by a new secret on disk, and drops the codes not used yet (when they cannot be dropped, the sessions end all the
same, and the codes within their 10 minutes). It is all over plain HTTP, where the key and the codes travel as typed and
a kept cookie lasts 30 days: the session cookie is `HttpOnly` and `SameSite=Strict`, every mutating POST carries a CSRF
token and a login posted by a page of another site is refused before it counts as one of the five tries a minute, but
there is no TLS, so this belongs on a tailnet or a LAN you trust and never on the open internet. On an already installed
cockpit, change it in place:

```bash
sudo systemctl edit qwen38-dashboard    # [Service] Environment=COCKPIT_BIND=0.0.0.0
sudo systemctl restart qwen38-dashboard
```

That moves the page only. The Agent view's relay keeps its own address,
`COCKPIT_AGENT_BIND`, which a re-run of `dashboard/install-agent.sh` keeps too: set it in
the same drop-in (`Environment=COCKPIT_AGENT_BIND=tailscale`, or an address), or re-run
that script with `AGENT_BIND=`.

From a computer that is on neither the tailnet nor an address the cockpit answers on, an SSH
tunnel carries both ports, the cockpit's and the agent relay's:

```bash
ssh -N -L 30090:127.0.0.1:30090 -L 30091:127.0.0.1:30091 <you>@<the box>   # then http://localhost:30090
```

When these ports are taken on that computer (another box's tunnel), any two that follow each
other do: `-L 31090:127.0.0.1:30090 -L 31091:127.0.0.1:30091`, then `http://localhost:31090`. In
NVIDIA Sync, which keeps a port's number on both sides, it is two custom entries (Settings, Custom,
Add New), port 30090, opened in the browser, and port 30091.

The cockpit talks to the engine and to the proxy where the proxy's unit says they answer, read at
its start with the unit's drop-ins: `PORT=` and `PROXY_PORT=` of the installer, and a certificate
named in `QWEN38_TLS_CERT` (a proxy that speaks TLS is spoken to over TLS on loopback). The unit's
`COCKPIT_ENGINE` and `COCKPIT_PROXY` win where they are set.

## The views, and what each one answers

Every panel answers one question about this box, and the view it sits in is the
question you had when you opened the page.

| View | What it answers | What you can do there |
|---|---|---|
| **Now** | Is the box serving, and on what? The pool of unified memory and what holds it, the 24 lanes with their engines and versions, what starts with the box, activity (how far a long prompt has got), the last events | Load a lane from the rack; choose the lane the box starts, or none, and the lanes beside that start with it (At boot, under the rack); the Engine actions button at the top, on every view, runs a smoke generation, flushes the prefix cache, aborts every generation, writes a diagnostics bundle and fits opencode's limits |
| **Agent** | opencode's own web interface, framed behind this login | Run a session on the box from a laptop or a phone, no terminal |
| **Lanes** | Which lanes exist, which one serves, each one's versions by their official names and its engine with its version, what the probes and containers say, the engine's facts and the proxy | Act on any lane this repo installed: Load runs the switch-stop-start journey in one path |
| **Traffic** | What the engine and the proxy each did with the same traffic: live feed, abandoned-request guard, pool and decode, and the last 5 minutes from the engine's own counters (prompt tokens from the cache, decode speed, first token, tokens per second) | Read a dead decode from both sides of the wire |
| **Machine** | Unified memory, the GB10, the CPU, and whether the safety belts are holding | Watch the memory edge this hardware actually has; cap the GPU clock (none by default, 2,400, 2,200 or 2,000 MHz), each cap with what it cost and gave on the reference box; set [the box itself](#the-box-itself): the processor's highest clock, the kernel's anti-freeze, the models' disk, the memory guard |
| **Multi-Spark** | Which models run here and on my paired Sparks? | Check local links and models in read-only mode. Since v1.75.0, [enable the beta controls on one Spark](multi-spark.md#try-it-on-one-spark) or [request control of a peer](pair.md#multi-spark-beta) with both owners' agreement. Switch one installed text lane per Spark and [review a trial report](multi-spark.md#share-a-trial-report) |
| **Notifications** | Every notice the line at the top of the page has shown, kept in this browser: pinned first, then newest first, each a heading with its words, when it was first seen and whether it still shows (v1.64.0) | Mark a notice read, star it or pin it; the unread count is on its rail entry, in Maintain above Library, and the notices' panel leads here. A notice gone for a minute and back is unread again; one missing for less, or for as long as an update runs, keeps its marks, and two tabs of the cockpit share their marks |
| **Library** | Every target as data: recipes and the engine each runs, drift against what is running, what each disk holds, registry of what is on disk, upstream watch, full inventory (`./uninstall.sh --list`) | Download a target's checkpoint; free a disk one item at a time: delete a model, an engine image, a lane's runtime, a flash lane's table or the diffusion caches and keep the rest, each after its plan (what it frees, what brings it back) and refused while something uses it. `./uninstall.sh` is for the whole stack |
| **Recipes** | Which 27B and Flash-Next profiles can I preview for each Spark size? | [Preview a recipe](#preview-a-recipe) (beta), check the local inventory and copy or reopen a selection |
| **Updates** | Each part of the box, the version it runs, the newest one known and how it is updated (v1.66.0): Alzeo (the latest release, its channel), opencode (the version this release installs), the NVIDIA driver and the CUDA it serves, DGX OS and the package updates apt has waiting (how many, how many for security, Ubuntu's phased updates aside), NVIDIA's packages among them (held ones said), the BIOS, each installed lane's engine image and whether it is on the disk; and **What's new**, each release this box does not run yet with its title, its date and its notes, read before the update | Read only: Check again reads it all now (it is kept 10 minutes otherwise); Alzeo's update is the command under the table, run in a terminal on the box, since sudo asks for a password there. DGX OS, the driver and the firmware are updated with NVIDIA's DGX Dashboard or apt on the box, never from the cockpit: it never runs fwupdmgr, and its versions ask no network (apt's lists are the ones the box refreshes; What's new reads GitHub's releases, on a box that is behind, as SECURITY.md says). Its entry in **Maintain** says when a release is out |
| **Decide** | The typed-decisions endpoint, from a browser: is it served, and what does it answer? | Ask the lane with prefilled examples, copy the matching curl, read the probabilities |
| **Image** | Qwen-Image 2.1 or MiniMax-H3-Image, the image lane that serves: generation, editing with up to ten references, native RGBA (Qwen-Image 2.1), up to 16.9 megapixels (MiniMax-H3-Image) | Generate and edit at the model's defaults (**Reset**), start from the sample prompts, follow each stage of a request, copy the matching curl |
| **Video** | MiniMax-H3, when it is the serving lane: text to video with joint video-and-audio, first/last-frame conditioning | Generate at the cookbook's defaults (**Reset**), follow the request to completed, play and download the MP4, copy the matching curl |
| **Transcription** | NVIDIA Nemotron Transcribe, when it is the serving lane: speech to text from a file or the microphone, through the cockpit's relay with the box's key | Drop or record a wav, mp3 or flac (the formats the lane reads), pick the language or let it detect, copy the transcript or download the `.txt`, copy the matching curl |
| **OCR** | OvisOCR3, the lane that reads documents beside the lane that serves: PDFs, scans and photos, page by page, through the cockpit's relay | Drop, paste or photograph documents, pick what to read (text, tables and formulas, Markdown, text alone, formulas, fields by name), see each page beside what was read on it, copy or download it as `.md`, `.json` or `.csv`, save it for the agent |
| **Logs** | Live logs, the last 40 events, recent jobs | Tail or follow a service's log, read what each recent job printed |
| **Settings** | The repo itself, opencode integration, whether a newer release is out (by its title, with a link to its notes), a link to the notes of the release that runs, the cockpit's own settings | Fit opencode's limits to the engine that serves; copy the command that updates the stack, which runs in a terminal because the installer needs an interactive sudo |

## Preview a recipe

In **Recipes** (beta), choose the size of the **Target Spark**, then a lane, model
and serving profile. For example, on a 128 GB target, choose **Flash-Next**.
Compare **Concurrency** with **Throughput**. The maximum running requests
go from 8 to 24 and speculative decoding turns off in the preview.
Your current model keeps running.

| Target | 27B | Flash-Next |
|---|---|---|
| 64 GB | Four NVFP4 variants with native context | Unavailable |
| 128 GB | Six variants with **Native context** or **1M context** (1,010,000 tokens) | Three variants with Context, Concurrency or Throughput |

These are the combinations offered by the built-in templates. **Native** leaves
the context length to the engine. The request limit is an upper bound. Actual capacity also depends on
request length and available memory. Flash-Next Context and Concurrency
use a smaller draft vocabulary when a token map is available. If the installer
finds the map, the launcher expects that file. Otherwise, with the default
settings, the launcher checks at startup and can run without it. The preview
doesn't check for this file.

**On this Spark** describes the box you opened, even when you preview another
size. **Listed** means the local inventory contains that revision or image.
**Not listed** means the inventory lacks that image or complete model revision.
**Unknown** means Alzeo could not establish its presence. Choose **Refresh inventory**
after a download. If the installed lane uses the same checkpoint,
the difference count covers the settings Alzeo can compare. The preview
does not check free memory or start a service.

To use the same selection elsewhere, choose **Copy selection**. In the other
cockpit, expand **Open a copied selection**, paste the JSON and choose
**Preview selection**. The JSON contains a format version, recipe ID, target
memory size, profile and fingerprint. It leaves out local paths and inventory.
The receiving cockpit looks up the definition in its own copy of Alzeo.
A template change on either machine can change the fingerprint even when
the visible settings stay the same. If that happens, select the profile
manually to review the definition on this Spark.

You can also read the profiles with an authenticated `GET /api/recipes/plans`.
The response includes the local memory class in `memory_gb`, the inventory
time in `inventory_at` (Unix seconds, or `null` if unavailable) and an array of
`profiles`. Copy only the `selection`
object from the profile you want. An unavailable profile has an `error` field
instead. Read `local.drafter` only for `preview.draft.algorithm` set to
`DFLASH`. A `null` value means the inventory is inconclusive for that separate
draft model. Flash-Next has no separate draft model, so this field is always
`null` for Flash-Next. Use `?refresh=1` for a fresh inventory.

The beta reads the built-in profiles only. Your own recipe files are in
**Library**. Use **Lanes** to manage the installed models.

## What it looks like

![The cockpit's Now view: one pool of unified memory and what holds it, the lanes in their rack with their makers' marks and the serving one edged in green, and below them the requests and the timeline](img/cockpit-now.png)

*Now: one pool of unified memory, lanes that take turns in it, and which one holds the box. The timeline is the engines' own state transitions, including the kernel's GPU-allocation refusals that precede the memory edge on this hardware.*

![The Lanes view: each lane with its maker's mark, every version it can load in one row of buttons with the one serving marked in green, its Load or Stop button, its facts and its last five boots](img/cockpit-lanes.png)

*Lanes: each lane with what it serves, its engine, what its boot takes here and one button that loads it: switch, stop, start, each step asking first and showing its command. More, on a card, has the rest: its checkpoint, its last boots and the KV pool each one won. The bar over them shows one kind of lane, or the installed ones, and goes to the one that serves.*

A lane installed on demand says so on its card (built at its first Load): its Load builds it first,
as you, with no sudo (`./lanes/prepare-lane.sh <lane>`, with the target it loads for the two Qwen lanes,
whose preparation fetches that checkpoint), then switches, stops and starts. Its Start, which starts
the unit as it is with no switch, appears once a Load has switched to it: before, the unit had no
checkpoint or chat template to run.

The sheet of a Load says what it downloads before the first click: the checkpoint not here (its size),
begun (the rest of it) or on the box, as Library reads it, and the room on its disk, with a warning when
it does not fit.

**What starts with the box.** A Load gives the boot to the lane it loads (Mistral 5 Nano's asks first), so
the choice is one press away, in two places. Each lane's card has a switch, **Start at boot**, on when
the lane starts with the box: turning it on makes a prepared lane the one the box starts, at the version
its unit is set to (the card's versions are its Load's), with its switch up to the boot and no further
(`./switch-model.sh <target> --boot-only`: no engine, client or service is
touched, and the lane that had the boot is named before the click, since the box starts one lane at most;
opencode and the Agent keep the model of the lane that serves, after the next boot too, which Settings
says under OpenCode); turning it off on the boot lane leaves the box with none
(`systemctl disable` of its unit). On **Now**, the **At boot** panel under the rack says the same as one
choice: **No lane**, or one of the lanes that can take the boot, the one the box starts lit. The
embeddings lanes, OvisOCR3 and Speech run beside the lane that serves, so each has a switch of its own
there and on its card, **Start with the box** (`systemctl enable` and `disable` of its unit). A press
asks first, with the exact command, and a switch moves once systemd has changed what the box starts. A
lane never loaded is not offered the boot: its first Load prepares it. An update keeps the choice: a box
with no lane at boot keeps none ([operations](operations.md)), and no lane beside is put back at boot.

![The Traffic view: the running, waiting and KV counters, the requests the keepalive proxy relayed with client, route, size, duration and outcome, and the abandoned-request guard](img/cockpit-traffic.png)

*Traffic: both sides of the wire. The feed is what the proxy relayed; the guard is whether any client walked away from an answer the engine is still generating. The Running and Waiting counters come from the engine itself, and when it counts requests in flight that the proxy did not relay (a client that talks to :30000 directly, a bench), the view says so in place of the empty table's message, the badge follows the engine's count and names where it was read, and with rows present a note says how many of the engine's in-flight requests went direct. The NVIDIA Nemotron Transcribe lane's in-flight requests are read on its own port (llama.cpp's `/metrics`, with the box's key in the header, read by the cockpit and never sent to the browser) and shown beside the table, with their port, while the lane serves.*

For streamed Responses requests, an HTTP 200 can still end in a failure. In **Traffic**,
`RESPONSE FAILED` means the stream reported a failure or an error without any
explicit outcome. `RESPONSE INCOMPLETE` marks a partial response, for example when
generation reaches its output limit. The `pair` suffix means the other box served it.
The proxy reads the SSE event name or, for unnamed events up to 64 KiB, the JSON
object’s top-level `type`. A malformed or larger unnamed event may go unclassified.
An `ok` row records the relay outcome and does not guarantee a complete answer.
Neither the response text nor the upstream error message is added to the feed.

The proxy checks for an engine failure separately. A failed response can come
from a healthy engine. Error details beyond the 256 KiB inspection limit, an
unfinished event after a client disconnects, or a generic server message may
leave the cause unknown. A named `response.failed` event can still appear in
Traffic in those cases.

![The Video view with the 27B lane holding the box: the button that loads MiniMax-H3, then the mode, examples, prompt, length, size and speed of a call, beside where the video appears](img/cockpit-video.png)

*Video: MiniMax-H3 on this box. While another lane holds the box, the view says which one and loads the video lane with one button; what a call costs here shows before it is made.*

Deep indigo is the default: a violet night, two quiet halos of light drifting behind flat panels, and
colour kept for meaning: green is ready and serving, amber on its way, red broken, grey idle,
blue memory and information, the accent for the controls; a reading that is fine wears none. Each
lane carries its maker's mark on its bay and its card in Lanes, and its own hue on its share of the
pool, and a lane's versions are all in sight, one button each. The line of light at the foot of the
head is the lane that holds the box, from any view: its hue while it serves, filling as it loads,
amber as it stops, red when it is broken.

Nothing on the page moves because a value, a state or a duration changed (since v1.60.0): a value
has a place of its own, sized for the longest it takes, and a text too long for its place is cut and
says the whole of itself under the mouse. What the cockpit has to say is one line under the head,
always there: the gravest notice and how many there are, and a press (or Enter) opens the whole of
each over the page. An error said in a corner stays until it is closed.
`node dashboard/tests/stability-check.mjs` feeds the page the life of a box and measures its boxes in
a browser, at four widths and in the three themes: none may move by more than half a pixel. The
lightning button in the head is Tools: the actions on the text engine, and the diagnostics bundle for
a load that failed.

The backdrop is decoration
and behaves like it:
the browser draws it at a quarter of its width and height and 8 frames a second at most,
pauses it in a hidden tab and under the Agent's fullscreen frame, keeps it still for a system
that asks for reduced motion, leaves it out under forced colours, and shows the same light in
CSS where WebGL is missing. Every text measured on every view meets WCAG AA contrast (4.5:1,
3:1 for large text), on a desktop and a phone over the backdrop's whole drift (v1.27.0). Fonts,
marks and scripts are all served by the box: the page fetches nothing from elsewhere.

Settings, in the Cockpit panel, has a Theme choice with three themes: Deep indigo, the default;
Graphite, a near-black room with a cyan accent and flat surfaces; and Paper, the same room in
daylight. Graphite and Paper keep the indigo's two moving halos, in neutral greys (black into
dark grey, white into light grey). The choice is kept in this browser, like the rail, and
changes the tokens, the meta theme-color and the backdrop together. No theme comes from the
network and no server state follows it: two browsers on the same box may show different
themes.

## What it does that a terminal does not

- **Lane state that is not a lie.** A wedged SGLang still answers `/health`, so
  the cockpit runs a real generation canary and reports `ready`, `loading`,
  `wedged` or `stopped` from that, with the served checkpoint named from the
  unit rather than guessed. On a vLLM lane vLLM's own `/health` decides instead,
  and each step of its boot is read from its log under its
  own name (the Liquid AI LFM3 lane's: the checkpoint, the compile and the tuning of
  its NVFP4 kernels, the CUDA graphs, then its KV cache sized to its share).
- **A start that says where it is, and when it barely moves.** See
  [A start, watched](#a-start-watched): its usual time on this box and how many starts that is
  the median of, what it reads from the disk and takes in memory, the last line of its log, and
  a banner when nothing of it moves.
- **Where a client sends its requests.** The Now view's "Connect a client" panel gives
  the OpenAI address (`http://<the address you opened the cockpit by>:30001/v1`) and the
  Anthropic one, the model that serves and where the key is, never the key itself, each
  ready to copy. Opened on the box, it lists the addresses another machine reaches it
  by, the tailnet's first; on a proxy that listens on the box alone (`PROXY_BIND=127.0.0.1`)
  it says so and how to open it, with a certificate it says https, and with client keys
  on it asks for one, as the proxy then refuses any other (the cockpit's own calls, Smoke and
  Decide, go with the key labelled `cockpit`, [clients](clients.md#optional-per-client-identity-v616)).
  Its test request reads the key
  from its file through a descriptor, never from curl's arguments, and `claude-local`
  sets Claude Code up for the lane that serves ([clients](clients.md)).
- **Belts.** A host `MemAvailable` floor that aborts generations before the box
  reaches the memory edge, and a counter of the kernel's `NVRM` allocation
  refusals, which is how the memory-edge behaviour in the flash section was
  found in the first place. Under that floor, a service of its own stops the lane
  itself (the memory guard, [below](#the-box-itself)), and a banner says which lane, when,
  what was left and what held it.
- **A long prompt, said while it is computed.** A prompt the prefix cache
  cannot serve is computed whole before its first token, 19 min for 494,089
  tokens on the Ornith lane, and vLLM counts no prompt token until it is done.
  Since v1.40.7 a request in flight shows how long it has been so in the
  Traffic view, and on the vLLM lanes the Now and Traffic views say how much
  of its prompt is computed, from the KV cache it fills, with a floor of the
  time left ("at least", never a promise: docs/ornith-lane.md). It follows a
  prompt only from an admission vLLM's counters prove to be one request, says
  it only while it runs alone, and says no floor once another request has
  shared the engine with it. A banner
  says when a client sent a long prompt again after leaving it without an
  answer, with what widens that client's timeout (docs/clients.md).
- **Actions, one at a time.** Unit start/stop/restart, lane switch (the same
  `switch-model.sh` you would run), cache flush, abort-all, smoke probe. Every
  action is audited to `~/.config/qwen38/cockpit-audit.log` with its exact argv.
- **Recipes and drift.** Every target as data, derived from `install.sh` and the lane
  templates so a recipe cannot drift from what the installer renders, compared flag by
  flag against the invocation actually running on the box. Since v1.8.5 that comparison
  covers value-less flags too (`switch.--sleep-on-idle: recipe true, installed false` is
  what the panel said the morning the flash lane was caught spinning a core).
- **Zombie guard.** A client that gives up leaves the engine decoding unless something
  stops it, so the Traffic view reads both sides of the wire: the engine's own flood
  lines grouped by request, worst first, with the span between a request's first and
  last line, which is the dead decode; what the proxy did about it over the same window
  (aborted, drained, the longest drain, aborts the engine never answered); the version
  of the **running** proxy from its startup banner; and whether the engine accepts the
  proxy's request id at all, because without that an abandoned answer can only be
  drained. See the v1.8.4 and v1.8.5 changelog entries.
- **Requests the proxy never saw, said as such.** The Requests table is the proxy's
  journal alone, so a bench or a script on :30000 directly counted in Running/Waiting
  but appeared nowhere in the table. The badge now follows the engine's count, its
  tooltip names the source (engine on :30000, proxy on :30001, Transcribe lane on its
  own port), and the view says "N requests are running on the engine, sent to :30000
  directly" instead of claiming no traffic. An engine that has not answered counts
  nothing.
- **Jobs.** Every action above, the opencode fit and the diagnostics bundle run
  as supervised one-at-a-time jobs with live output, instead of commands you
  type blind into a terminal. Benchmarks are not among them: `./bench/bench.sh` and
  `./bench/bench-matrix.sh` run in a terminal (BENCHMARKS.md).
- **Housekeeping.** Inventory of everything the repo ever put on the box and
  what each item costs in bytes (read-only, every row of `./uninstall.sh --list`;
  what takes room is deleted one item at a time from Library, **Storage** below;
  `./uninstall.sh` removes the stack and prints the commands that reclaim the
  rest), the opencode integration state (limits per lane, default
  model, launcher) with the one action that writes there, fitting those limits
  to the pool the engine actually booted with, and the repo itself (version,
  branch, head, a dirty working tree, whether a newer release is out, by its title, and the links to its notes and to
  those of the release that runs). The API key is used for login and has no display panel. You can also use a sign-in code and choose
  **Sign out on every browser** in Settings.
- **Diagnostics.** Tools saves a local archive with logs, system details and cockpit state. Alzeo removes
  terminal colours before masking the current API key. If it cannot confirm the key, it cancels the export.
  The archive can still contain private data such as paths and prompts. Keep it local, review the relevant
  lines and share only a short excerpt with private values removed. After upgrading, generate a fresh
  archive if you need one. Older files are unchanged.
- **Checkpoints.** Library lists every lane's checkpoints, the text lanes', the image
  and video lanes', Kolibri's, the two Nemotron lanes' (their drafters too), Qwen3.8 Flash-Next FP4-Local's, Ornith's, the Qwen3.8 Flash-Next Unsloth GGUF lane's (its draft too), the NVIDIA Nemotron Transcribe lane's, the two Liquid AI lanes' (LFM2.5's draft too), the Inkling 2 Mini lane's, the Muse Glimmer 1.5 30B lane's (its assistant too), the Qwen4 35B-A3B lane's and Mistral 5 Nano's, in the caches the lanes read (each lane's unit says
  which), each revision pinned or stray, with what it holds on disk. A stray revision
  is one no pin, no installed unit and no ref names: the line says what deleting it
  frees, or why it stays (a ref names it, and a load by name reads it), and one button
  deletes the ones it offers, after a sheet that names each. Each goes with its
  snapshot and the blobs only it links to, never a blob another revision shares; the
  job scans again before it deletes, and the page sends no name and no path. Below, each target a
  Load can switch to says whether its checkpoint is on disk (whole for what its lane
  serves), begun or not downloaded, and Download fetches it where its lane is installed and built:
  `./switch-model.sh <target> --fetch`, the switch's own fetch (the cache first, resumable,
  its room checked), which changes nothing else, no unit, no boot, no engine. The Load of FP4-Local or of the Unsloth
  GGUF lane while it serves without being the boot lane sets the clients' limits for the window its unit starts with,
  `./switch-model.sh <target> --clients`, and nothing else: no unit, no boot, and opencode's default model stays.
- **Storage (v1.51.0).** Library opens on each disk the stack uses: what is free, and what the models, Docker's
  images (every project's, as `docker system df` counts them) and the lanes' runtimes, tables and caches hold there. The
  models are counted on the disk each file really is (a repository folder can be a link to another disk), a blob that two
  repositories share once. What takes room has a Delete, each after a sheet that shows the server's plan:
  - **A repository** of a cache the lanes read (a lane's checkpoint, a drafter, another model), in the last cell of its row
    ("Delete all" on the first row of a repository of several revisions), with
    every revision of it: what it frees on which
    disk, and, for each cached revision, whether the Hub still serves every file as it is here (the configs the
    installers rewrite, such as YaRN's `config.json`, read as rewritten here, the original kept beside them is what is
    compared). When it does not, the sheet names what would be lost and its button reads "Delete it anyway". A blob of
    the cache's shared store goes only when every repository its `.refs` names goes. The part a lane loads alone stays:
    MiniMax-H3's `text_encoder/`, while MiniMax-H3-Image's checkpoint is whole. The lanes whose next Load downloads it
    again are named.
  - **An engine image**, with every name it has here (FP4-Local and Ornith run one image), by `docker rmi`, never `-f`:
    it frees the layers no other image has (docker's own count), and the sheet says whether its registry still serves
    its digest, or its lane builds it here. One left by its lane's own tag alone (`qwen38-pinned:...`, what a `docker rmi`
    of its digest leaves) is listed too.
  - **A lane's runtime** (the image, MiniMax-H3-Image and video lanes' venvs: only what its installer put there, as
    `uninstall.sh` removes it, since the lane's folder can be shared with other work; what the lane made, its
    `outputs/`, stays)
    and **the diffusion runtime's caches** of its first start: the lane's next Load builds it again, the next start
    writes them again.
  - **A flash lane's table (v1.59.1)**: the flash lane's PLE table (47.7 GiB, in `PLE_DIR`, `~/flashnext-ple`), which its
    launcher removes and writes again at each start, and the FP4-Local lane's copies of its n-gram table (32 GB, in
    `~/flash-local-ple` or `FLASH_LOCAL_PLE_DIR`, when the cache is on another disk). Only the files that launcher removes
    (`ple_table_*.bin` and their `.complete`) and the copies the lane lists (`.qwen38-ple-copies`) go: the folder can be
    one of yours. The flash lane's next start writes its table again, and needs that room free then. FP4-Local's next
    Load copies its table again, each file checked by its sha256; until then that lane does not start, and an update
    leaves it so.

  Two kinds are listed with no Delete, and say why. A lane's **compile cache** (`~/.config/qwen38/<lane>-cache`, from
  100 MiB up) is written by its engine as root, in its container: its row has the command that deletes it in a terminal,
  with the lane stopped, to copy (`sudo find <the cache> -mindepth 1 ! -user <you> -delete`); the lane's next start builds
  it again. The **speech lane**'s models and runtime have no Load to bring them back: `./lanes/install-speech.sh` does, as an
  update does.

  A Delete is refused while anything uses what it would remove: a lane that serves or starts with it, a running
  container (another project's too), a process whose command line names it, or that holds or maps one of its files (a
  checkpoint loaded by mmap keeps only its mapping), and for an
  image any container that starts from it, a stopped one too; and while docker or systemd does not answer, as whether
  something uses it is then not known. The job plans again when it is confirmed, asks the Hub
  or the registry again, and says the disk's free space after. A lane whose checkpoint, image or runtime went shows
  "not downloaded" or "not prepared", and its Load gets it back.

  **An update that waits for a lane's Load (v1.52.0).** An update downloads nothing large: when a lane's new release
  reads an image, a checkpoint, a draft or a runtime the box lacks, its new unit waits in `~/.config/qwen38/pending/`
  and the lane serves the release it served, at its next boot too. Its card says "An update waits for its Load, which
  downloads ...", and the Lanes view's badge reads "update". Its Load downloads what it lacks, puts the new unit in place
  (the 27B's by the cockpit, from its fixed staging path; a lane beside it by its own switch) and restarts the lane.

  Let any Load finish before updating. A Load already running in a cockpit from v1.73.3 or earlier can still
  change files during installation because it does not take the installer's lock. If the installer stops while
  writing an update or the cockpit reports an incomplete update, run `./install.sh` again before loading the lane.
  When replacing a complete pending update requires changing its companion files, the installer saves the
  previous set in `pending/.stage.*/previous/` until the replacement is verified. After an interruption,
  leave that directory alone. The installer rebuilds the wait from the selected version on the next run.
  On 27B and Flash-Next, the command and chat template live in separate files. If the machine loses
  power or the process is killed while installing, switching or applying a waiting update, they may
  disagree. Run `./install.sh` again before the next Load or service restart and check the selected model.
  If a 27B or Flash-Next service is already starting, including while it waits for its disk, the cockpit
  keeps its waiting update and the installer refuses to replace its settings. Let the engine answer
  or stop the service before retrying the Load or installation.
  The installer and cockpit block a 27B or Flash-Next start while replacing the command and
  template. A separate marker in the lane's start directory survives removal of the pending
  files by an older cockpit. Complete the installation before using the updated cockpit, since
  the installed start script must also recognize that marker.
  If Load reports a failed reload or checkpoint patch and the update is still complete, retry
  Load. After an interrupted installation only the installer can finish the service and its
  context settings. If Load reports an incomplete update, rerun `./install.sh --with-27b` or
  `./install.sh --with-flash` for the affected lane with its intended checkpoint. Leave
  the marker in place and keep the `.prev` copy of the previous command in
  `~/.config/qwen38/` until you have checked the installation.
  For a custom 27B, back up your template before updating. If Flash uses a different cache,
  leave `HF_CACHE` unset so the repair uses the cache mounted by the 27B service.
  The marker stores a checksum, so it can detect a change but cannot restore the file.
  Keep the same model and the exact contents of
  `~/.config/qwen38/chat-template-sglang.jinja` while finishing the update. If you edited that
  file after an interruption, save your edit elsewhere and restore the previous contents before
  retrying. Fetch any missing image or model files the installer lists. To replace the custom setup,
  back it up first and choose an explicit target such as `MODEL_CHOICE=stock ./install.sh --with-27b`.

  **Legacy services.** Alzeo checks the service file and the start command systemd has loaded.
  If they differ, check any local overrides with `systemctl cat UNIT`, run `sudo systemctl daemon-reload`
  and retry the installation. For a service from before v1.21 or a hand-edited unit missing its
  preflight, back up the unit first. After the installer has put `engine-preflight.sh` in
  `~/.config/qwen38/`, use `sudo systemctl edit --full UNIT` to restore the following line in
  `[Service]` under the account that owns Alzeo. Use that account's absolute home path in place
  of `/home/USER` and replace `UNIT` with `qwen38-sglang.service` or `qwen38-flash.service`.

  ```ini
  ExecStartPre=/bin/bash /home/USER/.config/qwen38/engine-preflight.sh UNIT
  ```

  Check that systemd shows this command in `systemctl show -p ExecStartPre UNIT` before retrying
  the installer. Keep the existing launch command and chat template together during the repair.

  **What another project of the box keeps.** `~/.config/qwen38/library-keep` names, one per line, a repository
  (`owner/name`) or an image (one of its names, a digest reference by 12 characters of its digest or more, or its id),
  then `# who uses it`. Library shows each "kept for ..." with no Delete, and the server refuses its Delete. Any
  project that shares the box writes its own lines:

  ```
  RadixArk/Qwen3.8-27B-NVFP4  # my other project
  lmsysorg/sglang@sha256:02dea624d027bf1ecd8bbab4638b7c8481f8bb90a882c5b187e609c6b7110c97  # my other project
  ```

On a phone the rail is a drawer behind the menu button, controls are 44 px
targets, and the Agent view opens fullscreen (see "On a phone" below): the whole
box is operable from a hand.

**The privileged surface, stated plainly.** The unit actions need root, so the
installer writes `/etc/sudoers.d/qwen38-cockpit`: an exact argv allowlist,
no wildcard or regular expression (a CI step refuses `*`, `?`, `[` and `^` on its lines), validated with `visudo -c`
from a temp file before it lands so a bad render can never brick sudo. It covers
start/stop/restart and enable/disable of this repo's units, `daemon-reload`, the
writes `switch-model.sh` performs, one read-only forensics wrapper, kernel
journal reads, and the GPU clock cap (`nvidia-smi -lgc 0,<MHz>` at its three caps,
and `nvidia-smi -rgc`). `./uninstall.sh` removes it along with the unit and the wrapper.
If that surface is more than you want, do not install the cockpit: nothing else
in this repo depends on it.

**Self-restart is off by default** (`COCKPIT_AUTOHEAL=0` in the unit). This repo
spends a whole section on how a GB10 box freezes, so an engine that restarts
itself is not something an install should decide for you. Arm it once you know
what a wedge looks like on your box:

```bash
sudo systemctl edit qwen38-dashboard    # [Service] Environment=COCKPIT_AUTOHEAL=1
                                        # and Environment=COCKPIT_AUTOHEAL_GRACE=600
                                        # to keep a wedge up for forensics first
```

Remove it with `./uninstall.sh` (which takes the whole stack) or on its own:

```bash
sudo systemctl disable --now qwen38-dashboard
# lift a GPU clock cap saved in Machine, since the current driver session may still enforce it
[ -f ~/.config/qwen38/cockpit-gpu-clock.json ] && sudo /usr/bin/nvidia-smi -rgc
rm -f ~/.config/qwen38/cockpit-gpu-clock.json
# the box's own settings go back to the factory's (Machine view), and the memory guard goes with them
if [ -f /etc/qwen38-box.json ]; then
  sudo python3 -I /usr/local/lib/qwen38/box-setting.py cpu-max none
  sudo python3 -I /usr/local/lib/qwen38/box-setting.py anti-freeze off
fi
sudo systemctl disable --now qwen38-memory-guard qwen38-box-settings
sudo rm -rf /etc/systemd/system/qwen38-memory-guard.service /etc/systemd/system/qwen38-box-settings.service \
            /usr/local/lib/qwen38 /etc/qwen38-box.json
sudo rm -f /etc/systemd/system/qwen38-dashboard.service \
           /etc/sudoers.d/qwen38-cockpit /usr/local/bin/qwen38-pyspy-scheduler
sudo systemctl daemon-reload
```

## A start, watched

Since v1.59.1 a lane that starts says more than its stage, in the Lanes and Now views, the head
and the lane's own view. What it needs is read from files already there (the lane's cgroup,
`/proc/meminfo`) and from the GPU panel's one nvidia-smi query: no process more.

- **Its usual time.** The median of the starts this box recorded for that target, and how many
  they are ("about 1 min 20 left (median of 12 starts)"). Past it, "at its usual time". Past a
  quarter more than the median (30 s more on a short start), and more than every start recorded
  but the slowest by a tenth, **longer than usual**. With fewer than four starts, the
  comparison includes the slowest. The previous rule flagged 26 of 733 starts over three
  months on the reference box. With none recorded, the reference box's time stands in, and twice that
  (two minutes more at the least) is long. With one to three starts, the watch uses the
  reference if the local warning time would exceed it by more than half the reference time
  or two minutes, whichever is greater. A lane with an 11-minute reference gets 22 minutes
  on its first start and at most 16½ minutes on the next three. At four starts, the local
  timings take over. If a series begins with exceptionally slow starts, the watch sets those
  aside if the next two starts were each within the reference time and took at most half
  as long as any of those slow starts. It keeps every later start, slow or fast.
  When the two differ, the lane card labels its full estimate **Historical median**.
- **What it does.** The bytes its container read from the disk and its checkpoint's size, the
  memory taken since the start (and what the last start took once ready), both with their rate,
  the GPU's use and power, and the last line of its log with its age (keys and tokens masked).
- **Barely moving.** While weights load, the watch looks for a minute with no new log line,
  under 256 MiB per minute each on disk, in the lane’s memory and in GPU memory, less than
  1 GiB of change in available memory and the GPU at rest. It also requires a fault (the GPU’s
  clock held low or an Xid in the kernel log) or a start past the warning threshold. Once the
  warning appears, disk or memory activity clears it at 320 MiB per minute on any of the three
  counters. For the container the watch adds the increases between samples, which can
  reflect repeated buffer allocations. For GPU memory it uses the distance between the
  lowest and highest samples. Work between samples can go unseen. A gap or reset in either disk counter
  invalidates the window. A new log line, GPU work, missing readings or a change of stage
  still clear the warning immediately. With missing data the cockpit can report
  "longer than usual" at most. A
  compile, a graph capture, a warm-up and the start guard's wait for memory are never said to
  barely move. The red banner gives the facts unlike a start that served (the clock and what the
  driver says limits it, Xid errors and NV_ERR_NO_MEMORY messages since this start, a driver or kernel
  that is not the one this lane last started under, GPU memory another program holds, a slow
  disk), a pace when there is one, and what to do, with two buttons: its journal, its stop.
- **What a start leaves behind.** One that served is kept with its driver and kernel; one that
  was stopped or died before is on its lane's card ("Last start: stopped after 7 min 33 s while
  loading its weights, barely moving, NVIDIA driver 615.71.09") until one serves, and in the
  timeline. Both are in `~/.config/qwen38/cockpit-history.json` under keys of their own, which
  an older cockpit leaves as they are.

The case it comes from, 2026-11-29 on the reference box: under NVIDIA driver 615.71.09 the
Inkling 2 Mini lane sat in its weights for 7 min 33 s, then 6 min 41 s (232 s is usual), at
3 MiB/s where a start under 595.99.02 loads at 155, the GPU at 942 MHz and 5 W with the reason
bit 0x400 set, and the page said "about 0 s left". Under 595.99.02 the clock stayed at 942 MHz,
with no reason given, until the box's power was cut for a minute; the weights loaded at their
usual pace all the same. Replayed on what was recorded, the two starts are said within 40 s of
their weights for the clock and 72 s for not moving; the seven normal starts of the same lanes
under 595, and 306 weight loads and 16 days of serving of the month before, never.

**The GPU's clock.** The Machine view says what the driver says limits the GPU's clock, by NVML's
names (bit 0x400 is the reliability policy and 0x200 the board limit policy, named since NVML
13.5; a bit with no name known is given by its number), the driver's version and the kernel's. At
rest, idle and the software power cap, which a resting GB10 sets at 208 MHz, are not limits. A
lane that loads or answers while the clock stays under 40 % of its maximum for half a minute gets
an amber banner: a GB10 whose lane loads or serves reads 1,989 MHz at the least, capped at 2,000.

## The GPU clock cap

Since v1.47.0 the Machine view caps the GPU's clock: **None**, the factory setting and the
default, or 2,400, 2,200 or 2,000 MHz. A cap is a ceiling with no floor
(`nvidia-smi -lgc 0,<MHz>`), and None lifts it (`nvidia-smi -rgc`); each goes through its exact
line of the sudoers allowlist, after the sheet that shows the command. nvidia-smi applies it at
once, "regardless if an app is running" in its own words, so a generation in flight goes on at
the new clock. The view shows the clock nvidia-smi reads and, for each cap, what it cost and gave here:

| Cap | Clock read | tok/s, 4 streams | GPU watts | Hottest zone | tok/s, 1 stream | Prefill, tok/s |
|---|---|---|---|---|---|---|
| None | 2,502 MHz | 105.74 | 46.6 W | 92.6 °C | 56.20 | 2,078 |
| 2,400 MHz | 2,387 MHz | 105.87 | 35.9 W | 90.2 °C | 56.22 | 2,073 |
| 2,200 MHz | 2,190 MHz | 103.77 | 28.1 W | 86.6 °C | 55.50 | 2,027 |
| 2,000 MHz | 1,989 MHz | 103.15 | 22.8 W | 84.4 °C | 54.62 | 2,004 |
| None, again at the end | 2,494 MHz | 105.02 | 47.7 W | 93.2 °C | 56.38 | 2,080 |

*The reference box, 2026-11-11: the Qwen3.8 Flash-Next FP4-Local lane at 4 streams, the same
work at each cap, 48 answers of 1,200 tokens.* At 2,400 MHz the lane answered as fast as with no
cap (105.87 tok/s, against 105.74 and 105.02 for the two runs without one) for 10.7 W less on the
GPU and 2.4 °C less at the box's hottest zone; at 2,000 MHz it gave up 2.59 tok/s at 4 streams (2.4 %)
for less than half the GPU's watts and 8.2 °C less.

The clock nvidia-smi reads can lag behind a change of cap (still the old one 2 s after it on the reference box), up to
a minute. On the reference box an idle GPU still read 2,502 MHz two seconds after a cap of 2,000 MHz was set, and still
1,989 MHz just after that cap was lifted; after 51 to 111 s of rest, idle at 7 to 12 W, it read 2,392 MHz under a cap
of 2,400, 2,197 under 2,200, 1,989 under 2,000, and 2,411 MHz with no cap (51 s after the cap was lifted). Under driver
595.99.02 a GPU at rest reads its own idle clock instead, whatever the cap: 208 MHz at 3.8 W (2026-11-30). A single reading
just after a change cannot tell you whether the cap held. Machine warns when the clock exceeds the chosen cap by
more than 3 % and the driver query started more than two minutes after the cockpit successfully set that cap.
The cockpit measures this interval on the server with a monotonic clock. A slow connection or a late display
cannot extend it. Check again under load.
nvidia-smi can also refuse a cap and exit 0 ("Setting locked GPU clocks is not supported ...", "Treating
as warning and moving on."): that is said as the refusal it is, not as a cap that holds.

What this does not say yet: one lane was measured, a text one, with one run per cap (None twice,
first and last), and the image, video and 27B lanes are not measured. The watts are the GPU's
alone, as nvidia-smi reads them, not the whole box's.

On a headless GB10 the driver can lose the cap when the last GPU client exits.
With driver 580.196.07, a CUDA job capped at 2,200 MHz ran at 2,190 MHz.
With persistence off, two subsequent jobs reached 2,450 and 2,444 MHz.
With persistence on, all three read 2,190 MHz. This was a check of the
ceiling across separate GPU contexts. We sampled the SM clock twelve times
over about three seconds within each six-second job. The cockpit displays
the graphics clock and waits two minutes before warning about an excursion,
so those short runs did not exercise the warning.
It does not measure work per watt. If the clock is high under load after
switching lanes, reapply the cap and check the
[NVIDIA persistence daemon](https://docs.nvidia.com/deploy/driver-persistence/latest/persistence-daemon.html).
The cockpit does not change persistence settings.

The same GB10 also reported zero or implausibly high clocks while the GPU
was being initialized. Machine shows zero or a value above the reported
hardware maximum as invalid, for example `Invalid (53,917 MHz)`. A missing
sample appears as `No reading`. Now omits both kinds of frequency. The
raw number remains in `clock.rejected_mhz` for diagnosis. If the driver
provides no positive maximum, only zero is filtered. The filter never uses
the selected cap as a limit and does not change power or temperature readings.

The cap set again at the cockpit's start was run from a start of the
cockpit, not from a cold boot of the box: if nvidia-smi cannot answer yet when the cockpit starts,
that try fails, the view says the kept cap is not set, and a click sets it.

MiniMax-H3-Image, not a lane yet then, was measured the same day,
one image at a time (10 at 2048x2048 and 3 at 4736x3552 per cap, no cap again at the end): 2,400
MHz changed nothing, and 2,000 MHz cost 8 % more time per image (16.86 s against 15.58 s, and 89.15
s against 82.87 s) for 28 to 34 % fewer GPU watts and a box's hottest zone at 87.7 °C against 97.0
°C at 2048x2048. Diffusion pays the cap more than text does.

A cap does not survive a reboot of the machine. The cockpit keeps the one you chose in
`~/.config/qwen38/cockpit-gpu-clock.json` and sets it again at its start, which is at boot, as a
job like any other (the dock and the Jobs list say "again at the cockpit's start"). Until that
job has run, or when it fails, the view says the cap is kept and not set, never that it holds.
When nvidia-smi does not answer within 20 s, at the start or at a click, the view says the cap
in effect is not known: the cockpit stops waiting, but nvidia-smi runs as root, out of its
reach, and may still set or lift the cap. None removes the file. The cockpit knows only the caps
it set: nvidia-smi's clock query gives the clock and the GPU's maximum (3,003 MHz on the
reference box), not a cap, so a cap set by hand outside the cockpit is not read back, and with
none set from the cockpit the view says just that.

A machine without `/usr/bin/nvidia-smi` offers no cap, and says why; None stays on while the
cockpit keeps a cap there, and forgets it without running anything. On a box whose sudoers
allowlist predates the cap, sudo refuses the call: the view says so, and the cockpit's installer
(`./dashboard/install-dashboard.sh` in the checkout) writes the four lines. `./install.sh` runs
it too, unless it leaves the cockpit out (`--no-cockpit`, `--no-service`, `--no-start`).
`./uninstall.sh` lifts the cap the cockpit keeps and removes its file, once the cockpit is
stopped and before its sudoers lines go.

## The box itself

Since v1.73.0 the Machine view has four settings of the box itself. Each goes through its exact line of the sudoers allowlist,
after the sheet that shows the command, and is done by one small program that only root can write
(`/usr/local/lib/qwen38/box-setting.py`, `dashboard/box-setting.py` here).

- **Memory guard**, on by default. A DGX Spark can [stop responding under memory pressure](gb10-memory.md#what-keeps-the-box-from-freezing).
  The cockpit installs the `qwen38-memory-guard` service. When available memory is low, it samples ten times
  a second. With the default settings it can stop an Alzeo lane after two consecutive readings below 1.5 GiB
  or three successive drops of at least 100 MiB each below 3 GiB (2 GiB for DeepSeek V4.1).
  Requests can be interrupted. Restart depends on the lane settings and available memory. Two stops of the
  same lane within 30 minutes leave it down. Free some memory before using **Load** again.
- **Kernel anti-freeze**, off by default. This sets `min_ttl_ms` to 1,000 ms on systems with
  [multi-gen LRU](https://docs.kernel.org/admin-guide/mm/multigen_lru.html). Linux tries to keep recently
  used pages in memory. This can improve responsiveness under pressure, but Linux may terminate an application
  earlier if those pages no longer fit. This can include a browser or a build. Unsaved work may be lost.
- **Processor clock limit**, none by default, or 3,400, 3,000 or 2,600 MHz. No core goes over it, and none over what it can do
  (a GB10 has ten cores up to 3,900 MHz and ten up to 2,808). A box that builds, or prepares many requests, runs cooler and
  slower. The model runs on the GPU.
- **Mount the disk of your models by itself**, shown when they are on an external one. On gives its line of `/etc/fstab` `nofail`
  and `x-systemd.automount`, or adds the line: from the next restart, the system mounts the disk at boot and each time it is
  plugged in, and starts without it when it is not there. Off gives the line back as it was, but for `nofail`, which stays. The
  file as it was is kept beside it (`/etc/fstab.before-qwen38-<date>`).

What you choose is kept in `/etc/qwen38-box.json` and set again at each boot (`qwen38-box-settings`). An update does not turn
the guard on again if you turned it off.

A lane whose models are on a disk that is not mounted waits for it, says so, and stops after 10 minutes with what to do. Before,
it started again every 15 seconds, and the cockpit said that it kept crashing.

### Machine suggestions

A small card can appear in the cockpit when a setting is worth reviewing. Select **Review** to see
the setting in **Machine**. Reviewing a suggestion snoozes its category for an hour in this browser.
Changing a machine setting requires a separate confirmation. On the card, you can snooze a
category for an hour or dismiss it for 24 hours. Turn a category off under **Machine → Machine
suggestions**. To end a pause early, turn it off and on again. A checkmark allows suggestions
in this browser. It does not indicate the machine's current settings.

Only one card appears at a time. Memory warnings come first. If you mute that category, a separate
GPU or model cache suggestion can still appear when its own readings qualify. When two suggestions
coincide and you snooze or dismiss the first, the second waits at least a minute while both still apply.

- **GPU heat** suggests a 2,200 MHz cap after at least five fresh readings over 12 seconds or more.
  Alzeo checks for one busy lane, a consistent process list, a clock above 2,400 MHz, no existing cap
  and a reported margin of 5 °C or less to the operating limit. It ignores inconsistent readings.
  You may also see a separate 3,000 MHz CPU option if that would lower the current limit.
- **Memory guard off** looks for a recent drop in available RAM while a single lane runs. Three
  consecutive readings below 1.5 GiB qualify. So does a steady drop of at least 0.5 GiB over three
  readings below 3 GiB if the last is below 1.5 GiB or the last two show memory stalls. The card
  waits for two readings back at 8 GiB or more. Evidence expires after ten minutes. A large page
  cache alone does not trigger it. An enabled guard that stays in a failed state while a lane runs
  gets a separate suggestion to check the service.
- **Model file cache** can appear for up to ten minutes after the memory guard stopped a lane with
  less than 3 GiB available. Alzeo waits for RAM to recover, for GPU lanes and both CPU
  embedding lanes to stop, and for at least 8 GiB of clean cache on one eligible model.
  Reviewing the card does not free any pages.
- **Kernel anti-freeze** is a last resort. The memory guard must have stopped the same managed lane
  twice less than 30 minutes apart with less than 3 GiB available and held it after the latest stop.
  Alzeo checks for two consecutive [memory stall](https://docs.kernel.org/accounting/psi.html)
  readings (`full avg10` of at least 1%) within 12 seconds of that stop. It waits for RAM to recover
  and only suggests the setting within ten minutes of the stop. This option needs multi-gen LRU.
  Linux can terminate other applications and unsaved work can be lost. Reduce the workload first.

Suggestions use recent local measurements. They can disappear when conditions change or telemetry goes
stale. They do not restart services, modify clocks or send telemetry elsewhere.

### Check model cache

Linux normally reuses cached RAM as applications need it. A low **Free now** reading on its own
is usually fine. After a tight load you can check what an idle model still holds in file cache.

1. Wait until GPU work has stopped and no action is running. GPU lanes (including OvisOCR3)
   and both CPU embedding lanes (pplx-embed v1 0.6B and Mistral Multimodal Embed 1B) must be
   stopped. Speech runs on the CPU and can stay on. Nemotron Transcribe uses the GPU and
   must stop. Choose **Machine → Check model cache**.
2. Review the model, number of files and measured cache size. You can cancel here.
3. Choose **Release pages** to ask Linux to reclaim clean cached pages for that model. A fresh
   check is required if the review expires or the files change. Compare the readings before
   and after. Linux decides how much to reclaim and can cache the files again later.

This leaves the model on disk. Reloading it can take longer. The job does not empty the whole
system cache, clear an engine's conversation cache or stop a service.

The check uses [Linux file cache counters](https://man7.org/linux/man-pages/man2/cachestat.2.html)
on supported local filesystems. It considers complete, pinned Hugging Face snapshots with
top-level safetensors weights. It skips protected models and revisions whose state it cannot verify.
A weight file with multiple hard links rules out the entire snapshot. Files owned by another user
or an unfamiliar layout can also prevent verification. A process using the files or a running
container with the model folder or an ancestor mounted can keep a model out of the preview.
The check also needs current readings and an idle GPU. Alzeo offers at most one model
with at least 256 MiB cached, even if several qualify. The optional card has a higher threshold than
this manual check.

## The Decide view: the typed-decisions endpoint, from a browser

`POST /v1/systemone` answers probabilities instead of text, and until this view the only way
to see one was curl. The view is the console for it, and it exercises the whole contract:

- **five prefilled examples**, one per shape the endpoint is actually used for: routing a
  support ticket, choosing an agent's next tool, moderating a comment, extracting a field,
  and an eight-option choice, the likely cause of an engine crash (labelled A to H: the
  labels only turn to two letters past 26 options)
- **an editor for all three question types**, with options and levels you can add and remove,
  so a question you are about to put in production can be tried before it is
- **the answer drawn as the distribution it is**: a bar per option, the pick and its
  confidence, and for a score the level the number lands on
- **the headers the contract has no room for**: how many branches the call fanned out to, how
  much of the model's first-token probability landed on a label, and how many tokens the
  radix cache served
- **the same call as a curl** that updates as you type and copies in one click, because the
  point of the view is the request, not the view

The measured comparison against the hosted Jev, task by task, is in BENCHMARKS.md.

The serving key never reaches the page. The browser sends the state and the questions to the
cockpit, and the cockpit calls the proxy with the key it already holds; a test asserts that a
body naming its own path or upstream changes neither. Availability is probed rather than
assumed, so a box whose proxy predates v6.19 is told why instead of looking broken.

**Image** is next to it: since v1.18.0 it drives Qwen-Image 2.1, the third lane, when that lane
serves (generation, editing with up to ten references, native RGBA; see
[docs/image-lane.md](image-lane.md)). **Video** drives MiniMax-H3, the fourth lane, when that lane
serves (text to video with joint video-and-audio, first/last-frame conditioning; see
[docs/video-lane.md](video-lane.md)).

## The Transcription view: speech to text, from a browser

**Transcription** drives the NVIDIA Nemotron Transcribe lane when it serves (see
[docs/transcribe-lane.md](transcribe-lane.md)). The lane answers on its own port (30036) with the
box's key, so the view never talks to it directly: the browser sends the audio file to the
cockpit's `POST /api/transcribe`, and the cockpit relays it to `/v1/audio/transcriptions` with the
key it reads from `~/.config/qwen38/api-key`, the way the image and video routes relay to their
lanes. The key is in neither the page nor any answer; a test asserts it.

- **an audio file, dropped or picked**, or **recorded from the microphone** in the browser. The
  lane reads wav, mp3 and flac (what its server sniffs at its pinned llama.cpp revision), so a
  file in anything else is refused in the page with the ffmpeg line that converts it; nothing is
  converted server-side. The microphone needs a secure context (HTTPS or localhost), so on the
  plain HTTP the cockpit is often served on, the button is disabled and says why, with no error,
  and with the SSH tunnel that brings the page to localhost.
  A recording is encoded as WAV (16 kHz mono PCM16) in the browser, because MediaRecorder gives
  webm or ogg, which the lane refuses.
- **the language**: detected by default, or chosen in a short list (French, English, and the
  other languages NVIDIA's card puts at its "Leading" level), sent as the two or three letter
  code the lane's server puts in its prompt.
- **the transcript**, with the same Copy button as the other fields, a `.txt` download, and the
  same call as a curl (the key read on the box, never printed). There is no `.srt`: the lane's
  answer at its pinned revision is `{"text": ...}` only, with no segments or timestamps, and any
  `response_format` but `json` is refused by its server.
- **the lane on demand**, like the other lanes: the card in the view says whether it serves, and
  offers the same Load journey as the Lanes view when it does not.
- **a bounded file**: 64 MiB of decoded audio (about 33 minutes at the 16 kHz mono the page
  records), refused before it is read, because the cockpit process shares the box's unified memory
  with the lane; one transcription at a time, as the lane serves one request at a time.

## The OCR view: documents read, from a browser

**OCR** drives the OvisOCR3 lane, which reads documents on the GPU beside the lane that serves when the box
holds both, in its turn otherwise (see [docs/ocr-lane.md](ocr-lane.md)). The browser sends each document to the cockpit's `POST /api/ocr`, and the
cockpit relays it to the lane's `/v1/ocr` on loopback, streaming its pages back as they are read; the lane
needs no key there, so none is sent, and the page holds none.

- **documents, dropped, picked, pasted or photographed**: PDFs and pictures (PNG, JPEG, WebP, TIFF), several
  at once, read one after the other as soon as they come. A HEIC photo or an Office file is refused in the
  page with what to do (save it as JPEG, as PDF).
- **what to read**: the modes the lane serves (text, tables and formulas placed on the page; Markdown; the
  text alone; the formulas; fields by name), and which pages, counted from 1.
- **each page beside what was read on it**, its blocks outlined on the page and lit together when the pointer
  is on one of them; the text as headings, lists, tables and formulas, or as its Markdown or JSON. A model's
  answer is never HTML of the page's: it is built node by node, its tables from their cells' text alone.
- **what leaves**: Copy (a page, or every page), `.md` and `.json` downloads, a `.csv` for each table (a cell a
  spreadsheet would run as a formula gets a quote first), Save for the agent (the Markdown in
  `~/ocr/<name>.md`, read and write for you alone, never replacing a file), and the same call as a command to
  run on the box (the key read there, never printed).
- **bounded**: 64 MiB a document, two documents relayed at once from every browser together (the next one
  waits its turn), because the cockpit holds a body while its pages are read.
- **the text lane back**: when no text lane serves (the OCR lane's Load stopped it, the box holding not both),
  the view says so and offers to load that lane again, or the boot lane; that Load stops the OCR lane first
  when the two do not fit. Nothing restarts by itself.

## The Speech card: the speech lane, started and stopped from the Lanes view

Under the lanes of the rack, the **Lanes** view has a card for the [speech lane](speech-lane.md)
since v1.58.0. That lane runs on the CPU beside whichever lane serves but the DeepSeek V4.1 Flash
1214 lane, which takes the box alone, so it is no lane of the rack: it takes no turn on the GPU,
has no Load and no boot to follow. The card says its unit's state (running, stopped, failed, not
installed), where its routes listen (`127.0.0.1:30024` unless its installer was told otherwise,
without a key), its recognizer and its default voice, and whether it starts with the box. Its
buttons are a unit's: **Start Speech** and **Stop Speech** (`systemctl start` and `stop` of
`qwen38-speech.service`, never blocked by the lane that serves but that one: beside it, or while it
is the boot lane, its launcher refuses to start, and the card keeps Start disabled and says why in
its description's place), the **Start with the box** switch (`systemctl
enable` and `disable`: it holds 2.5 to 4.2 GB of host memory once running, by its recognizer, so
that stays your choice; it cannot be turned on while that lane is the boot lane, which its launcher
would refuse at every boot, and says so), and **Journal**, which opens its journal in the Logs view. Each asks
first, with the command in sight, like every action of the cockpit. The cockpit relays none of its
audio routes: programs on the box reach them, another machine through an SSH tunnel
([speech-lane.md](speech-lane.md)).

## Being told there is a newer version

A box that runs an old release does not know it. The answer existed from v1.6 in the
Library view, printed after a button press, which means it reached whoever already
suspected there was news. Since v1.15.2 the cockpit volunteers it: every six hours it
asks GitHub whether a newer release is published
(`https://api.github.com/repos/hasso5703/alzeo/releases/latest`), and if there is one the banner strip
says so with the command that installs it, and a button that copies it. The Settings view
carries the same line permanently, next to the repo's own version, and the command with its
button: the one command of the README in its long form, get.sh from GitHub itself (get.alzeo.ai
redirects to that file, and a box already installed trusts no new party for its updates), run
from the checkout so that it updates that clone
(`./install.sh` alone fetches nothing: it installs the release already there again).

What the release changes is said in the same places, before the update: the banner, the
Updates view and Settings' "What's new" line name it by its title and link its notes on
GitHub, and the banner's **What the update changes** opens the Updates view on **What's
new**. That panel lists each published release newer than the one the box runs, up to the
latest, the newest first: its title, its date, a link to its notes, and the notes
themselves, the first lines shown and the rest behind a button that says whose notes it
opens. The title and the latest release's notes come in the answer the check already
reads. The others are read from GitHub's list of releases
(`https://api.github.com/repos/hasso5703/alzeo/releases?per_page=100`) when the view opens on a box that
is behind, at most once in six hours whatever the page does, a hundred releases at most:
a box further behind is told older ones exist. When GitHub does not answer, or refuses for
its limit of 60 anonymous requests an hour for one address, the panel shows the latest
release's notes, says the list could not be read, and the cockpit asks again later: on the
check's own schedule, and after a refusal for the limit not before the time GitHub names.

Those notes are text written elsewhere, shown on a page that can start and stop the box's
engines, so they are treated as such. The cockpit keeps a release only when its tag is a
version number, drops drafts and prereleases, bounds the title and the notes, removes
Unicode's control and format characters (those that turn a line's direction, those of no
width, the tags), and builds the link to the notes itself from the tag: no address of
GitHub's answer is used. The page draws the notes as text: of Markdown it reads
paragraphs, lists, headings, code, bold and links, a link only for an `https` address
written whole (its host is said when it is not GitHub), and anything else, an HTML tag
included, stays the characters it is.

Two details decide whether this is useful or irritating. It compares version **numbers**,
not strings, so `v1.15.0` is correctly newer than `v1.9.0`, and it only speaks when the
published version is **strictly newer** than the installed one, because a box that
develops this repo is regularly ahead of the newest tag and would otherwise be nagged
forever. The installed release is the one the last `./install.sh` that ended well wrote
down in `~/.config/qwen38/installed.json` (since v1.36.0), not what the git tags or the
checkout's CHANGELOG.md say: the one-liner fetched main and no tag until v1.20.2, so a box it
updated described itself as the release it was first cloned at, and a `git pull` with no
install moved the CHANGELOG while the services ran the release before. A box no run of
v1.36.0 or later recorded says so ("before v1.36.0"), and a clone that moved on since the
last run is said to be ahead of what its services run. A box with no network says "latest
release unknown" rather than raising an alarm, and stops asking for a while instead of
spending a request every collection.

An install that runs is said as one (since v1.37.5). `./install.sh` keeps a file in
`~/.config/qwen38` while it lasts (`install-running.<pid>.json`: its process, the time that
process started, and the release it installs), and the cockpit believes it while that very
process lives, so a pid the system gives again later is not taken for it. The strip then says
"Installing v1.37.5." and since when, and holds back, while the run lasts, the banners that ask
for an update, for a run of the installer or for a restart of the cockpit; once it ends, the page
says what is left. An update of 1 h 45 on a new box, 144 GB of video to fetch, had run under the
orange banner that asked to run the installer. The next run removes the file of a run killed
outright.

Every command a banner asks to run sits apart from its sentence, with a button that copies it
(since v1.37.5). The Copy buttons work over plain HTTP too: a box opened by its LAN or Tailscale
address is no secure context for the browser, which gives such a page no clipboard API, and
every Copy button there said the browser refused. They copy through a selected text field there.

The same strip carries the other staleness a running cockpit can have: a `git pull`
under a live process leaves it serving new HTML against the Python it imported at start,
so its controls and its checks disagree. The banner names the files that changed and the
one command that fixes it.

And the staleness of the engine that serves. An update rewrites a lane's unit (what it runs
and how), a script the unit runs or the image it names, and leaves that engine serving, so a
box keeps answering through an update: what the update brought applies at the lane's next
start. The cockpit asks `engine-inputs.py`, the rule the installers go by, whether the engine
started after every input it reads was written (every 30 seconds, each `systemctl` or `docker`
call bounded at 5 s; for the vLLM lanes, also the auth middleware their installer counts too),
and when it did not, the strip says so and what changed, and the lane's card offers "Restart
<lane> to apply the update", a Load of one step: the restart alone, which leaves the lane enabled
at boot as it is. Nothing is said while a switch waits for its restart (the strip says what the
next start loads, and that Load applies both) or while the engine boots. The image and video
lanes' runtime, which their installer rebuilds, is not in this check yet: their installer says
when its restart is owed. The `[Unit]` lines that name the other lanes, which an added lane
rewrites in every unit, are not an input: the installers keep the unit's date when only they
change, and no restart is asked for them.

And the settings a box runs behind on (since v1.36.0). A value that only an older release's
default put on the box (the engine on every interface before v1.17.0, the native window before
v1.12.1, the flash lane's context tier before v1.19.0, the BF16 drafter before v1.9.0) stayed
there for good, said once in an update's output; the next update moves it to today's default,
unless the operator chose it. The cockpit reads the box against what its clone recommends, the
list every run prints before its first step (`./install.sh --plan` prints it alone and changes
nothing), and when the next update moves something the strip says so in orange, with what it
moves. Settings lists each difference, why it stays (recorded as a choice, never a default, a
setting of the site) or the variable that keeps it. Neither a box as recommended nor one that
differs by its operator's choices alone gets a banner: a choice is not a delay, and Settings caps
it in plain. While a setting differs that is not the site's, Settings also gives the command that
brings the box to the recommended state, choices included: the update's one command with
`-s -- --recommended`.

`COCKPIT_UPDATE_CHECK=0` turns the outbound check off. SECURITY.md names it as the one
request this stack makes that the operator did not type.

## On a phone

The cockpit is built for a hand as well as for a desk, and that is checked with a finger
rather than assumed. Below 980 px the rail is a drawer behind the menu button at the top
left: a tap opens it, a tap on a view shows that view and closes it, and a tap beside it or
Escape closes it. The head keeps what is serving and the engine actions, and the cards
stack. On a phone the request log shows one card per request, outcome beside time, and the
Library's wide tables stack into cards whose lines carry their column's name. Controls are
at least 44x44 CSS px, every form control is 16 px or larger (iOS Safari zooms the whole
page when a smaller one takes focus and never zooms back), heights use `dvh`, and the page
keeps clear of what an iPhone reserves: the notch or island in landscape, the home
indicator at the foot.

![The cockpit on a phone, with the drawer open over the Now view: the rail's eleven views in three groups, Operate, Create and Maintain](img/cockpit-phone.png)

The Agent view opens **fullscreen on a phone**, because there the view is the frame:
opencode gets the whole screen, held to the safe area, and **Back to the cockpit** brings
the rest back. That choice is remembered per device, so leaving fullscreen once makes the
embedded frame the default from then on; embedded, the frame fills what is left under the
view's buttons, or takes a screen and scrolls under the head when too little is. It never
opens fullscreen when the panel cannot load (a relay bound to another address, a stopped
server): covering the explanation with a blank frame would leave nothing to act on.

Two browser checks hold this. `dashboard/tests/touch-check.mjs` runs in CI against a
cockpit of its own: real touch events on five touch screens (four iPhone sizes and an iPad)
and a laptop, every rail item tapped where a finger lands, every control of every view
audited for anything covering it, and the safe areas emulated. It exists because every
earlier check switched views with `click()` from script, which ignores what covers an
element: on a phone the drawer's veil covered every rail item while every check stayed
green (found on the reference box's phone, 2026-09-30). `dashboard/tests/mobile-check.mjs`
runs against a live box, taps the same way, and measures the layout on four iPhone
geometries, the Agent view in both of its modes included. Run it against the address the
phone uses, so the Agent view behaves the way it does in a hand:

```bash
node dashboard/tests/touch-check.mjs                                          # a cockpit of its own
node dashboard/tests/mobile-check.mjs http://<the box's tailnet address>:30090
```

## The Agent view: opencode in the browser, behind the cockpit login

Since v1.7.0 the cockpit can hold opencode's own web interface, so a session on the
box runs from the laptop without a terminal: sessions, the project picker, file
diffs, the terminal panel, the same config, plugins, skills and MCP servers as the
`oc` command. Since v1.12 `install.sh` installs it with the cockpit whenever
opencode is on your PATH, and since v1.18.3 the installer puts the pinned opencode there
when there is none (docs/opencode.md); when it still is not, the installer says so
and skips that one view rather than failing an install that is otherwise up. Run
it by hand after installing opencode, or to retune it:

```bash
dashboard/install-agent.sh
```

Two pieces land, and the shape is the security model:

- **`opencode-web.service`** runs `opencode serve` as you on `127.0.0.1:4096`
  (`OPENCODE_PORT=`), with Basic credentials generated once into
  `~/.config/qwen38/opencode-web.env` (mode 0600). Nothing else ever reaches it,
  and the password never leaves the box. The unit carries your PATH and the same
  output-token cap as the `oc` launcher, so long thinking is not cut at 32,000.
- **The relay** inside the cockpit process listens on the box's own `127.0.0.1` (and `::1`) and on the
  address it is given, or on several, a comma between them (port `AGENT_PORT=30091`). Installed without `AGENT_BIND=`, that address is the tailnet's
  when the cockpit binds every interface or the tailnet, none beside the loopback when the cockpit
  is on loopback, and the cockpit's own address otherwise, so a cockpit bound to a
  LAN address puts the relay on the LAN too; `AGENT_BIND=` sets any other. Each address has a
  state of its own: the loopback answers while Tailscale is down, and a tailnet address that
  comes, goes or changes is followed.
  The relay answers a request only with a valid cockpit session cookie, refuses any
  foreign `Origin` and shows opencode its own in place of the browser's (opencode
  gives its terminal only to a page of its own host or of loopback), strips the
  cookie before forwarding, adds the credentials, and streams everything back:
  plain answers, the event stream, the WebSocket of the terminal panel. Its
  responses carry `frame-ancestors` naming the cockpit, so no other page can frame
  the interface.

The browser therefore sees one host for the cockpit and the relay (cookies ignore
ports): the Agent view frames the interface with no second login and no Basic-auth
prompt, which Chrome would block inside a cross-origin frame anyway. The one rule is that the
host the cockpit was opened by leads to the relay too:

| You open the cockpit by | The Agent view |
|---|---|
| `localhost` or `127.0.0.1` on the box's own screen | opens |
| the tailnet address, or the box's MagicDNS name | opens |
| an SSH tunnel or NVIDIA Sync | opens when the tunnel carries port 30091 too, on 30091 or on the port after the cockpit's |
| a proxy that speaks TLS (`tailscale serve`, Caddy, nginx) | opens when it carries the relay too, over https, on port 30091 or on the port after the page's (444 after 443) |
| the LAN address or the `.local` name, with the relay on the tailnet | says so, with what opens it: the tailnet address, the SSH command, the box's own screen |
| `[::1]` on the box's own screen | opens as `localhost`, where the cockpit sends on: a page's content policy has no name for an IPv6 address |
| another IPv6 literal | nothing: but for `::1`, the cockpit and the relay serve IPv4 only |

Since v1.59.1 the view frames nothing it has not reached: it asks the relay who it is
(`GET /__cockpit/relay`, an answer the cockpit's own pages alone can read), first without the session, and
frames it when it is this cockpit's. Before, it framed a grey screen by `localhost` on the box's own display, and
through a tunnel whatever program held that port on the computer, with the session. Out of reach, it says why and
what opens it, and opens by itself within 5 s once that is done.

The relay is not opened on a LAN by default, the agent behind it running commands as you over plain HTTP:
`AGENT_BIND=tailscale,<the box's LAN address> dashboard/install-agent.sh` puts it there beside the tailnet, and
`AGENT_BIND=<the box's LAN address>` in place of it, on a LAN you trust. A release before v1.60.0 reads one
address there and opens nothing on two: give it back one before going back to such a release.

A proxy in front has to pass WebSocket and the `Host` header as it came (nginx: `proxy_set_header Host $http_host;`):
the relay refuses an `Origin` that is not its own host, and lets a page frame it on the host the cockpit was opened by.

What the view shows: the state of the server and the relay, the served opencode
version and, after `opencode upgrade`, that a newer binary is installed with a
**Restart server** button (systemd restart, through the same exact-argv sudoers
allowlist as the other units, three more lines). **Fullscreen** makes the
interface cover the whole browser window; **Back to the cockpit** (drag it wherever
it is least in the way) or Escape brings the cockpit back, and a reload comes back the
way it was left. Prefer it to opening more browser tabs: every browser tab of the interface holds one permanent
event stream, browsers allow six connections per origin, and a sixth tab freezes
them all (the interface handles any number of sessions in one tab). **Open in a
new tab** still exists for a second screen. The Logs view reads the server's journal.

Permissions are opencode's own. Its defaults (opencode 1.18, 1.19) allow most tool
calls and ask before a tool touches a path outside the session's project and
when the same call repeats three times; the interface shows those prompts. For
the autonomy of the `oc` launcher's `--yolo` (a flag `opencode serve` rejects),
install with `AGENT_AUTO=1`: the unit then carries `OPENCODE_PERMISSION` set to
allow everything, which opencode honours, followed by this repo's shell and webfetch rules for
Alibaba Cloud's hosts and the cloud metadata addresses (v1.40.4, webfetch since v1.57.0). opencode merges it after the rules of your
config, `deny` included, so its `"*"` overrides them, unless your config has a
`"*"` of its own (that exception is 1.x's: on OpenCode 2 it overrides every deny of your
configs, SECURITY.md). On OpenCode 2 the web app's own **Auto-accept permissions** (its Settings,
General) approves what would be asked and keeps your deny rules: prefer it to `AGENT_AUTO=1`
when your configs deny anything ([agents-and-network.md](agents-and-network.md)). Your `opencode.json` gets those rules when it
is this repo's copy or lists its providers ([agents-and-network.md](agents-and-network.md)).
The view says which mode the running server applies. Re-runs remember the choice;
`AGENT_AUTO=0` turns it back off.

```bash
AGENT_AUTO=1 dashboard/install-agent.sh
```

Variables: `OPENCODE_PORT` (4096), `AGENT_PORT` (30091), `AGENT_BIND` (an address,
or `tailscale`, or several with a comma between), `AGENT_AUTO` (0 or 1), `AGENT_OUTPUT_TOKEN_MAX` (the output
ceiling; by default `./clients/oc-limits.sh --max-out`, the largest limit any target asks for), `AGENT_PATH` (the PATH the service gets; yours by
default, plus the directories of the installed one, less what an editor's session puts on
its terminal's PATH, such as VS Code's remote CLI, since v1.22.7; an `AGENT_PATH` you set
is taken as given on that run). A re-run of either script keeps
what it finds installed unless a variable says otherwise: `install-agent.sh` both
ports, the relay's address, `AGENT_AUTO` and the service's PATH (since v1.18.7;
before, every `./install.sh` put them back on the defaults), and
`dashboard/install-dashboard.sh` the relay settings, the bind and the port. Remove
with:

```bash
sudo systemctl disable --now opencode-web.service
sudo rm -f /etc/systemd/system/opencode-web.service
DASH_AGENT_PORT=0 dashboard/install-dashboard.sh       # the cockpit without the relay
```

A browser check holds the view against a real opencode, in CI: `dashboard/tests/agent-bench.mjs`
fetches the opencode release `install.sh` pins (checked against its sha256), runs it on loopback with
a HOME, a config and a password of its own, and drives it through a dry-run cockpit whose relay answers
on 127.0.0.2, as a box's relay answers on its tailnet address: the relay's gate, the Agent tab, the
phone layer in the page opencode sends, and a terminal with a command run in it. A browser counts
127.0.0.2 as a secure context and an http:// tailnet address not: the page asked as from the tailnet
(no Sec-Fetch headers) is checked from node, but an API a browser keeps to secure contexts is not. opencode starts with
the command line of the unit `install-agent.sh` writes, so a flag a release refuses fails there first. It
needs Chrome; `AGENT_BENCH_TARBALL` lets it use a release already downloaded, and
`AGENT_BENCH_OPENCODE=<binary>` tries another release before it is pinned (OpenCode 2.1.3 does not start
with the unit's `--log-level INFO`, found that way on 2026-10-23). `dashboard/tests/agent-check.mjs` runs the same kind of checks against a live box:

```bash
node dashboard/tests/agent-bench.mjs                                          # its own opencode and cockpit
AGENT_BENCH_PIN=2 node dashboard/tests/agent-bench.mjs                        # the same, on the 2.x pin (the default)
node dashboard/tests/agent-check.mjs http://<the box's tailnet address>:30090
```

[Back to the README](../README.md)
