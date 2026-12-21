#!/usr/bin/env bash
# Install the Mistral 5 Nano lane: mistralai/NemoChonk-Nano-95B-A7B-Preview (Mistral 5 Ecosystem
# Open-Weight License), a 95.2B mixture of experts with 6.7B active per token, vision in and text
# out, served by Mistral's own vLLM fork on the GB10's sm_121 route, on the text lanes' port behind
# the proxy and its key. Idempotent, and safe to run alone.
#
#   ./lanes/install-mistral-5-nano.sh                 first install, or update in place
#   ./lanes/install-mistral-5-nano.sh --no-smoke      skip the proof at the end
#   ./lanes/install-mistral-5-nano.sh --uninstall     remove the unit and this lane's engine image
#                                                     (the checkpoint and the base image kept, said)
#   ./lanes/install-mistral-5-nano.sh --units-only    the unit alone: no image and no checkpoint
#                                                     (install.sh, on demand)
#   ./lanes/install-mistral-5-nano.sh --prepare       its base image and its engine image, with no
#                                                     sudo: the cockpit's first Load runs it
#                                                     (./lanes/prepare-lane.sh mistral-5-nano)
#   ./lanes/install-mistral-5-nano.sh --stage FILE    the unit for the checkpoint in the cache, written
#                                                     to FILE with no sudo: switch-model.sh
#                                                     mistral-5-nano installs FILE
#
# WHY A FORK, AND WHY PATCHED. The model card's engine is Mistral's vLLM fork
# (github.com/mistral/Mistral5-NemoChonk-Preview), which supports Hopper (sm_90) and the datacenter
# Blackwells (sm_100/103) only: its MoE path is a CuTe-DSL W4A8 kernel that needs tcgen05, and the
# DGX Spark's GB10 is sm_121, which has no tcgen05 at all. The lane follows the community recipe
# tonyd2wild/Mistral5-NemoChonk-Nano-DGX-Spark (Apache-2.0, vendored at
# lanes/mistral-5-nano/, pinned by sha256): its patch sends GB10 down the Hopper route with Humming's
# SM12x kernels, lets sparse MQA run its Triton kernels, fuses the MTP draft decode into one CUDA
# graph, and adds the opt-in online INT4/MXFP8 load paths the unit's E32 env turns on. Nothing is
# compiled on the box: the fork is installed editable on the precompiled aarch64 CUDA 13.2 kernels the
# model card pins.
#
# WHY THIS IMAGE, AND WHY THE ENGINE IS BUILT INTO ONE. The fork wants torch 2.14.0 and FlashInfer
# 0.7.6.post1 with its sm121a JIT cache for aarch64; the vllm-omni nightly image the recipe names has
# exactly those, plus humming-kernels and nvidia-cutlass-dsl, so the lane takes that image by its
# digest as its base and builds the fork into it (lanes/mistral-5-nano/Dockerfile): the unit runs
# vllm serve out of the result, as every other lane's unit runs its engine out of its pinned image.
# The alternative, which this lane tried first, was to assemble the fork, its patches and a venv on the
# host and mount them at /work: it works only in the one container that made them, because git reads
# safe.directory from the system and global configs and the uid a container sees for a host checkout is
# the daemon's, and every one-shot container after the first died in setuptools-scm with "detected
# dubious ownership" (found installing on the box, 2026-12-19). Built into an image the checkout, its
# patches and the venv exist once, made by the root that reads them, and the host keeps nothing.
#
# ONE ENGINE AT A TIME. The unit says so with Conflicts=: starting it stops whichever lane serves,
# and starting another lane stops it.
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
UNIT=qwen38-mistral-5-nano.service
# where systemd reads the units, the one variable lanes.sh and vllm-lane.sh read the other units by
INSTALLED="${LANES_UNIT_DIR:-/etc/systemd/system}/$UNIT"
CONTAINER=qwen38-mistral-5-nano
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
  # The two halves of a lane installed on demand, as for the other lanes: --units-only puts in
  # what needs root (the unit, its start scripts) and nothing heavy, and --prepare pulls the
  # lane's base image and builds its engine image as the user, with no sudo, when the cockpit first
  # loads the lane. The checkpoint comes with that Load's switch, as for any Load.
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
# A 64 GB DGX Spark cannot hold this lane (boxmem.py): refused there before anything is fetched,
# and --uninstall still takes away what an older release put there.
[ "$ACTION" = uninstall ] || [ "$(box_mem_class)" != 64 ] || lane_fits mistral-5-nano || die "The Mistral 5 Nano lane needs a 128 GB DGX Spark, and this box is a 64 GB one."
# A terminal opened before the account joined the docker group: the run goes on with it (lanes.sh).
docker_session bash "$HERE/lanes/${BASH_SOURCE[0]##*/}" "$@"
# what the vLLM lanes' installers share: the engine's cache and port, the uninstall, the service,
# the preflight and the room, the fetch, the proof
# shellcheck source=lanes/vllm-lane.sh
. "$HERE/lanes/vllm-lane.sh"
VLANE=mistral-5-nano; VLANE_SHORT="Mistral 5 Nano"

# The pins, at column 0 like install.sh's: the checkpoint at its revision of 2026-12-18, the image by
# the digest of its arm64 manifest (the tag it was published under, nightly-f6e0087788a977e906200deb77e2605f5a9ca5d1,
# is named in the comment, not used: a tag is a moving name), the fork and its precompiled kernels at
# the commits the recipe's patches are made against, and the numbers this lane was measured with.
# switch-model.sh reads them here.
MISTRAL_5_NANO_REPO="mistralai/NemoChonk-Nano-95B-A7B-Preview"
MISTRAL_5_NANO_REV="8b1fcd46eae2d962c3ccdab0d1dc929990ac2a07"
MISTRAL_5_NANO_IMAGE="vllm/vllm-omni@sha256:1d7eac304a83716f29254befd22426305bc4b34cec471f865507982d070014fe"
# The share of the GPU's memory the engine takes (--gpu-memory-utilization). 0.85: between the recipe's 0.75
# and the 0.90 this lane first ran at. At 0.90 this box's boot reported a KV pool of 8,335,245 tokens (50.61 GiB)
# and its own warning said "keeping 3.32 GiB of free device memory", 0.3 GiB above the keepalive proxy's floor of
# 3.0 GiB (PROXY_MEM_FLOOR_GIB): ten agents at once, beside a parallel test run, took the box under it and the
# proxy stopped all ten (2026-12-20). The pool was not what ran short. Over 110 samples of the engine's own log (17 minutes, up to eleven
# requests running at once) its usage peaked at 7.7%, about 640,000 tokens live. A hundredth of the share is 1.22 GiB
# on this box, so 0.85 gives back about 6 GiB and leaves a pool of about 7.3M tokens (projected from the 0.90 boot:
# the first boot at 0.85 reports it), seven whole 1M windows and ten times what was seen. The share moves with
# MISTRAL_5_NANO_MEMORY_SHARE, 0.5 to 0.92, below.
MISTRAL_5_NANO_GMU="0.85"
# the checkpoint's five files, 63.32 GB (its usedStorage on the Hub, 63,324,110,958 bytes), rounded up
MISTRAL_5_NANO_GB="64"
# sixteen requests at a time, the recipe's own default (its --max-num-seqs). A ceiling and not a reservation: the
# pool is shared by what the requests actually hold, and a request holds its prompt and what it has answered,
# which was about 80,000 tokens each here (7.7% of 8.34M tokens across eight running), nowhere near a window.
# Sixteen whole windows would be 16,777,216 tokens, twice any pool this box can have (the weights take 54.63 GiB
# of its 121.7), so when enough long prompts overlap the engine queues the last of them or preempts one, and
# what this lane no longer promises is that twelve of them always fit. The checkpoint's card measured 25 tok/s
# to each of eight and 168 in all, 16 each and 220 in all at sixteen: the aggregate past eight is bought with each
# agent's own speed.
MISTRAL_5_NANO_SEQS="16"
# 1,048,576 tokens, the model's whole window and the recipe's default. It is the most one request may hold, and
# one request holding all of it fits the pool at the share above with six to spare; the recipe measured a
# 1,048,085-token prompt passing at 0.75, 810 s to its first token.
MISTRAL_5_NANO_MAXLEN="1048576"
MISTRAL_5_NANO_MAXBATCHED="8192"
# the MTP head the checkpoint ships, drafting three tokens (the recipe's default, its acceptance 2.32
# to 2.36 tokens a step, which is where its 71.5 tok/s single-user comes from)
MISTRAL_5_NANO_SPEC="3"
# the container's cap: 116 of the box's 128 GB, the engine's 0.85 of the GPU whole inside it, with the
# host's own 11 GB outside it (the recipe held 22.2 GiB of MemAvailable at its 0.75 share and 1M window)
MISTRAL_5_NANO_MEMORY_GB="116"
# the engine: Mistral's fork, the commit the vendored patches are made against, and the precompiled
# aarch64 CUDA 13.2 kernels the model card pins (its _C carries sm_120 SASS, which runs on sm_121)
MISTRAL_5_NANO_FORK_URL="https://github.com/mistral/Mistral5-NemoChonk-Preview.git"
MISTRAL_5_NANO_FORK_COMMIT="16916ca8d880553d3fa46e40715654c1b6d2f2c3"
MISTRAL_5_NANO_PRECOMPILED_COMMIT="5443de9e975463966b139b7d0432f074b3f0cfc2"
# the recipe's combined patch, +446 -27 across 11 files, and the five weight files by their sha256
MISTRAL_5_NANO_PATCH_SHA256="4bca1f46d25c94cf0184e0c9f4a4a0bf7b9225fc42ab62b6fdb65b422324dec4"
MISTRAL_5_NANO_IMAGE_GB="30"
# The engine image this lane builds from the base above (lanes/mistral-5-nano/Dockerfile): the fork,
# its sm_121 patches and the venv on the base's torch, in a layer, so the unit runs vllm serve out of it
# and the host keeps no checkout. Its tag carries the fork's commit and the patch's digest, twelve of
# each: what is inside is named by its name, and a pin that moves builds a new image rather than
# quietly reusing an old one.
MISTRAL_5_NANO_ENGINE="qwen38-mistral-5-nano-engine"
# the engine's disk: the base's 30, and the fork's venv layer, whose packages are the base's (every one
# of constraints.txt's pins is already in the image, so pip downloads only the precompiled kernels)
MISTRAL_5_NANO_ENGINE_GB="33"
MODEL="$MISTRAL_5_NANO_REPO"; MODEL_REV="$MISTRAL_5_NANO_REV"
GMU="$MISTRAL_5_NANO_GMU"; WEIGHTS_GB="$MISTRAL_5_NANO_GB"; SEQS="$MISTRAL_5_NANO_SEQS"
# what the unit runs and what the room is counted against: the engine, not the base it is built on
LOCAL_IMAGE="$MISTRAL_5_NANO_ENGINE:${MISTRAL_5_NANO_FORK_COMMIT:0:12}-${MISTRAL_5_NANO_PATCH_SHA256:0:12}"
IMAGE_GB="$MISTRAL_5_NANO_ENGINE_GB"
PATCH_DIR="$HERE/lanes/mistral-5-nano"

# The text lanes' cache and port: Mistral 5 Nano is one of them for the proxy (vllm-lane.sh).
vlane_engine_env "${MISTRAL_5_NANO_PORT:-}"

if [ "$ACTION" = uninstall ]; then
  step "Removing the Mistral 5 Nano lane"
  vlane_uninstall_unit
  vlane_uninstall_clients
  # This lane's engine image is its own build, so it goes; the base it was built from is pulled, and
  # stays, said, since building again means pulling it again (lanes.sh).
  vlane_uninstall_runtime "$MISTRAL_5_NANO_ENGINE" "$MISTRAL_5_NANO_IMAGE" "$MISTRAL_5_NANO_REPO"
  pin_untag mistral-5-nano
  # What an earlier release of this lane assembled on the host instead of building it into the image:
  # the fork's checkout and the venv on the image's torch (found installing on the box, 2026-12-19).
  # Nothing else reads that folder, and the unit runs the engine image now.
  if [ -d "$CONFIG_DIR/mistral-5-nano-work" ]; then
    rm -rf "$CONFIG_DIR/mistral-5-nano-work"
    echo "removed $CONFIG_DIR/mistral-5-nano-work (what an earlier release built the engine in)"
  fi
  exit 0
fi

# The engine image: the base, with Mistral's fork, its sm_121 patches and a venv on the base's own
# torch built into it (lanes/mistral-5-nano/Dockerfile says why each line of that file is there).
# Idempotent by name: the tag carries the fork's commit and the patch's digest, so a tag that is
# already on the box is that engine already built, and a pin that moves names a tag that is not.
mistral_nano_engine(){
  local patch="$PATCH_DIR/all_patches.diff" dockerfile="$PATCH_DIR/Dockerfile" sum
  [ -f "$patch" ] || die "$patch is missing (the lane's patches, vendored from tonyd2wild/Mistral5-NemoChonk-Nano-DGX-Spark)."
  [ -f "$dockerfile" ] || die "$dockerfile is missing (the recipe of the lane's engine image)."
  # A patch changed without its pin is a patch nobody reviewed: refused before anything is fetched or
  # built, so what lands in the image is what the pins above name.
  sum="$(sha256sum "$patch" | awk '{print $1}')"
  [ "$sum" = "$MISTRAL_5_NANO_PATCH_SHA256" ] \
    || die "lanes/mistral-5-nano/all_patches.diff hashes to $sum, not the pinned $MISTRAL_5_NANO_PATCH_SHA256: the patch was changed without its pin. Nothing was fetched."
  if docker image inspect "$LOCAL_IMAGE" >/dev/null 2>&1; then
    echo "already built: $LOCAL_IMAGE"
    return 0
  fi
  docker image inspect "$MISTRAL_5_NANO_IMAGE" >/dev/null 2>&1 \
    || die "$MISTRAL_5_NANO_IMAGE is not on this box: the engine is built on it, and step 2/6 is what pulls it."
  # The build clones the fork and downloads the precompiled kernels of the pinned commit: no compiling,
  # and nothing of it left on the host but the image.
  docker build ${C_PULL:+--quiet} -t "$LOCAL_IMAGE" \
    --build-arg BASE="$MISTRAL_5_NANO_IMAGE" \
    --build-arg FORK_URL="$MISTRAL_5_NANO_FORK_URL" \
    --build-arg FORK_COMMIT="$MISTRAL_5_NANO_FORK_COMMIT" \
    --build-arg PRECOMPILED_COMMIT="$MISTRAL_5_NANO_PRECOMPILED_COMMIT" \
    -f "$dockerfile" "$PATCH_DIR" \
    || die "the engine image $LOCAL_IMAGE did not build. Causes: no internet (the build clones $MISTRAL_5_NANO_FORK_URL and downloads the precompiled kernels at $MISTRAL_5_NANO_PRECOMPILED_COMMIT), the base image is not the one those pins expect, or a pinned commit is gone upstream. Its own output is above."
  # An engine rebuilt from new pins leaves the old tag behind: what no installed unit names goes (lanes.sh).
  lane_prune_images "$MISTRAL_5_NANO_ENGINE" "$LOCAL_IMAGE"
  echo "built $LOCAL_IMAGE"
}

# The checkpoint's five files, whole and to their hashes: the fetch brings them (vlane_fetch, which
# checks the index), and this is the second look, the one the recipe takes with sha256sum -c. A file
# that hashes differently is deleted and the fetch asked to bring it again, once.
mistral_nano_weights(){
  local dir="$HF_CACHE/hub/models--${MODEL//\//--}/blobs" listed want got tries=0
  while :; do
    listed=1
    while read -r want name; do
      [ -n "$name" ] || continue
      got="$( { find "$HF_CACHE/hub/models--${MODEL//\//--}/snapshots/$MODEL_REV" -maxdepth 1 -type l -name "$name" -printf '%l\n' 2>/dev/null || true; } | head -1)"
      [ -n "$got" ] || { listed=; break; }
      got="$dir/$(basename "${got#../../blobs/}")"
      [ "$(sha256sum "$got" | awk '{print $1}')" = "$want" ] || { rm -f "$got"; listed=; break; }
    done < "$PATCH_DIR/weights.sha256"
    [ -n "$listed" ] && break
    [ "$tries" -lt 1 ] || die "a weight file of $MODEL does not hash to the pinned sha256 (lanes/mistral-5-nano/weights.sha256): the fetch brought it broken twice. Check the disk it landed on."
    tries=$((tries + 1))
    echo "a weight file did not hash to its pin: fetching it again"
    vlane_fetch "$MODEL" "$MODEL_REV"
  done
  echo "its five weight files hash to their pins"
}

# The share of the GPU's memory the engine takes, the same path the Qwen3.8 Flash-Next FP4-Local lane
# has (install-flash-local.sh says why each of these lines is there): MISTRAL_5_NANO_MEMORY_SHARE when
# this run's shell gives one, else the one the installed unit already names, else the pin above. Past
# the weights a share is KV cache, and what this lane asks of the pool is what its requests hold, not a
# window each (MISTRAL_5_NANO_SEQS above): 0.85 leaves it about 7.3M tokens, and 0.92 is the ceiling because
# the GPU's memory is the machine's, which keeps what the engine does not take (and the keepalive proxy's floor
# is 3.0 GiB of it). Four decimals, the last of them worth 120 MiB, about 6K tokens of a window. NOTE: the
# installed unit's share outranks the pin above, so a box that ran at 0.90 keeps it until this run is given
# MISTRAL_5_NANO_MEMORY_SHARE.
INSTALLED_SHARE="$( { grep -o -- '--gpu-memory-utilization [0-9.]*' "${INSTALLED:-/nonexistent}" 2>/dev/null || true; } | head -1 | awk '{print $2}' )"
case "${MISTRAL_5_NANO_MEMORY_SHARE:-}" in
  "") GMU="${INSTALLED_SHARE:-$GMU}" ;;
  *) case "$MISTRAL_5_NANO_MEMORY_SHARE" in
       0.[0-9]|0.[0-9][0-9]|0.[0-9][0-9][0-9]|0.[0-9][0-9][0-9][0-9]) ;;
       *) die "MISTRAL_5_NANO_MEMORY_SHARE takes a share of the GPU's memory from 0.5 to 0.92 with one to four decimals (this lane's is 0.85), got: $MISTRAL_5_NANO_MEMORY_SHARE" ;;
     esac
     awk -v x="$MISTRAL_5_NANO_MEMORY_SHARE" 'BEGIN { exit !(x + 0 >= 0.5 && x + 0 <= 0.92) }' \
       || die "MISTRAL_5_NANO_MEMORY_SHARE takes a share of the GPU's memory from 0.5 to 0.92 with one to four decimals (this lane's is 0.85), got: $MISTRAL_5_NANO_MEMORY_SHARE"
     GMU="$MISTRAL_5_NANO_MEMORY_SHARE" ;;
esac
# PyTorch's collection follows the share, 0.04 of the GPU under it over the ceiling of 0.95, so it never
# collects inside a CUDA graph capture (docs/flash-local-lane.md).
GC_THRESHOLD="$(awk -v s="$GMU" 'BEGIN { printf "%.4f", (s - 0.04) / 0.95 }' | sed -E -e 's/0+$//' -e 's/\.$//')"

# The unit, rendered for this box: written to $1.
render_unit(){
  sed -e "s|__USER__|$(id -un)|g" -e "s|__GROUP__|$(id -gn "$(id -un)")|g" -e "s|__HOME__|$HOME|g" \
      -e "s|__IMAGE__|$LOCAL_IMAGE|g" -e "s|__MODEL__|$MODEL|g" -e "s|__REV__|$MODEL_REV|g" \
      -e "s|__GMU__|$GMU|g" -e "s|__GC_THRESHOLD__|$GC_THRESHOLD|g" \
      -e "s|__SEQS__|$SEQS|g" -e "s|__MAXLEN__|$MISTRAL_5_NANO_MAXLEN|g" \
      -e "s|__MAXBATCHED__|$MISTRAL_5_NANO_MAXBATCHED|g" -e "s|__SPEC_TOKENS__|$MISTRAL_5_NANO_SPEC|g" \
      -e "s|__MEMORY__|$MISTRAL_5_NANO_MEMORY_GB|g" \
      -e "s|__CACHE_DIR__|$CONFIG_DIR/mistral-5-nano-cache|g" \
      -e "s|__HF_CACHE__|$HF_CACHE|g" -e "s|__ENGINE_BIND__|127.0.0.1|g" -e "s|__PORT__|$PORT|g" \
      "$HERE/systemd/$UNIT.template" > "$1"
}

# This lane's own folders: vLLM's compile cache and its AOT artifacts, FlashInfer's, Triton's,
# torch.compile's and the CUDA JIT's, all made at the first boot and kept so that a boot after the first
# computes nothing again (the recipe keeps them under /work/cache; here they are the lane's own folder,
# mounted, and the unit names them with TORCHINDUCTOR_CACHE_DIR and CUDA_CACHE_PATH, which vLLM and CUDA
# would otherwise write into the container's filesystem, lost at every stop). Made here as this user, so
# that docker does not make them as root when it mounts them.
CACHES=("$CONFIG_DIR/mistral-5-nano-cache/vllm" "$CONFIG_DIR/mistral-5-nano-cache/flashinfer"
        "$CONFIG_DIR/mistral-5-nano-cache/triton" "$CONFIG_DIR/mistral-5-nano-cache/inductor"
        "$CONFIG_DIR/mistral-5-nano-cache/nv")

# Step 5, the one part that needs root: the unit and its start scripts. A function, since a lane
# installed on demand (--units-only) takes it straight after the preflight.
install_service(){
  step "5/6 Service"
  vlane_service_files "${CACHES[@]}"
  RENDER="$(mktemp)"; trap 'rm -f "$RENDER"' EXIT
  render_unit "$RENDER"
  # with what decides the engine besides the unit: the image is built from the patch and the pins, so
  # a lane started before they changed serves the old engine (vllm-lane.sh)
  vlane_put_unit "$RENDER" "$PATCH_DIR/all_patches.diff" "$PATCH_DIR/weights.sha256" \
    "$PATCH_DIR/constraints.txt" "$PATCH_DIR/Dockerfile"
  echo "installed as a lane of its own. Switch to it like any lane:"
  echo "  the cockpit: Load on Mistral 5 Nano in the Lanes view"
  echo "  a terminal : ./switch-model.sh mistral-5-nano, then the commands it prints"
}

# --stage: the unit for the checkpoint in the cache, for switch-model.sh, with no sudo. This lane's
# own folders only, as the other lanes' switches touch nothing but their unit: the start scripts
# every lane runs (vlane_service_files) are ./install.sh's to put in.
if [ "$MODE" = stage ]; then
  mkdir -p "${CACHES[@]}"
  render_unit "$STAGE_OUT"
  grep -q '__[A-Z][A-Z0-9_]*__' "$STAGE_OUT" && die "the unit template still holds an unsubstituted placeholder"
  exit 0
fi

step "1/6 Preflight (Mistral 5 Nano: $MODEL @ ${MODEL_REV:0:12})"
vlane_preflight lanes/engine-preflight.sh lanes/engine-secrets.sh lanes/ckpt-fetch.py \
  lanes/mistral-5-nano/all_patches.diff lanes/mistral-5-nano/weights.sha256 \
  lanes/mistral-5-nano/constraints.txt lanes/mistral-5-nano/Dockerfile
vlane_room "$MISTRAL_5_NANO_IMAGE" "$MODEL"
if [ "$MODE" = units ]; then
  echo "OK: $(uname -m), key present; the image and the checkpoint come with the lane's first Load"
  install_service
  step "Done: the Mistral 5 Nano lane is installed; its first Load prepares it"
  echo "  the cockpit: Load on Mistral 5 Nano in the Lanes view pulls the base image (about $MISTRAL_5_NANO_IMAGE_GB GB),"
  echo "               builds the engine on it (about $IMAGE_GB GB all together), fetches its checkpoint"
  echo "               (about $WEIGHTS_GB GB), then starts it"
  echo "  a terminal : ./lanes/install-mistral-5-nano.sh --prepare, then ./switch-model.sh mistral-5-nano"
  exit 0
fi

step "2/6 Base image (${MISTRAL_5_NANO_IMAGE:0:40}...)"
if docker image inspect "$MISTRAL_5_NANO_IMAGE" >/dev/null 2>&1; then
  echo "already here"
else
  docker pull ${C_PULL:+--quiet} "$MISTRAL_5_NANO_IMAGE" \
    || die "docker pull of $MISTRAL_5_NANO_IMAGE failed. Causes: no internet, a Docker Hub rate limit (retry in a few minutes, or docker login), or the digest removed upstream."
fi
pin_tag mistral-5-nano "$MISTRAL_5_NANO_IMAGE"
unpin_stale mistral-5-nano "$MISTRAL_5_NANO_IMAGE" || true

step "3/6 Engine image ($LOCAL_IMAGE: the fork at ${MISTRAL_5_NANO_FORK_COMMIT:0:12}, its sm_121 patches, a venv on the base's torch)"
mistral_nano_engine

if [ "$MODE" = prepare ]; then
  step "Done: the Mistral 5 Nano lane's engine image is ready; its Load fetches the checkpoint and starts it"
  exit 0
fi

step "4/6 Checkpoint ($MODEL @ ${MODEL_REV:0:12}, resumable)"
vlane_fetch "$MODEL" "$MODEL_REV"
mistral_nano_weights

install_service

if [ "$SMOKE" -eq 0 ]; then step "Done (proof skipped)"; exit 0; fi

step "6/6 Proving it serves (a reply and a tool call, then the box goes back to the lane it was serving)"
VLANE_SERVED=mistral-5-nano; VLANE_KWARGS='{"reasoning_effort":"low"}'
VLANE_PARSERS="the mistral parser is"; VLANE_BOOT="about 3.5 min"; VLANE_WAIT_MIN=40
vlane_prove

step "Done: the Mistral 5 Nano lane is installed and proved it serves on $ENGINE_BIND:$PORT"
echo "  switch to it : Load on Mistral 5 Nano in the cockpit, or ./switch-model.sh mistral-5-nano"
echo "  clients      : the proxy on :30001 with the box's key, model mistral-5-nano (OpenAI and Anthropic APIs)"
