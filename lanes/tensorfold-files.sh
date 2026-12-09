#!/bin/bash
# tensorfold-files.sh <unit> <target> <view>: what a TensorFold lane's engine reads has to be there before it runs, and
# its unit asks this before the engine, as its main process (the head of its ExecStart, after the memory guard every lane
# runs), as llamacpp-files.sh is the llama.cpp lanes'.
#
# The engine reads the lane's view (tensorfold-lane.sh): a folder of links made outside the Hugging Face cache, model/
# the checkpoint and drafter/ its draft, each link to a blob of the cache. A view not there, a folder of it without its
# config.json, or a link whose blob is not there or is empty is no file. Without them TensorFold stops at its load, and
# systemd starts it again every 15 s; and docker, for a cache on a disk not mounted yet, would make the folders it mounts,
# owned by root. A cache on a disk mounted late at boot gets 90 s to come, counted in tries rather than read off the
# clock, which can jump at boot. Without them this says what is missing and what brings it back, on a line the cockpit
# reads ("preflight: <unit> lacks its files"), and exits 78, which the unit's RestartPreventExitStatus holds for its main
# process.
#
# A script of its own: engine-inputs.py leaves it out of what the engine reads (NOT_INPUTS), so a new wording of it never
# asks a serving lane to restart. TENSORFOLD_FILES_TRIES sets the tries of 3 s (30 by default, the tests' to shorten).
set -u
usage="usage: tensorfold-files.sh <unit> <target> <view>"
unit="${1:?$usage}"; target="${2:?$usage}"; view="${3:?$usage}"
tries="${TENSORFOLD_FILES_TRIES:-30}"

# The first of the view's files that is missing or empty, said on stdout; nothing when all are there.
first_missing() {
  local d f
  for d in "$view/model" "$view/drafter"; do
    [ -d "$d" ] || { echo "$d"; return; }
    [ -f "$d/config.json" ] && [ -s "$d/config.json" ] || { echo "$d/config.json"; return; }
  done
  while IFS= read -r -d '' f; do
    if [ ! -f "$f" ] || [ ! -s "$f" ]; then
      echo "$f"; return
    fi
  done < <(find "$view/model" "$view/drafter" -type l -print0 2>/dev/null)
}

missing=""
for ((t = 0; t <= tries; t++)); do
  missing="$(first_missing)"
  [ -z "$missing" ] && exit 0
  [ "$t" -lt "$tries" ] && sleep 3
done
echo "preflight: $unit lacks its files: $missing is missing or empty (a file of its checkpoint or of its draft, or its" \
     "view, made by the lane's Load), or the disk that holds the Hugging Face cache is not mounted. With that disk" \
     "mounted, Load the lane from the cockpit, or run ./switch-model.sh $target" >&2
exit 78
