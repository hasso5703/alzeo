#!/usr/bin/env bash
# Install the Muse Glimmer 1.5 30B lane: Meta Models' Muse Glimmer 1.5 (30B, for agents and coding, a window of
# 1,048,576 tokens; text, images and video in) in their NVFP4 of it, with their DFlash-2 assistant as its draft, served by
# SGLang on the text lanes' port behind the proxy and its key. Contributed by @erikvullings (#107). Idempotent, and safe
# to run alone.
#
#   MUSE_GLIMMER_LOAD=eager   experimental loading into host memory, with the same memory limits
#   MUSE_GLIMMER_LOAD=default restore the engine default. An update keeps the choice unless --recommended.
#   ./lanes/install-muse-glimmer.sh                 first install, or update in place
#   ./lanes/install-muse-glimmer.sh --no-smoke      skip the proof at the end
#   ./lanes/install-muse-glimmer.sh --uninstall     remove the unit (the checkpoints and the image kept, said)
#   ./lanes/install-muse-glimmer.sh --units-only    the unit alone: no image, no checkpoint (install.sh, on demand)
#   ./lanes/install-muse-glimmer.sh --prepare       its image, pulled with no sudo: the cockpit's first Load
#                                             runs it (./lanes/prepare-lane.sh muse-glimmer)
#   ./lanes/install-muse-glimmer.sh --stage FILE    the unit for this box, written to FILE with no sudo:
#                                             switch-model.sh muse-glimmer installs FILE, once it has fetched the
#                                             checkpoints in the lane's image
#   MUSE_GLIMMER_TARGET=muse-glimmer-derisked serve Blackfrost AI's DERISKED Muse Glimmer 1.5 30B, its refusals removed
#                                             by its publisher, in its own NVFP4 instead of Meta Models' checkpoint, with
#                                             the same assistant, flags and served name (docs/muse-glimmer-lane.md says
#                                             what it is). Never a default. Set, it names the checkpoint, the installed
#                                             unit's too (switch-model.sh sets it); unset, an update keeps the checkpoint
#                                             the installed unit names, and a new unit, or ./install.sh --recommended,
#                                             takes Meta Models'
#   ./lanes/install-muse-glimmer.sh --profile WINDOW MEMORY   the window of a request (128k, 256k, 512k or 1m) and the cache its
#                                             requests share (compact, shared or dedicated; 1m takes shared or dedicated),
#                                             with any mode above; clients/oc-muse-glimmer.py has what each asks. Without it,
#                                             an update keeps the choice the installed unit names, and a new unit takes 1m
#                                             and shared
#
# install.sh runs this on every plain install, like the other lanes; ./install.sh --no-muse-glimmer leaves it out of the
# run that passes it. It takes 19.3 GB of weights (27.2 for the DERISKED checkpoint) and an SGLang image of its own (18.3 GB
# to download); when the disk does not have the room, this refuses before downloading anything.
#
# WHY SGLANG, AND THIS IMAGE. SGLang 1.0.1 (2026-12-22) does not have Muse Glimmer 1.5: SGLang's cookbook serves it from the
# lmsysorg/sglang:dev-muse-glimmer-15 image, a development build, pinned here by the digest of its arm64 build, with the
# cookbook's DGX Spark recipe for the NVFP4 checkpoint (docs/muse-glimmer-lane.md says what is followed upstream).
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
while [ -n "${HOME:-}" ] && [ "$HOME" != / ] && [ "${HOME%/}" != "$HOME" ]; do HOME="${HOME%/}"; done; export HOME
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UNIT=qwen38-muse-glimmer.service
INSTALLED="${LANES_UNIT_DIR:-/etc/systemd/system}/$UNIT"
CONTAINER=qwen38-muse-glimmer
die(){ printf '\nERROR: %s\n' "$*" >&2; exit 1; }
step(){ printf '\n%s%s%s%s\n' "$C_STEP" "$C_MARK" "$*" "$C_OFF"; }

[ "$(id -u)" != 0 ] || [ "${ALLOW_ROOT:-0}" = 1 ] || die "run this as the user who will use the box, not as root."

SMOKE=1; ACTION=install; MODE=full; PROFILE=(); ARGS=("$@")
while [ $# -gt 0 ]; do a="$1"; shift; case "$a" in
  --no-smoke) SMOKE=0 ;;
  --uninstall) ACTION=uninstall ;;
  --units-only) [ "$MODE" = full ] || die "--units-only and --prepare are the two halves of an install"; MODE=units ;;
  --prepare) [ "$MODE" = full ] || die "--units-only and --prepare are the two halves of an install"; MODE=prepare ;;
  --stage) [ "$MODE" = full ] || die "--stage is a mode of its own"; MODE=stage ;;
  --profile) [ $# -ge 2 ] || die "--profile takes a window and a memory setting, for example --profile 256k compact"
    PROFILE=("$1" "$2"); shift 2 ;;
  -h|--help) awk 'NR > 1 && !/^#/ { exit } NR > 1' "$0"; exit 0 ;;
  *) if [ "$MODE" = stage ] && [ -z "${STAGE_OUT:-}" ]; then STAGE_OUT="$a"; else die "unknown option: $a"; fi ;;
esac; done
[ "$MODE" != stage ] || [ -n "${STAGE_OUT:-}" ] || die "--stage takes the file to write the unit to"

CONFIG_DIR="$HOME/.config/qwen38"
. "$HERE/lanes/lanes.sh"
if [ "$ACTION" != uninstall ]; then
  WEIGHT_MODE="$(lane_weight_mode MUSE_GLIMMER_LOAD "${MUSE_GLIMMER_LOAD:-}" "$INSTALLED")"
fi
# A 64 GB DGX Spark cannot hold this lane as it is set (boxmem.py): its share of the memory is a 128 GB box's, and no
# 64 GB run was made. Refused there before anything is fetched; --uninstall still takes away what was put.
[ "$ACTION" = uninstall ] || [ "$(box_mem_class)" != 64 ] || lane_fits muse-glimmer || die "The Muse Glimmer 1.5 30B lane needs a 128 GB DGX Spark, and this box is a 64 GB one."
# A terminal opened before the account joined the docker group: the run goes on with it (lanes.sh).
docker_session bash "$HERE/lanes/${BASH_SOURCE[0]##*/}" "${ARGS[@]}"
. "$HERE/lanes/sglang-lane.sh"
VLANE=muse-glimmer; VLANE_SHORT="Muse Glimmer 1.5 30B"; SLANE_START_PY=sglang-start-muse.py

# SGLang's dev-muse-glimmer-15 image, by the digest of its arm64 build (its label: commit 871b8b40, 2026-12-18), and the
# two checkpoints, at the revisions its contributor measured (2026-12-21).
MUSE_IMAGE="lmsysorg/sglang@sha256:cb274be032b4430ab38383ef7ae80b16ef3e9db783088dc5e64b0aef79ff6b7c"
MUSE_REPO="meta-models/Muse-Glimmer-1.5-30B-NVFP4"
MUSE_REV="10be8b0abc62ea899ac715f7d9ad29517b203604"
MUSE_DRAFT_REPO="meta-models/Muse-Glimmer-1.5-30B-NVFP4-assistant"
MUSE_DRAFT_REV="29586efd3008f8df8f0c6fd573ec283e3cd85e43"
# The two repositories at these revisions, 17,430,148,363 and 1,870,271,176 bytes (the Hub's API, 2026-12-24), 19.30 GB
# (10^9 bytes) together, rounded up: the room their fetch asks.
MUSE_GB="20"
# Blackfrost AI's DERISKED Muse Glimmer 1.5 30B in its own NVFP4 (Apache-2.0, 2026-12-19): Meta Models' model, its refusals
# removed by its publisher, never a default. Its chat template, its tokenizer and its processor are Meta Models' files byte
# for byte, and its architecture and window the same, so the assistant, the flags and the served name serve both. Its
# attention is in static FP8 and its MLP in NVFP4, its embeddings and its head in BF16: read in the image's own source, each
# tensor has its place there (ModelOpt's MIXED_PRECISION), and the transformers 5.19.0 its card asks is the image's.
MUSE_DERISKED_REPO="Blackfrost-Research/Muse-Glimmer-1.5-30B-DERISKED-NVFP4"
MUSE_DERISKED_REV="19405e396fc33acbbc9a9447ec632b2ad8e357dd"
# its snapshot, 25,349,473,103 bytes (the Hub's API, 2026-12-24), and the assistant, 27.22 GB together, rounded up
MUSE_DERISKED_GB="28"
# the target a box comes with, and the one ./install.sh --recommended moves a box back to
MUSE_GLIMMER_DEFAULT="muse-glimmer"
LOCAL_IMAGE="$MUSE_IMAGE"
DRAFT_REPO="$MUSE_DRAFT_REPO"; DRAFT_REV="$MUSE_DRAFT_REV"
DRAFT_PATH="/root/.cache/huggingface/hub/models--${DRAFT_REPO//\//--}/snapshots/$DRAFT_REV"
# The checkpoint: MUSE_GLIMMER_TARGET's, else the one the installed unit names (an update keeps what the box serves), as the
# Qwen4 35B-A3B lane's installer chooses between its two; one reading of the unit for this installer and install.sh (lanes.sh,
# muse_glimmer_target)
INSTALLED_TARGET="$(muse_glimmer_target "$INSTALLED" "${BASH_SOURCE[0]}")"
if [ "${QWEN38_RECOMMENDED:-0}" = 1 ]; then INSTALLED_TARGET=""; fi
# an uninstall serves no checkpoint: a stray MUSE_GLIMMER_TARGET does not stop it
[ "$ACTION" != uninstall ] || MUSE_GLIMMER_TARGET=""
case "${MUSE_GLIMMER_TARGET:-}" in
  "") TARGET="${INSTALLED_TARGET:-$MUSE_GLIMMER_DEFAULT}" ;;
  muse-glimmer|muse-glimmer-derisked) TARGET="$MUSE_GLIMMER_TARGET" ;;
  *) die "MUSE_GLIMMER_TARGET takes muse-glimmer or muse-glimmer-derisked, got: $MUSE_GLIMMER_TARGET" ;;
esac
if [ "$TARGET" = muse-glimmer-derisked ]; then
  MODEL="$MUSE_DERISKED_REPO"; MODEL_REV="$MUSE_DERISKED_REV"; WEIGHTS_GB="$MUSE_DERISKED_GB"
else
  MODEL="$MUSE_REPO"; MODEL_REV="$MUSE_REV"; WEIGHTS_GB="$MUSE_GB"
fi
# The window of a request and the cache its requests share: --profile's, else the choice the installed unit names, else the
# default of clients/oc-muse-glimmer.py, which has what each asks of the memory, for either checkpoint
if [ "$ACTION" != uninstall ]; then
  [ "${#PROFILE[@]}" -eq 2 ] || read -r -a PROFILE < <(python3 -I "$HERE/clients/oc-muse-glimmer.py" --installed "$INSTALLED") || true
  MEMORY_FLAGS="$(python3 -I "$HERE/clients/oc-muse-glimmer.py" --profile "${PROFILE[@]}")" \
    || die "--profile takes a window (128k, 256k, 512k or 1m) and a memory setting (compact, shared or dedicated; 1m takes shared or dedicated), got: ${PROFILE[*]}"
  HOST_GIB="$(python3 -I "$HERE/clients/oc-muse-glimmer.py" --host "${PROFILE[@]}")"
  # An earlier experiment on a smaller checkpoint or a different cache
  # does not qualify this combination. Do not silently lower the host limit.
  if [[ $WEIGHT_MODE == eager && -z ${MUSE_GLIMMER_LOAD:-} ]]; then
    _was="$(python3 -IB "$HERE/clients/oc-muse-glimmer.py" --installed "$INSTALLED")"
    if [[ $TARGET != "$INSTALLED_TARGET" || ${PROFILE[*]} != "$_was" ]]; then
      die "Changing the checkpoint or profile with experimental loading needs a new memory check. Use MUSE_GLIMMER_LOAD=default for the switch, or explicitly set MUSE_GLIMMER_LOAD=eager for a monitored test."
    fi
  fi
fi
# Its pull on the reference box (2026-12-24): 18.33 GB to download (the layers of its arm64 manifest, 18,326,484,404 bytes) and
# 41.76 GB unpacked (docker's own size), the two together while it is pulled, in GiB as df -BG counts, with the other lanes'
# margin.
IMAGE_GB=60
vlane_engine_env "${MUSE_PORT:-}"

if [ "$ACTION" = uninstall ]; then
  step "Removing the Muse Glimmer 1.5 30B lane"
  vlane_uninstall_unit
  vlane_uninstall_clients
  slane_uninstall_runtime "$MUSE_REPO" "$MUSE_DERISKED_REPO" "$MUSE_DRAFT_REPO"
  rm -f "$CONFIG_DIR/$SLANE_START_PY"    # its own; sglang-start.sh is the Qwen lanes' too
  step "Done: the Muse Glimmer 1.5 30B lane was removed"
  exit 0
fi

render_unit(){
  local weight_filter='/^__EAGER__/d' rendered
  if [ "${WEIGHT_MODE:-default}" = eager ]; then
    # Do not keep retrying an experimental load after a memory error or a crash.
    weight_filter='s/^__EAGER__//;s/^Restart=always$/Restart=no/'
    echo "Experimental eager weight loading for $UNIT uses extra host memory at startup. The generated unit sets Restart=no." >&2
  fi
  rendered="$(sed -e "$weight_filter" -e "s|__USER__|$(id -un)|g" -e "s|__GROUP__|$(id -gn "$(id -un)")|g" -e "s|__HOME__|$HOME|g" \
      -e "s|__IMAGE__|$MUSE_IMAGE|g" -e "s|__HF_CACHE__|$HF_CACHE|g" \
      -e "s|__MODEL__|$MODEL|g" -e "s|__REV__|$MODEL_REV|g" \
      -e "s|__DRAFT_MODEL__|$DRAFT_PATH|g" -e "s|__MEMORY_FLAGS__|$MEMORY_FLAGS|g" -e "s|__PROFILE__|${PROFILE[*]}|g" \
      -e "s|__HOST_GIB__|$HOST_GIB|g" \
      -e "s|__ENGINE_BIND__|$ENGINE_BIND|g" -e "s|__PORT__|$PORT|g" \
      "$HERE/systemd/$UNIT.template")" || return 1
  if [[ ${WEIGHT_MODE:-default} == eager && -z ${MUSE_GLIMMER_LOAD:-} ]]; then
    lane_weight_reuse MUSE_GLIMMER_LOAD "$INSTALLED" <<<"$rendered" || return 1
  fi
  printf '%s\n' "$rendered" > "$1"
  if grep -q '__[A-Z][A-Z0-9_]*__' "$1"; then die "the unit template still has an unsubstituted placeholder."; fi
}

MUSE_CACHES=("$CONFIG_DIR/muse-glimmer-cache" "$CONFIG_DIR/muse-glimmer-cache/sglang")
install_service(){
  step "4/5 Service"
  RENDER="$(mktemp)"; trap 'rm -f "$RENDER"' EXIT
  render_unit "$RENDER"
  slane_service_files "${MUSE_CACHES[@]}"
  # with the two start files it mounts: a lane that serves and started before either was written runs an older one,
  # which the installer says and vlane_prove restarts for
  vlane_put_unit "$RENDER" "$CONFIG_DIR/sglang-start.sh" "$CONFIG_DIR/$SLANE_START_PY"
  echo "installed as a separate lane; switch with ./switch-model.sh $TARGET"
}
fetch_files(){
  vlane_fetch "$MODEL" "$MODEL_REV" pin
  vlane_fetch "$DRAFT_REPO" "$DRAFT_REV" pin
}

if [ "$MODE" = stage ]; then
  mkdir -p "${MUSE_CACHES[@]}"
  render_unit "$STAGE_OUT"
  slane_start_file
  exit 0
fi

step "1/5 Preflight (Muse Glimmer 1.5 30B: $MODEL @ ${MODEL_REV:0:12}, DFlash-2 @ ${DRAFT_REV:0:12})"
vlane_preflight lanes/engine-preflight.sh lanes/engine-secrets.sh lanes/ckpt-fetch.py "lanes/$SLANE_START_PY" lanes/sglang-start.sh
vlane_room "$MUSE_IMAGE" "$MODEL" "$DRAFT_REPO"
if [ "$MODE" = units ]; then
  install_service
  step "Done: the Muse Glimmer 1.5 30B lane is installed; its first Load prepares the image and checkpoint"
  exit 0
fi

step "2/5 Image (${MUSE_IMAGE:0:40}...)"
if docker image inspect "$MUSE_IMAGE" >/dev/null 2>&1; then
  echo "already here"
else
  docker pull ${C_PULL:+--quiet} "$MUSE_IMAGE" \
    || die "docker pull of $MUSE_IMAGE failed. Check connectivity, Docker Hub access, and the pinned digest."
fi
pin_tag muse-glimmer "$MUSE_IMAGE"
unpin_stale muse-glimmer "$MUSE_IMAGE" || true
if [ "$MODE" = prepare ]; then
  step "Done: the Muse Glimmer 1.5 30B lane's image is ready; its first Load fetches the checkpoint and starts it"
  exit 0
fi

step "3/5 Checkpoints ($MODEL @ ${MODEL_REV:0:12}, $DRAFT_REPO @ ${DRAFT_REV:0:12}, resumable)"
fetch_files
install_service
if [ "$SMOKE" -eq 0 ]; then step "Done (proof skipped)"; exit 0; fi

step "5/5 Proving the text and tool-call APIs"
VLANE_SERVED=muse-glimmer-1.5-30b
# its lowest level: nothing turns its reasoning off, so the reply has room for it
VLANE_KWARGS='{"reasoning_effort":"low"}'; VLANE_REPLY_TOKENS=2048
VLANE_PARSERS="the muse parsers are"; VLANE_BOOT="about 4 min 30 s at its first start, 2 to 3 after"; VLANE_WAIT_MIN=30
vlane_prove

step "Done: the Muse Glimmer 1.5 30B lane is installed and proved it serves on $ENGINE_BIND:$PORT"
echo "  switch to it : ./switch-model.sh $TARGET"
echo "  served model : muse-glimmer-1.5-30b"
