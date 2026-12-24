# shellcheck shell=bash
# sglang-lane.sh: what an SGLang lane installed by an installer of its own shares (install-lfm25.sh, the first, and
# install-inkling.sh; install.sh installs the 27B and flash lanes itself, on the same engine). Sourced after lanes.sh,
# never run. Each installer keeps what is its own (its pins, its unit's placeholders, its words) and names itself
# first, as a vLLM lane's does:
#
#   VLANE        the lane (lfm25, inkling): its opencode provider, the record of the text lane it took the boot from
#                (lanes.sh), its --no-<lane>, its cache folder
#   VLANE_SHORT  the lane in a sentence, by its official name (Liquid AI LFM2.5 24B-A2B, Inkling 2 Mini)
#   UNIT, INSTALLED, CONTAINER, CONFIG_DIR, HERE, LOCAL_IMAGE (the image, by its digest); and, for each part
#                below, what it says it reads.
#
# What vllm-lane.sh holds that is no vLLM's (the engine's cache, port and bind, the uninstall of the unit and of the
# clients' entries, the preflight, the room, the fetch of a checkpoint in the lane's image, the proof, and the way a
# rendered unit is put in place) is every text lane's on an engine of its own: it is sourced from there, not copied,
# as the llama.cpp lanes' llamacpp-lane.sh does. What is the SGLang lanes' own is here: the key by the file SGLang
# merges in memory (engine-secrets.sh, as the 27B lane's unit reads it), no key middleware, and the engine's
# uninstall, which takes the lane's image tag and leaves the image (the 27B lane's for the LFM2.5 lane, kept by its
# own tag; the Inkling 2 Mini lane's own, which a docker image prune then reclaims).

# shellcheck source=lanes/vllm-lane.sh
. "$HERE/lanes/vllm-lane.sh"

# ── The service: the one part that needs root ────────────────────────────────────────────────
# The start scripts the unit runs before every start: the memory guard every lane runs, and the key's yaml written
# again from the api-key file (engine-secrets.sh); and the lane's caches, made here as this user so that docker does
# not make them as root when it mounts them. No key middleware: SGLang asks the key itself (--config).
slane_service_files(){  # $1... the lane's cache folders
  mkdir -p "$CONFIG_DIR" "$@"
  cmp -s "$HERE/lanes/engine-preflight.sh" "$CONFIG_DIR/engine-preflight.sh" \
    || install -m 755 "$HERE/lanes/engine-preflight.sh" "$CONFIG_DIR/engine-preflight.sh"
  # the head of the unit's ExecStart (v1.70.2), which the unit names too
  cmp -s "$HERE/lanes/lane-head.sh" "$CONFIG_DIR/lane-head.sh" \
    || install -m 755 "$HERE/lanes/lane-head.sh" "$CONFIG_DIR/lane-head.sh"
  cmp -s "$HERE/lanes/engine-secrets.sh" "$CONFIG_DIR/engine-secrets.sh" \
    || install -m 755 "$HERE/lanes/engine-secrets.sh" "$CONFIG_DIR/engine-secrets.sh"
  slane_start_file
  # the yaml the unit mounts, written now: --mount refuses a source that is not there, and the unit writes it
  # again before every start
  bash "$CONFIG_DIR/engine-secrets.sh" "$CONFIG_DIR" \
    || die "the key's yaml could not be written from $CONFIG_DIR/api-key (the line above says why)"
}

# The repository's fixes to the image's code that the Qwen SGLang lanes' containers make as they start
# (lanes/sglang-start.sh, which the image's own entrypoint sources from /opt/nvidia/entrypoint.d, and sglang-start.py,
# which that runs from /opt/alzeo). In place before any unit that names them, a Load's staging included
# (install-qwen4-35b.sh --stage): a clone that moved ahead of its last install renders a unit that mounts them, and
# docker refuses a --mount whose source is not there. Written whole (a .new, then mv): install empties its target first,
# and a disk full then would leave a file cut short. A lane whose fixes are its own names their file first
# (SLANE_START_PY: sglang-start-muse.py), which its unit mounts in the place of sglang-start.py.
slane_start_file(){
  local f
  mkdir -p "$CONFIG_DIR"
  for f in sglang-start.sh "${SLANE_START_PY:-sglang-start.py}"; do
    cmp -s "$HERE/lanes/$f" "$CONFIG_DIR/$f" && continue
    install -m 755 "$HERE/lanes/$f" "$CONFIG_DIR/$f.new" && mv -f "$CONFIG_DIR/$f.new" "$CONFIG_DIR/$f" \
      || { rm -f "$CONFIG_DIR/$f.new"; die "could not write $CONFIG_DIR/$f (is that disk full?): the one in place is kept"; }
  done
}

# ── --uninstall ──────────────────────────────────────────────────────────────────────────────
# Its container, its image's local tag and its own caches; the checkpoints stay, said. An image another lane's tag
# names stays (the LFM2.5 lane runs the 27B lane's), as pin_untag says (lanes.sh). The key's yaml stays: the 27B lane's
# unit writes and reads the same file.
slane_uninstall_runtime(){  # $1... the checkpoints' repos
  local r d
  docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
  pin_untag "$VLANE"
  # SGLang writes its caches as root inside the container: what the user cannot remove, sudo does
  rm -rf "$CONFIG_DIR/$VLANE-cache" 2>/dev/null || sudo rm -rf --one-file-system "$CONFIG_DIR/$VLANE-cache"
  for r in "$@"; do
    d="$HF_CACHE/hub/models--${r//\//--}"
    [ -d "$d" ] && echo "checkpoint kept, delete it yourself for the space: rm -rf $d"
  done
  return 0
}
