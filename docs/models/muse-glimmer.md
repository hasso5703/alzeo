# Muse Glimmer 1.5 30B on a DGX Spark

Meta Models' `Muse-Glimmer-1.5-30B-NVFP4` (Apache-2.0, with Meta's usage policy), a 30B model for agents and coding with a
window of 1,048,576 tokens, served by SGLang from the image its cookbook gives the model, with the matching DFlash-2
assistant. Text in, tool calls, and reasoning on every request, at `low`, `medium`, `high` or `xhigh`. The lane is in beta.

## One command

```bash
./switch-model.sh muse-glimmer
```

The one-line install sets up its unit and its first Load prepares it (85 GB with its image, an estimate).
`./install.sh --with-muse-glimmer` installs it at install and proves it.

`./switch-model.sh muse-glimmer-derisked` serves Blackfrost AI's DERISKED version in its place: its refusals removed by its
publisher, for authorized security research, never a default, and not measured here yet.
[What it is, and Meta's usage policy](../muse-glimmer-lane.md#the-derisked-version), to read first.

## Measured by its contributor

On [@erikvullings](https://github.com/erikvullings)' own DGX Spark (128 GB), not on our box, whose measurements are still
to be made: **58.6 tok/s** greedy median (`./bench/bench.sh`, 2026-12-21), 68.9 tok/s in all with eight requests of about
8,000 tokens (the prompts' reading included), a KV cache of 1,064,960 tokens, a needle found in a prompt of 998,061 tokens.

## In the repo

- [docs/muse-glimmer-lane.md](../muse-glimmer-lane.md), the lane page with its pins, its flags, its reasoning levels and
  what is not measured yet
- [BENCHMARKS.md](../BENCHMARKS.md#muse-glimmer-15-30b-nvfp4), every number with its conditions
