# Alzeo Live (beta)

Open **Alzeo Live** just below **Agent** to talk to OpenCode on your Spark. Ask
a question, have it work on files, or ask how a task is going while it runs.
The computer or phone with your browser provides the microphone and speakers.

Live is optional. Opening the tab does not install a model or start a conversation.
The beta uses [Mistral 5 Nano](mistral-5-nano-lane.md) on Alzeo's GB10 Engine
with MTP3 and the **256K Compact** profile (262,144 tokens).

## First conversation

1. **Check the microphone.** On HTTPS or localhost, open **Audio settings**,
   choose a microphone and try **Test microphone**. The meter test stays in
   your browser. If you see a connection guide, follow its first way, or see
   [below](#connecting-from-another-device).
2. **Choose a language and voice.** Try **Preview this voice**. Leave
   **Project on this Spark** blank to work in `~/Alzeo Live`. For an existing
   project, enter a directory you own under your home folder on the Spark.
   OpenCode can use tools there, including a terminal. Choose a project you trust.
3. **Press Start.** If setup is needed, review the changes and select
   **Install and start**. After a long startup, press **Resume** when
   prompted to enable the microphone. Allow access when the browser asks.
   Wait for **Mic on**, then speak normally.

For a first test, ask “Write the word violet in a new file called colour.txt.”
Then ask “What word did I ask for?” Check the transcript, the tool status and
the file. Speech recognition can make mistakes, especially with names, numbers
and file paths.

## Connecting from another device

The [browser microphone API](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia)
requires a secure context: HTTPS, or `http://localhost`. On the Spark's plain
HTTP address, Live shows a guide instead of its controls. The guide reads what
your Spark offers (Tailscale and its Serve rules, NVIDIA Sync, a microphone)
and puts the simplest way for your device first, with its command or link ready.
A phone only sees what a phone can do.

### Tailscale: a private HTTPS address

With [Tailscale](https://tailscale.com/download) on the Spark and on your phone
or computer, one command on the Spark gives the cockpit an HTTPS address on your
tailnet. For a cockpit on port 30090 and its agent relay on 30091:

```sh
sudo tailscale serve --bg \
  --https=8443 \
  http://127.0.0.1:30090 &&
sudo tailscale serve --bg \
  --https=8444 \
  http://127.0.0.1:30091
```

Live shows the command for your Spark, on free ports, one option per line, then
a button to the address, for example `https://spark-1a2b.tail1234.ts.net:8443/#live`.
The page updates by itself once the rule is in place. The second rule serves the
**Agent** tab, which looks for its relay on the next port. The rules answer only
on your tailnet, not on the internet ([Tailscale Serve](https://tailscale.com/kb/1312/serve)),
and stay after a restart ([`tailscale serve --bg`](https://tailscale.com/kb/1242/tailscale-serve)).
The button opens the new address with a one-time sign-in code, valid for
10 minutes, which the page removes from the address and fills in: press
**Enter the cockpit** once. That session lasts no longer than the one you started from.

- HTTPS certificates must be enabled on your tailnet. If they are not, the
  command prints a link to enable them, for a tailnet Owner, Admin or Network
  admin; once they are on, run the command again. Enabling HTTPS publishes your
  machine and tailnet names in the public Certificate Transparency logs
  ([Enabling HTTPS](https://tailscale.com/kb/1153/enabling-https)).
- The phone or computer needs the Tailscale app on the same tailnet, with its
  DNS option (**Use Tailscale DNS**) on.
- NVIDIA Sync does not need the Tailscale app on the laptop, and its browser
  then has no way into the tailnet: with Sync alone, use NVIDIA Sync below.
- Live warns you when the address is public through Tailscale Funnel.

### NVIDIA Sync

In [NVIDIA Sync](https://docs.nvidia.com/sync/latest/applications.html) on
Windows, macOS or Ubuntu, open **Settings**, then **Custom**, then **Add New**:

1. **Name**: Alzeo. **Port**: 30090.
2. Tick **Auto open in browser at the following path** and type `live`.
3. Leave **Launch Script** empty and select **Add**.

Select **Alzeo** in Sync's menu. Sync opens `http://localhost:30090/live`,
where the microphone works, and `/live` opens Live. Add the Spark to Sync first
if it is not there yet. When your Spark already has a Sync app on the cockpit's
port, Live names it, and says when that app does not open a browser (its
**Auto open in browser** option off). Sync's page asks you to sign in:
**Show a sign-in code** in Live gives a one-time code to type there.

### SSH tunnel

1. In Live, open **With an SSH tunnel** and check the Spark's SSH account,
   address, cockpit port and the local port on your computer. The account that
   installed Alzeo is a suggestion.
2. Copy the command into a terminal **on the computer with the microphone**.
   For example, with the cockpit on port 30090 and a local port of 32142,
   a user named `alex` on a machine called `spark` would run

   ```sh
   ssh -N -T -a -x -o ExitOnForwardFailure=yes -L 127.0.0.1:32142:127.0.0.1:30090 -- alex@spark
   ```

3. Leave the terminal open. It usually stays blank after login. Open the link
   shown by Live, in this example `http://127.0.0.1:32142/#live`, and sign
   in again with a code from **Show a sign-in code**. Use **Ctrl+C** in that
   terminal to close the tunnel.

If the local port is busy, choose a different one and copy the updated command.
The tunnel assumes the cockpit accepts connections on the Spark's loopback
address. Keep cockpit access private.

### On the Spark itself

Open `http://localhost:30090/#live` in a browser on the Spark. The DGX Spark
has no built-in microphone: plug in a USB headset, microphone or webcam. Live
tells you when it finds none.

## Setup and memory

The review screen shows what needs to change, how much disk and memory are
available and which components will be installed. **Components and licenses**
lists sizes and licenses. The first installation includes a native build on
the Spark and can take several minutes. Live checks downloads against pinned
hashes. It can link to compatible Qwen3 ASR and Kokoro files from the speech
lane. If those files are removed, the next setup can download them again.
Retries reuse verified models, build sources and OpenCode. An interrupted
Python installation can require downloading the packages again. The space
estimate accounts for temporary Live files from an interrupted setup. Live
checks free space again after removing these files before it installs anything.

- Live needs the Arm64 environment with Python 3.12. If build tools are
  missing, install the packages shown in the review on the Spark and retry.
- Live uses a private copy of OpenCode 2.5.1. It can copy the identical
  build from your existing installation. Otherwise it downloads the pinned
  release. With `--no-opencode`, you must explicitly allow the private copy.
  **Agent** stays disabled and your normal client settings are preserved.
- If a different text lane or Nano profile is running, review the change.
  Live waits for requests to finish before switching. **Cancel wait** leaves
  the current requests running. If a separate workload is blocking the GPU,
  finish it first. Live checks memory again before loading the models.
- When a protection is off, **Review protections** opens Machine. A memory
  shortage can make the Spark unresponsive. You can acknowledge the warning
  and keep your settings if enough memory is available.
- Live checks available memory again during setup and warmup. It prepares
  OpenCode and the speech models before listening. With the CUDA 13 toolkit
  under `/usr/local/cuda`, Live prefers the GPU for Qwen3 ASR and Kokoro.
  It can also use the CPU for speech. Live indicates CPU use and replies
  may take longer. Only the affected speech component switches to CPU.
  The startup checks cannot reserve memory against other apps you open later.
- When finished, choose **Restore** to return to the previous setup if Live
  changed it. Check the proposed changes first. **Keep current setup** leaves
  the current lane and profile in place. The normal boot selection stays intact.
  If Nano has restarted in the meantime, Live can ask you to review the new
  instance before stopping it. A later manual profile selection takes priority.
  Check **Lanes** if Live can no longer restore the previous settings.
- While Nano runs the Live profile, other clients share its 256K limit, even
  if they advertise more. Live leaves your regular OpenCode and Vibe settings
  alone. To use 256K permanently, choose **Keep current setup**, then load
  that profile from **Lanes** to update managed clients.

## Talking while OpenCode works

Live speaks as one assistant. You can interrupt a spoken answer by talking, ask
for progress, add to the task or correct it, or ask it to work silently. To hear
replies again, ask it to speak. Check the label under your words to see what
Live did with them.

OpenCode runs the task. A relay on the same Nano model reads each sentence
you say, whether OpenCode works or not, with the session as it went (what you
said, every answer, the agent's steps) and what is true now (the time, the
running task, what finished or stopped, the files of the session). It does not
see the contents of the files, and a very long session keeps its most recent
part. It decides what to do with the sentence and, when it answers, says the
answer itself:

- a question Live answers itself, a status question, or a question about what
  was said before: answered, nothing is sent;
- a new task, or an addition or correction while a task runs: sent to OpenCode
  as you said it, then acknowledged with an echo of how you ended;
- “stop”, “arrête”, “never mind”: everything stops at once, without a
  confirmation question, and Live says so. What is already done stays;
- a sentence cut by a pause: Live waits and joins it to what you say next;
- a “hmm” or a “yeah” alone: nothing is answered or sent.

When the relay is unsure, it reads the sentence again after a moment of
thought; while a model thinks in silence, you hear a soft tic-tac. A correction
cannot undo an action that already ran.

A long result is read up to two sentences, and the rest stays on screen. Say
“read it all” to hear everything. A link is said as “the link on screen”, and a
file or folder path by its last name.

A sentence that starts with “OpenCode” goes to OpenCode as said. One that starts
with “Relay” (“Relais” in French) is answered without starting work. With each
new request, OpenCode also receives your latest voice exchanges.

To listen without being heard, select **Mute mic**, or press **M** on a
computer. Live keeps talking and hears nothing until you select **Turn mic on**.
A sentence cut by the switch is dropped, not sent.

When OpenCode requests permission, read the action on screen and select
**Allow once** or **Deny**. Saying “yes” does not grant permission.
If your microphone disconnects, select **Review request without a mic**
to make that decision without opening an audio device.
Live reads your OpenCode permission rules and adds Alzeo's restrictions
for OpenCode 2. A tool you allow can change files or contact other services.

Each conversation starts a fresh OpenCode session with Nano. Live links
the `skills`, `agents`, `commands` and `tools` folders from `~/.config/opencode`.
It can reuse a local Browse connection already running on the Spark.
It does not copy other global MCP connections, inline agent definitions
or plugins into the session. Choose a trusted project, as it can supply
its own settings and instructions.

Programs started from Live use temporary XDG config, cache, data and
state directories. A command may need separate setup even if it works
in your terminal. Save work in your project folder.

**End** closes the microphone. While a task is running you can let OpenCode
finish, stop the work too, or go back. After a short disconnect, reopen
Live in the same signed-in browser and press **Resume**. If the connection
dropped while you were speaking, check your last message and its delivery
label before repeating a command. Reconnecting never replays microphone audio
or sends a command again. Only one conversation can be active on a Spark.
Finish it before changing lanes or updating the box. From another tab or
device, Live says since when it is in use and can end that session after a
second press.

## Languages

The first choice follows the browser language when available. Change it in
Live between conversations. This browser remembers your language, voice and
microphone. Live has French and English controls. Experimental languages use
English controls.

| Conversation | Voices |
|---|---|
| English | Heart and Michael (US), Emma and George (UK) |
| French | Siwis |
| Spanish (experimental) | Dora, Alex |
| Italian (experimental) | Sara, Nicola |
| Brazilian Portuguese (experimental) | Dora, Alex |
| Hindi (experimental) | Alpha, Omega |

## What stays on the Spark

Speech recognition, synthesis and model inference run locally. Live does not
save microphone recordings. **Local history** lets you read saved text
conversations, including visible tool activity such as file names and
status. People with access to this cockpit can read this history. End
the conversation and wait for any remaining work to finish before
deleting a history entry. Starting a new conversation does
not load the old one. Deleting a conversation leaves files created by
the agent in your project.

The default location is `~/.local/share/qwen38-live`, including
`history.sqlite3`, and `timing.jsonl`: one line per answered turn with its
timings (speech, silence, recognition, answer, first sound), without any
words, kept to 2 MB and one older file. Live releases the speech workers after
the session and any remaining work finish. Installed components stay on disk
for reuse: after an update that changes the model list, the files that did not
change are taken from the previous folder, not downloaded again.

| Component | Role | License |
|---|---|---|
| [Mistral 5 Nano](mistral-5-nano-lane.md) | OpenCode and voice replies | [Model license](mistral-5-nano-lane.md) |
| [OpenCode](https://github.com/anomalyco/opencode) | Tools and project work | MIT |
| [TinyASR](https://huggingface.co/TelegramMessenger/TinyASR) | Interim transcription on CPU | Apache-2.0 |
| [Qwen3 ASR 1.7B](https://huggingface.co/ggml-org/Qwen3-ASR-1.7B-GGUF) | Transcribes speech at pauses and in segments as you speak | Apache-2.0 |
| [Kokoro 82M](https://huggingface.co/hexgrad/Kokoro-82M) | Speech synthesis | Apache-2.0 |
| [Silero VAD](https://github.com/snakers4/silero-vad) | Detects speech | MIT |
| [Smart Turn](https://huggingface.co/pipecat-ai/smart-turn-v3) | Helps distinguish a pause from a finished turn | BSD-2-Clause |

The native build uses TinyASR source (Apache-2.0), llama.cpp (MIT) and
Rust (MIT or Apache-2.0). See the [asset manifest](../servers/live/assets.json),
[OpenCode pin](../servers/live/live_client.py) and Python package lists for
[recognition](../servers/live/runtime.txt), [speech](../servers/live/synthesis.txt)
and [GPU acceleration](../servers/live/acceleration.txt) for versions and hashes.

## Reporting a problem

Include the Alzeo version, browser, language, whether the page used HTTPS or
localhost, what the screen showed and which step failed. A short example with
invented text is enough. Leave out recordings, private transcripts, keys,
connection URLs and the contents of tool calls.

When Live says audio runs on the CPU, the audio worker that did not start on the
GPU left its last error lines in `~/.local/share/qwen38-live/errors/`, one file
per worker and device (`asr-cuda.log`, for example), replaced at each failure.
Only what a worker printed before it was ready is kept, without secrets, and
nothing of a conversation.
