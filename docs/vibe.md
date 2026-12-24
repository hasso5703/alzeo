# Mistral Vibe integration

What `vibe-gen.py` adds to [Mistral Vibe](https://github.com/mistralai/mistral-vibe), Mistral's coding agent: the [Mistral 5 Nano lane](mistral-5-nano-lane.md) as one more model to pick. It needs Vibe 3.2.4 or later. Use 3.2.8 or later if you can: it brings Mistral's own compaction instructions for this model, and lets it see the images that tools return.

## Use it

On a box that has both the lane and the `vibe` command, the installer, an update and `./switch-model.sh mistral-5-nano` do it. If you install Vibe after the lane, run `./clients/vibe-gen.py` once. Then pick **Mistral 5 Nano (DGX Spark)** with `/model`, or start a session on it:

```bash
vibe --model mistral-5-nano-local
```

Without a Mistral account, make it your default first: Vibe checks the key of the default model before it reads `--model`. Put this line in `~/.vibe/config.toml`, above any `[section]`:

```toml
active_model = "mistral-5-nano-local"
```

## What is written

One file, `~/.vibe/config.d/alzeo.toml` (under `VIBE_HOME` if you set it). Vibe reads that folder beneath your `config.toml` and never writes to it. Your `config.toml`, your default model and your other providers are not touched.

| Setting | Value | Why |
|---|---|---|
| `api_base` | the box's proxy, `http://127.0.0.1:30001/v1` unless you moved it | the address the other clients use |
| `credential_command` | reads `~/.config/qwen38/api-key` | no copy of the key, and a new key is picked up |
| `reasoning_field_name` | `reasoning` | vLLM's name for the model's thoughts. Vibe shows them and sends them back with each tool round |
| `thinking`, `thinking_levels` | `max`, out of `low`, `high` and `max` | the three levels of the model |
| `max_context_length` | the window the installed unit serves | follows a change of window |
| `auto_compact_threshold` | 74,000, 173,000, 435,000 or 959,000 tokens for 128K, 256K, 512K or 1M | leaves room for a whole answer and one more step. Vibe's own default stops at 256,000 |
| `max_images` | 100 | what Mistral's API takes for this model. Vibe keeps 8 on a server it does not know |

To change one of them, name the model in your `config.toml` with only what differs. It wins over the file above:

```toml
[[models]]
alias = "mistral-5-nano-local"
thinking = "high"
auto_compact_threshold = 256000
```

`python3 clients/vibe-gen.py --dry-run` says what a run would change. `--remove` takes the file away, as removing the lane does.

## What still leaves the box

The session's own requests go to the proxy. With a Mistral account signed in, Vibe also asks a small model at Mistral for session titles, the smart approve check and prompt suggestions, even when the session runs on this lane. To keep those on the box too:

```toml
[utility_models]
title = "active"
smart_approve = "active"
prompt_suggestion = "active"
```

Web search, connectors and telemetry follow Vibe's own settings.

## Limits

- Vibe sends no cap on the answer: only the window bounds it. `agent_max_output_tokens` sets one, for every model.
- Vibe waits 12 minutes for the first token (`api_timeout = 720`). Reading a full 1M window with nothing cached [took about 15](mistral-5-nano-evidence.md#long-context-and-prefix-sharing). Raise it if you resume very long sessions after a restart of the engine.
- Before 3.2.8, an image returned by a tool, such as `read_file` on a PNG, reaches the model as the text `[Image]`.

Checked on 2026-12-24 with Vibe 3.2.7 and a scripted server, without a network: the file is read, the key command works, and a tool round and a compaction complete. The settings were also read in the source of 3.2.9.

[Back to the README](../README.md)
