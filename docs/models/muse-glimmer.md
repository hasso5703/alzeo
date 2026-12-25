# Muse Glimmer 1.5 30B on a DGX Spark

Meta Models' `Muse-Glimmer-1.5-30B-NVFP4` (Apache-2.0, with Meta's usage policy), a 30B model for agents and coding with a
window of up to 1,048,576 tokens, served by SGLang from the image its cookbook gives the model, with the matching DFlash-2
assistant. Text, images and video in, tool calls, and reasoning on every request, at `low`, `medium`, `high` or `xhigh`.

## One command

```bash
./switch-model.sh muse-glimmer
```

It takes a window of 1M and a cache of 1.2 million tokens. `--profile 256k compact` takes a smaller window and leaves more
of the memory free: [every choice, with what it takes](../muse-glimmer-lane.md#context-and-memory).

The one-line install sets up its unit and its first Load prepares it (85 GB with its image).
`./install.sh --with-muse-glimmer` installs it at install and proves it.

`./switch-model.sh muse-glimmer-derisked` serves Blackfrost AI's DERISKED version in its place: its refusals removed by its
publisher, for authorized security research, never a default.
[What it is, and Meta's usage policy](../muse-glimmer-lane.md#the-derisked-version), to read first.

## Measured

On the reference box (2026-12-25), with the GPU clock capped at 2,000 MHz where it can run at 2,411, so a floor:

- **57.7 tok/s** on one request, greedy median of three runs of `./bench/bench.sh`;
- 67, 110, 196, 297 and 354 tok/s in all with 1, 2, 4, 8 and 16 requests writing code at once, 197 with 16 writing prose;
- a sentence found in a prompt of 798,518 tokens, in 26 min 29 s;
- 38 pictures and videos of 38 read right, 195 and 195 of 200 GSM8K problems and 162 and 160 of 164 HumanEval ones, in two passes.

[The whole table](../muse-glimmer-lane.md#measured-on-the-reference-box).

[@erikvullings](https://github.com/erikvullings), who contributed the lane, measured it on their own DGX Spark too: 58.6 tok/s
greedy median, and a needle found in a prompt of 998,061 tokens.

## In the repo

- [docs/muse-glimmer-lane.md](../muse-glimmer-lane.md), the lane page: its choices, its images, its pins, its flags, its
  reasoning levels and its measurements
- [BENCHMARKS.md](../BENCHMARKS.md#muse-glimmer-15-30b-nvfp4), every number with its conditions
