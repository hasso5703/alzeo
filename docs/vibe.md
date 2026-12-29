# Mistral Vibe integration

What `vibe-gen.py` adds to [Mistral Vibe](https://github.com/mistralai/mistral-vibe), Mistral's coding agent: the [Mistral 5 Nano lane](mistral-5-nano-lane.md) as one more model to pick. It needs Vibe 3.2.4 or later. Use 3.2.8 or later if you can: it brings Mistral's own compaction instructions for this model, and lets it see the images that tools return.

## Use it

On a box that has both the lane and the `vibe` command, the installer, an update and `./switch-model.sh mistral-5-nano` do it. If you install Vibe after the lane, run `./clients/vibe-gen.py` once. Then pick **Mistral 5 Nano (DGX Spark)** with `/model`, or start a session on it:

```bash
vibe --model mistral-5-nano-local
```

Load Nano first. If another lane is active, it can answer under the Nano name.
For SGLang, the guard needs the exact served name and a confirmed request ID.
A request sent under the Nano alias can still get an answer without a loop check.
See [which streams can stop](clients.md#which-streams-can-stop).

Without a Mistral account, make it your default first: Vibe checks the key of the default model before it reads `--model`. Put this line in `~/.vibe/config.toml`, above any `[section]`:

```toml
active_model = "mistral-5-nano-local"
```

## What is written

One file, `~/.vibe/config.d/alzeo.toml`. Vibe reads that folder beneath your `config.toml` and never writes to it. Your `config.toml`, your default model and your other providers are not touched.

- **To refuse it**, leave an empty file of that name: `mkdir -p ~/.vibe/config.d && : > ~/.vibe/config.d/alzeo.toml`. Alzeo only writes over its own.
- **With `VIBE_HOME`**, the file goes there. The cockpit does not know a `VIBE_HOME` set in your shell alone, and writes under `~/.vibe`: after a change of window made there, run `./clients/vibe-gen.py` from that shell.

| Setting | Value | Why |
|---|---|---|
| `api_base` | the box's proxy, `http://127.0.0.1:30001/v1` unless you moved it | the address the other clients use |
| `credential_command` | reads `~/.config/qwen38/api-key` | no copy of the key, and a new key is picked up |
| `extra_headers` | `X-Alzeo-Vibe-Retry` set to `terminal-v1` | lets the local proxy identify a retry of an interrupted reasoning loop |
| `reasoning_field_name` | `reasoning` | vLLM's name for the model's thoughts. Vibe shows them and sends them back with each tool round |
| `thinking`, `thinking_levels` | `max`, out of `low`, `high` and `max` | the effort of the [published result of Vibe with this model](https://artificialanalysis.ai/agents/coding-agents/mistral-vibe) (preview build `3.2.7-w5rc1-nano-max`). pi starts at `high` |
| `max_context_length` | the window the installed unit serves | follows a change of window |
| `auto_compact_threshold` | 74,000, 173,000, 435,000 or 959,000 tokens for 128K, 256K, 512K or 1M | leaves room for a whole answer and one more step. Vibe's own default stops at 256,000 |
| `max_images` | 999 | what the lane's engine takes in one request. Past it, Vibe compacts the session (before 3.2.8, it leaves the oldest images out). By itself it keeps 8 on a server it does not know |

To change a setting of the model, name it in your `config.toml` with only what differs. This runs it at `high`:

```toml
[[models]]
alias = "mistral-5-nano-local"
thinking = "high"
```

On the 512K and 1M windows, `auto_compact_threshold = 256000` in that block compacts as early as Vibe does by itself. It is above what the smaller windows take.

A provider is replaced whole by the one of the same name in your `config.toml`. This one is `alzeo-nano`, so a provider of your own called `alzeo` stays yours and leaves the lane's alone. For a proxy with [TLS](clients.md#optional-tls-v616) or [a key per client](clients.md#optional-per-client-identity-v616), give all four lines:

```toml
[[providers]]
name = "alzeo-nano"
api_base = "https://spark.example:30001/v1"
credential_command = ["head", "-n", "1", "/home/you/spark-key"]
reasoning_field_name = "reasoning"
```

`python3 clients/vibe-gen.py --dry-run` says what a run would change. `--remove` takes the file away, as removing the lane does.

## If Vibe reports a reasoning loop

When you see `reasoning_loop`, check the last completed action. Ask Vibe to resume from that point using a different approach and to leave finished work alone. Check pending tool effects before approving another action.

If you already use Vibe, an Alzeo update normally refreshes its managed
profile. If you use a separate `VIBE_HOME`, run `./clients/vibe-gen.py`
from the updated checkout in the same shell you use for Vibe.
Start a new Vibe session to pick up the change. The profile needs the
`X-Alzeo-Vibe-Retry` header described above to recognize an immediate retry.

Vibe CLI 3.2.9 can automatically repeat a request after a stream error.
With the generated profile and the loopback proxy, an identical retry after
a reported loop gets HTTP 400 with `reasoning_loop` before it reaches the
engine again. A manual resend can also match. Change the instruction to resume.

This applies to a local `POST /v1/chat/completions` without query parameters,
with the profile's retry marker, one authorization header, the same credential,
the same Vibe session ID and an identical request body of at most 4 MiB.

The proxy keeps one keyed fingerprint per stopped generation in memory. Each can match once within ten seconds. Expired entries are cleared on a later check. The proxy checks only receipts already issued when it starts parsing the request line, before reading headers and body. This boundary is per request, including on a reused connection. It cannot establish when the client sent the request. If two identical requests overlap and both stop, each gets its own retry check. The proxy keeps at most 256 fingerprints and strips the marker before forwarding. A provider you define yourself, a remote connection or a changed request can take a different retry path.

If another box serves the request, the local proxy can recognize a complete loop error from a peer running the same guard. It performs the same one-time retry check locally. A truncated event or a different error format may leave Vibe to handle its own retry.

## What still leaves the box

The session, its compactions, its titles and `/btw` stay on the lane. This is what Vibe 3.2.7 to 3.2.9 sends elsewhere:

| What | Where | When | Turned off by |
|---|---|---|---|
| The conversation and the command to judge | a small Mistral model | under the `smart-approve` policy, with a Mistral key or sign-in | `allowed_models` |
| Your first message, to name a worktree | the same | `vibe --worktree` without a name, or a worktree the agent opens without one, with a Mistral key or sign-in | `allowed_models`, or a name |
| Your messages and the last reply, to suggest the next one | the same | in a client that shows suggestions. The `vibe` command does not | `allowed_models` |
| Web searches, and your Mistral connectors | Mistral | **on by default** with a Mistral key or sign-in | `enable_connectors = false` |
| The list of Mistral's models | Mistral | **on by default** with a Mistral key or sign-in | `enable_model_catalog = false` |
| Usage telemetry and experiments, crash reports | Mistral and its providers | **on by default**, crash reports even without an account | `enable_telemetry = false` |
| The search for a new version | PyPI | **on by default** | `enable_update_checks = false` |
| The state of a session's pull requests, through `gh` or `glab` | GitHub, GitLab | **on by default** once a session opens one | `enable_pr_monitoring = false` |

To keep all of it on the box, put these lines at the top of `~/.vibe/config.toml`:

```toml
active_model = "mistral-5-nano-local"
allowed_models = ["mistral-5-nano"]
enable_connectors = false
enable_model_catalog = false
enable_telemetry = false
enable_update_checks = false
enable_pr_monitoring = false
```

`allowed_models` also hides every model of another name, Mistral's hosted ones included, until you remove it. What the agent itself fetches or runs still goes where it points.

With these lines and no Mistral key or sign-in, Vibe asks for no outside address. With one, it still reads your account at Mistral (who you are, your plan, your organization's settings), and those requests carry nothing of the session. Both were seen on 3.2.7 in a sandbox that records every request, and the same settings were read in the source of 3.2.8 and 3.2.9.

## Limits

- Vibe sends no cap on the answer: only the window bounds it. `agent_max_output_tokens` sets one, for every model.
- Vibe waits 12 minutes for the first token (`api_timeout = 720`). The second half of a 1M window, with the first half cached, [took 10](mistral-5-nano-evidence.md#long-context-and-prefix-sharing). Raise it to resume a very long session after a restart of the engine, which empties the cache.
- One request holds at most 256 MiB, images included. The proxy refuses a larger one, and Vibe then compacts the session.
- Before 3.2.8, an image returned by a tool, such as `read_file` on a PNG, reaches the model as the text `[Image]`.

Checked on 2026-12-24 with Vibe 3.2.7 and 3.2.9 on the lane itself, at its 1M window: a file read with its tool, an image read, and a session that compacted on its way through six files (with a lower `auto_compact_threshold`) and still gave the number each one held. With a scripted server, a request past the proxy's limit compacts the session in both, and the turn finishes.

[Back to the README](../README.md)
