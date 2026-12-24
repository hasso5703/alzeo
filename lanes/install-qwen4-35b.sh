#!/usr/bin/env bash
# Install the Qwen4 35B-A3B lane: Qwen's Qwen4-35B-A3B (a mixture of experts, 35B with 3B active per token, a window of
# 1,048,576 tokens; text, images and video in, text out), in RadixArk's NVFP4 of it with RadixArk's DFlash2 draft, served
# by SGLang on the text lanes' port behind the proxy and its key. Idempotent, and safe to run alone.
#
#   ./lanes/install-qwen4-35b.sh                 first install, or update in place
#   ./lanes/install-qwen4-35b.sh --no-smoke      skip the proof at the end
#   ./lanes/install-qwen4-35b.sh --uninstall     remove the unit (the checkpoint and the image kept, said)
#   ./lanes/install-qwen4-35b.sh --units-only    the unit alone: no image, no checkpoint (install.sh, on demand)
#   ./lanes/install-qwen4-35b.sh --prepare       its image, pulled with no sudo: the cockpit's first Load
#                                          runs it (./lanes/prepare-lane.sh qwen4-35b)
#   ./lanes/install-qwen4-35b.sh --stage FILE    the unit for this box, written to FILE with no sudo:
#                                          switch-model.sh qwen4-35b installs FILE, once it has fetched the
#                                          checkpoint in the lane's image
#   QWEN4_35B_TARGET=qwen4-35b-uncensored   serve dealignai's uncensored Qwen4-35B-A3B in its own NVFP4 instead of
#                                          RadixArk's: its weights and its copy of Qwen's tokenizer, with
#                                          RadixArk's draft and serving flags, so the lane keeps its one
#                                          served-model-name either way. Set, it names the checkpoint, the installed
#                                          unit's too (switch-model.sh sets it); unset, an update keeps the checkpoint
#                                          the installed unit names, and a new unit, or ./install.sh --recommended,
#                                          takes RadixArk's.
#
# install.sh runs this on every plain install, like the other lanes; ./install.sh --no-qwen4-35b leaves it out of the
# run that passes it. It takes 47.7 GB of weights (the checkpoint, Qwen's tokenizer inside it, and its 0.8 GB draft) and
# an SGLang image of its own (37.8 GB unpacked); when the disk does not have the room, this refuses before downloading
# anything.
#
# WHY SGLANG, AND THIS IMAGE. The lane is older than the first SGLang release that serves Qwen4 (v1.0.1, 2026-12-22):
# SGLang's cookbook served it from the lmsysorg/sglang:qwen4 image, pinned here by the digest of its arm64 build, with the
# cookbook's DGX Spark recipe (docs/qwen4-35b-lane.md says each flag and what the reference box measured with it), and
# Qwen's card names SGLang first among the engines for it.
# The weights are RadixArk's NVFP4 (the routed experts in NVFP4, everything else as Qwen published it), the checkpoint
# the cookbook's DGX Spark recipe names, and RadixArk's DFlash2 draft, the one of the recipe's DFlash2 arm. The checkpoint
# carries Qwen's tokenizer code as RadixArk copied it from Qwen's repository (the path the cookbook and Qwen's card
# recommend): it renders a conversation as Qwen's own does, and refuses an argument it does not know, which SGLang never
# passes it (it hands Qwen4's tokenizer its three thinking arguments alone). The later copy dealignai's checkpoint carries
# renders the same prompts, and ignores such an argument with a warning.
#
# ONE ENGINE AT A TIME. The unit says so with Conflicts=: starting it stops whichever lane serves, and starting
# another lane stops it.
# NO_COLOR set (no-color.org: any value but empty): plain text for a screen reader or a log, no color, no drawn mark,
# and no progress drawn again in place (docker pull --quiet on a terminal, Hugging Face's bars off). The same block in
# every script, which uses some of its colors only:
# shellcheck disable=SC2034
if [ -n "${NO_COLOR:-}" ]; then C_OFF='' C_STEP='' C_FAIL='' C_ERR='' C_DONE='' C_OK='' C_WARN='' C_MARK='' C_ARROW='' C_CHECK='' C_PULL=''
  export HF_HUB_DISABLE_PROGRESS_BARS=1
  if [ -t 1 ]; then C_PULL=1; fi   # docker draws its progress again in place on a terminal only
else C_OFF=$'\033[0m' C_STEP=$'\033[1;36m' C_FAIL=$'\033[0;31m' C_ERR=$'\033[1;31m' C_DONE=$'\033[1;32m' C_OK=$'\033[0;32m' C_WARN=$'\033[1;33m' C_MARK='── ' C_ARROW='▶ ' C_CHECK='✅ ' C_PULL=; fi
set -euo pipefail
# One spelling of the home, without a trailing slash, as install.sh says why: the cockpit's
# exact-argv sudoers is rendered from it and has to match the cockpit's own calls (2026-10-22).
while [ -n "${HOME:-}" ] && [ "$HOME" != / ] && [ "${HOME%/}" != "$HOME" ]; do HOME="${HOME%/}"; done; export HOME
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UNIT=qwen38-qwen4-35b.service
# where systemd reads the units, the one variable lanes.sh and vllm-lane.sh read the other units by
INSTALLED="${LANES_UNIT_DIR:-/etc/systemd/system}/$UNIT"
CONTAINER=qwen38-qwen4-35b
die(){ printf '\n'"${C_ERR-}"'ERROR:'"${C_OFF-}"' %s\n' "$*" >&2; exit 1; }
step(){ printf '\n'"${C_STEP-}${C_MARK-}"'%s'"${C_OFF-}"'\n' "$*"; }

# Under sudo every path below moves to /root: the cache, the config and the key the unit
# reads. install.sh refuses the same way, for the same reason.
if [ "$(id -u)" = "0" ] && [ "${ALLOW_ROOT:-0}" != "1" ]; then
  die "run this as the user who will use the box, not as root (everything it installs is addressed from \$HOME)."
fi

SMOKE=1; ACTION=install; MODE=full
for a in "$@"; do case "$a" in
  --no-smoke) SMOKE=0 ;;
  --uninstall) ACTION=uninstall ;;
  # The two halves of a lane installed on demand, as for the other lanes: --units-only puts in what needs root (the
  # unit, its start scripts) and nothing heavy, and --prepare pulls the lane's image as the user, with no sudo, when
  # the cockpit first loads the lane. The checkpoint comes with that Load's switch, as for any Load.
  --units-only) [ "$MODE" = full ] || die "--units-only and --prepare are the two halves of an install: one at a time"; MODE=units ;;
  --prepare) [ "$MODE" = full ] || die "--units-only and --prepare are the two halves of an install: one at a time"; MODE=prepare ;;
  --stage) [ "$MODE" = full ] || die "--stage is a mode of its own"; MODE=stage ;;
  -h|--help) awk 'NR > 1 && !/^#/ { exit } NR > 1' "$0"; exit 0 ;;
  *) if [ "$MODE" = stage ] && [ -z "${STAGE_OUT:-}" ]; then STAGE_OUT="$a"; else die "unknown option: $a"; fi ;;
esac; done
if [ "$MODE" = stage ] && [ -z "${STAGE_OUT:-}" ]; then die "--stage takes the file to write the unit to"; fi

CONFIG_DIR="$HOME/.config/qwen38"
# the text lane the box comes back to, one record shared with switch-model.sh (lanes.sh)
# shellcheck source=lanes/lanes.sh
. "$HERE/lanes/lanes.sh"
# A 64 GB DGX Spark cannot hold this lane as measured (boxmem.py): its weights alone take 44.7 GiB once loaded on a 128 GB
# box, and no 64 GB run was made. Refused there before anything is fetched; --uninstall still takes away what was put.
[ "$ACTION" = uninstall ] || [ "$(box_mem_class)" != 64 ] || lane_fits qwen4-35b || die "The Qwen4 35B-A3B lane needs a 128 GB DGX Spark, and this box is a 64 GB one."
# A terminal opened before the account joined the docker group: the run goes on with it (lanes.sh).
docker_session bash "$HERE/lanes/${BASH_SOURCE[0]##*/}" "$@"
# what the SGLang lanes' installers share: the engine's cache and port, the uninstall, the service, the preflight
# and the room, the fetch, the proof (most of it vllm-lane.sh's)
# shellcheck source=lanes/sglang-lane.sh
. "$HERE/lanes/sglang-lane.sh"
VLANE=qwen4-35b; VLANE_SHORT="Qwen4 35B-A3B"

# The pins, at column 0 like install.sh's. switch-model.sh, check-pins.sh and the cockpit read them here.
# The image SGLang's cookbook serves Qwen4 with (lmsysorg/sglang:qwen4), by the digest of its arm64 build, the one the
# reference box ran it on (2026-12-04): SGLang 0.5.24.dev1+gcd1dc28, transformers 5.19.0, torch 2.14.1 on CUDA 13.0.
QWEN4_35B_IMAGE="lmsysorg/sglang@sha256:ee7b5f2e97a68a122f172f26bbb6bc76f7f3e505999f302059364fd4d44eefaf"
# RadixArk's NVFP4 of Qwen4-35B-A3B (Apache-2.0), at the revision measured on 2026-12-04: the routed experts of the 40
# layers in NVFP4, the n-gram table in FP8, everything else (attention, the shared experts, the vision tower, the MTP
# head, which this lane leaves unused: its draft is RadixArk's DFlash2) as Qwen published it.
QWEN4_35B_REPO="RadixArk/Qwen4-35B-A3B-NVFP4"
QWEN4_35B_REV="7d83fac3c8f038eebf69d6373e332853fb5001a7"
# RadixArk's DFlash2 draft for it (395M parameters in BF16, five layers that read the target's layers 19, 23, 27, 31 and
# 35; its card), the draft SGLang's cookbook gives Qwen4-35B-A3B, at the revision measured on 2026-12-04.
QWEN4_35B_DRAFT_REPO="RadixArk/Qwen4-35B-A3B-Dflash2"
QWEN4_35B_DRAFT_REV="cb9d9b21871526620506c9a6fb4d3f5ffff1bdc7"
# The two repositories at these revisions, 46,920,516,696 and 790,333,844 bytes (their files on the reference box and
# the Hub's API, 2026-12-04), 47.71 GB (10^9 bytes) together, rounded up: the room their fetch asks.
QWEN4_35B_GB="48"
# dealignai's uncensored Qwen4-35B-A3B in its own NVFP4: by its card, a Hessian-calibrated GPTQ quantization (NVIDIA ModelOpt 0.48.0) of an uncensored BF16 Qwen4-35B-A3B, at the
# revision measured on 2026-12-04: its routed experts in NVFP4, its n-gram table in FP8 and every other tensor in BF16,
# RadixArk's layout, the same architecture and window, so RadixArk's draft and the serving flags serve both (its card
# says the draft works with it). Its hf_quant_config.json lists no excluded module: SGLang reads config.json's, which
# has the per-layer map (quantized_layers), and that file alone.
# Its tokenizer and processor are Qwen's: every file of their code and configuration is, byte for byte, the file of
# Qwen/Qwen4-35B-A3B (and of RadixArk's checkpoint since its revision of 2026-12-07), a later copy than the one RadixArk's
# pinned revision carries, which renders the same prompts. Its unit reads them in its own snapshot, as the standard
# one does, and tests/lane-templates-check.py pins its encoder as it pins RadixArk's. Its config.json names no code (no
# auto_map) and differs from RadixArk's in its transformers_version alone.
QWEN4_35B_UNC_REPO="dealignai/Qwen4-35B-A3B-UNCENSORED-NVFP4"
QWEN4_35B_UNC_REV="d5c7e9e04dd78be803bea6836f82159aa1dc822e"
# its snapshot, its own copy of the draft in dflash2/ (which the unit does not load) included, and RadixArk's
# draft: 47,710,819,348 + 790,333,844 bytes, 48.50 GB, rounded up
QWEN4_35B_UNC_GB="49"
# the target a box comes with, and the one ./install.sh --recommended moves a box back to
QWEN4_35B_DEFAULT="qwen4-35b"
LOCAL_IMAGE="$QWEN4_35B_IMAGE"
# The checkpoint: the installed unit's when it names one (an update keeps what the box serves), else QWEN4_35B_TARGET,
# read the way install-kolibri.sh reads its variant for its two checkpoints.
# One reading of it for this installer, install.sh and conformity.py (lanes.sh, qwen4_35b_target: its lines, its comments
# left out; review of v1.64.5)
INSTALLED_TARGET="$(qwen4_35b_target "$INSTALLED" "${BASH_SOURCE[0]}")"
# ./install.sh --recommended installs the default checkpoint whatever the installed unit names
if [ "${QWEN38_RECOMMENDED:-0}" = 1 ]; then INSTALLED_TARGET=""; fi
# an uninstall serves no checkpoint: a stray QWEN4_35B_TARGET does not stop it (review of v1.64.5)
[ "$ACTION" != uninstall ] || QWEN4_35B_TARGET=""
case "${QWEN4_35B_TARGET:-}" in
  "") TARGET="$QWEN4_35B_DEFAULT"; [ "$INSTALLED_TARGET" = qwen4-35b-uncensored ] && TARGET=qwen4-35b-uncensored ;;
  qwen4-35b|qwen4-35b-uncensored) TARGET="$QWEN4_35B_TARGET" ;;
  *) die "QWEN4_35B_TARGET takes qwen4-35b or qwen4-35b-uncensored, got: $QWEN4_35B_TARGET" ;;
esac
if [ "$TARGET" = qwen4-35b-uncensored ]; then
  MODEL="$QWEN4_35B_UNC_REPO"; MODEL_REV="$QWEN4_35B_UNC_REV"; WEIGHTS_GB="$QWEN4_35B_UNC_GB"
else
  MODEL="$QWEN4_35B_REPO"; MODEL_REV="$QWEN4_35B_REV"; WEIGHTS_GB="$QWEN4_35B_GB"
fi
# Its pull at its peak: 37.8 GB unpacked (docker image inspect on the reference box) and 16.3 GB to download (its arm64
# build on Docker Hub, read 2026-12-04), which the containerd image store (Docker 29's default on a new install) keeps
# beside it, 50.4 GiB; ceil(x 1.02) + 1 as df -BG rounds up (install-lfm3.sh counts its image so).
IMAGE_GB=53

# The text lanes' cache and port: this lane is one of them for the proxy (vllm-lane.sh).
vlane_engine_env "${QWEN4_35B_PORT:-}"

if [ "$ACTION" = uninstall ]; then
  step "Removing the Qwen4 35B-A3B lane"
  vlane_uninstall_unit
  vlane_uninstall_clients
  slane_uninstall_runtime "$QWEN4_35B_REPO" "$QWEN4_35B_UNC_REPO" "$QWEN4_35B_DRAFT_REPO"
  exit 0
fi

# The unit, rendered for this box: written to $1.
render_unit(){
  sed -e "s|__USER__|$(id -un)|g" -e "s|__GROUP__|$(id -gn "$(id -un)")|g" -e "s|__HOME__|$HOME|g" \
      -e "s|__IMAGE__|$QWEN4_35B_IMAGE|g" -e "s|__HF_CACHE__|$HF_CACHE|g" \
      -e "s|__MODEL__|$MODEL|g" -e "s|__REV__|$MODEL_REV|g" \
      -e "s|__TOKENIZER__|/root/.cache/huggingface/hub/models--${MODEL//\//--}/snapshots/$MODEL_REV|g" \
      -e "s|__DRAFT__|$QWEN4_35B_DRAFT_REPO|g" -e "s|__DRAFT_REV__|$QWEN4_35B_DRAFT_REV|g" \
      -e "s|__ENGINE_BIND__|$ENGINE_BIND|g" -e "s|__PORT__|$PORT|g" \
      "$HERE/systemd/$UNIT.template" > "$1"
  if grep -q '__[A-Z][A-Z0-9_]*__' "$1"; then die "the unit template still holds an unsubstituted placeholder: $(grep -o '__[A-Z][A-Z0-9_]*__' "$1" | sort -u | tr '\n' ' ')"; fi
}

# The lane's caches, made as this user so that docker does not make them as root when it mounts them: the kernels
# SGLang, FlashInfer and Triton compile and tune at the engine's first start (/root/.cache/sglang in the container),
# kept from one start to the next, and the tokenizer's code transformers copies (HF_MODULES_CACHE).
QWEN4_35B_CACHES=("$CONFIG_DIR/$VLANE-cache" "$CONFIG_DIR/$VLANE-cache/sglang" "$CONFIG_DIR/$VLANE-cache/hf_modules")

# Step 4, the one part that needs root: the unit and its start scripts. A function, since a lane installed on
# demand (--units-only) takes it straight after the preflight.
install_service(){
  step "4/5 Service"
  slane_service_files "${QWEN4_35B_CACHES[@]}"
  RENDER="$(mktemp)"; trap 'rm -f "$RENDER"' EXIT
  render_unit "$RENDER"
  # with the two start files it mounts (slane_service_files writes them above): a lane that serves and started before
  # either was written runs an older one, which the installer says and vlane_prove restarts for (review of v1.64.5)
  vlane_put_unit "$RENDER" "$CONFIG_DIR/sglang-start.sh" "$CONFIG_DIR/sglang-start.py"
  # Installed, not switched to: the lane this box serves stays the lane it serves.
  echo "installed as a lane of its own. Switch to it like any lane:"
  echo "  the cockpit: Load on Qwen4 35B-A3B in the Lanes view"
  echo "  a terminal : ./switch-model.sh qwen4-35b (or qwen4-35b-uncensored), then the commands it prints"
}

# The checkpoint and the draft, in the lane's image (vllm-lane.sh's fetch, ckpt-fetch.py), both pinned as refs/main: the
# unit names each revision, runs with HF_HUB_OFFLINE=1, and SGLang's speculative hook reads the draft's config by its
# name, through refs/main, which a download by commit never writes (as the Liquid AI LFM2.5 24B-A2B lane's draft).
fetch_files(){
  vlane_fetch "$MODEL" "$MODEL_REV" pin
  vlane_fetch "$QWEN4_35B_DRAFT_REPO" "$QWEN4_35B_DRAFT_REV" pin
}

# --stage: the unit for this box, for switch-model.sh, with no sudo, its cache folders made first (docker would make
# them as root), and the fixes it mounts put in place (slane_start_file).
if [ "$MODE" = stage ]; then
  mkdir -p "${QWEN4_35B_CACHES[@]}"
  slane_start_file
  render_unit "$STAGE_OUT"
  exit 0
fi

step "1/5 Preflight (Qwen4 35B-A3B: $MODEL @ ${MODEL_REV:0:12}, $QWEN4_35B_DRAFT_REPO @ ${QWEN4_35B_DRAFT_REV:0:12})"
vlane_preflight lanes/engine-preflight.sh lanes/engine-secrets.sh lanes/ckpt-fetch.py lanes/sglang-start.py lanes/sglang-start.sh
vlane_room "$QWEN4_35B_IMAGE" "$MODEL" "$QWEN4_35B_DRAFT_REPO"
if [ "$MODE" = units ]; then
  echo "OK: $(uname -m), key present; the image and the checkpoint come with the lane's first Load"
  install_service
  step "Done: the Qwen4 35B-A3B lane is installed; its first Load prepares it"
  echo "  the cockpit: Load on Qwen4 35B-A3B in the Lanes view pulls its image (16.3 GB to download), fetches its"
  echo "               checkpoint and its draft (about $WEIGHTS_GB GB), then starts it"
  echo "  a terminal : ./lanes/install-qwen4-35b.sh --prepare, then ./switch-model.sh qwen4-35b (or qwen4-35b-uncensored) and the commands it prints"
  exit 0
fi

step "2/5 Image (${QWEN4_35B_IMAGE:0:40}...)"
if docker image inspect "$QWEN4_35B_IMAGE" >/dev/null 2>&1; then
  echo "already here"
else
  docker pull ${C_PULL:+--quiet} "$QWEN4_35B_IMAGE" \
    || die "docker pull of $QWEN4_35B_IMAGE failed. Causes: no internet, a Docker Hub rate limit (retry in a few minutes, or docker login), or the digest removed upstream."
fi
# its local tag, so that a docker image prune leaves it alone, and the tags of the images it was pinned to before
# go (lanes.sh)
pin_tag qwen4-35b "$QWEN4_35B_IMAGE"
unpin_stale qwen4-35b "$QWEN4_35B_IMAGE" || true

if [ "$MODE" = prepare ]; then
  step "Done: the Qwen4 35B-A3B lane's image is ready; its Load fetches the checkpoint and starts it"
  exit 0
fi

step "3/5 Checkpoint and draft ($MODEL @ ${MODEL_REV:0:12}, $QWEN4_35B_DRAFT_REPO @ ${QWEN4_35B_DRAFT_REV:0:12}, resumable)"
fetch_files

install_service

if [ "$SMOKE" -eq 0 ]; then step "Done (proof skipped)"; exit 0; fi

step "5/5 Proving it serves (a reply and a tool call, then the box goes back to the lane it was serving)"
# Its reasoning off, as Qwen's tokenizer takes it (reasoning_effort off, enable_thinking false: the one pair of the two
# that says off), so that the reply is the reply.
VLANE_SERVED=qwen4-35b-a3b; VLANE_KWARGS='{"reasoning_effort":"off","enable_thinking":false}'; VLANE_REPLY_TOKENS=256
VLANE_PARSERS="the qwen4 tool-call parser is"; VLANE_BOOT="about 10 min (longer at its first start)"; VLANE_WAIT_MIN=25
vlane_prove

step "Done: the Qwen4 35B-A3B lane is installed and proved it serves on $ENGINE_BIND:$PORT"
