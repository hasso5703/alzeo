# shellcheck shell=bash
# lanes.sh: what switch-model.sh and the installers share about the lanes. Sourced, never run;
# it needs CONFIG_DIR, and reads LANES_UNIT_DIR (the units' directory, /etc/systemd/system).
#
# The text lane the box comes back to. A switch to a side lane (image, video, Kolibri) disables
# the text lane's unit, so enablement cannot say which text lane was in use: it is written down
# here, in text-lane, the text unit the box had at boot last (the 27B's, the flash's, the Qwen4
# lane's or Bolt's). Beside it, text-lane-before names the text lane noted before that one, of
# any engine, and text-lane-sglang the 27B or the flash noted last, the SGLang lane install.sh
# updates: a lane noted that is gone or cannot start gives the boot back to the one before it,
# then to that SGLang lane (text_lane_back; code reviews of v1.63.4). Until v1.29 each side lane
# kept a link to the lane it took the boot from, written by every switch, read by install.sh's six
# lines and by three uninstalls, each its own way: a round trip between side lanes made two links
# name each other, a side lane removed left another's link naming a unit that was gone, and a new
# lane meant editing all of it (found in review, 2026-10-14). With one record and the lane before
# it there is no chain of links to follow, and no loop to close.
LANES_UNIT_DIR="${LANES_UNIT_DIR:-/etc/systemd/system}"

# Who a checkpoint fetch runs as in its container: this user's ids, so that what it writes in the Hugging Face cache is
# this user's. Under rootless Docker those ids inside a container are a subordinate id of the host, which cannot write
# this user's cache, and root inside is this user: a rootless daemon (docker info names "name=rootless" among its
# security options) gets 0:0. A probe that fails, or a daemon it does not know, keeps this user's ids, as before
# (pull request #84). Every docker run of a fetch takes its --user here (tests/test_rootless_ckpt_fetch_user.py).
ckpt_fetch_user(){
  local opts
  opts="$(docker info --format '{{json .SecurityOptions}}' 2>/dev/null)" || opts=""
  case "$opts" in
    *'"name=rootless"'*) echo 0:0 ;;
    *) echo "$(id -u):$(id -g)" ;;
  esac
}

# Through a company proxy (http_proxy, and no no_proxy), curl sent each local probe there, the box's key in its
# Authorization header, and took the proxy's page for the engine's answer (found 2026-11-30): this box's own addresses
# never go through one, for every script that sources this one.
if [ -n "${http_proxy:-}${HTTP_PROXY:-}${https_proxy:-}${HTTPS_PROXY:-}${all_proxy:-}${ALL_PROXY:-}" ]; then
  for _v in no_proxy NO_PROXY; do
    case ",${!_v:-}," in *,127.0.0.1,*|",*,") ;; *) export "$_v=127.0.0.1,localhost${!_v:+,${!_v}}" ;; esac
  done
  unset _v
fi

# The box's memory class and the lanes that fit it, from boxmem.py beside this file: 128, or 64 for
# the 64 GB DGX Spark NVIDIA's partners ship from 2026-10-23, which gets only the lanes that fit it.
_lanes_dir(){ case "${BASH_SOURCE[0]}" in */*) echo "${BASH_SOURCE[0]%/*}" ;; *) echo . ;; esac; }
# QWEN38_MEMORY_CLASS forces the class (the tests, the 64 GB proofs on a 128 GB box): anything but
# 64 or 128 is refused here, by its name, for every script that sources this one. install.sh read a
# typo as no class and stopped at step 1 on a box it then said needed 64 or 128 GB, while the lane
# installers and the switch went on as on a 128 GB box (found in review, 2026-10-23).
case "${QWEN38_MEMORY_CLASS:-}" in
  ""|64|128) ;;
  *) echo "ERROR: QWEN38_MEMORY_CLASS=$QWEN38_MEMORY_CLASS is not a memory class: 64 or 128, or unset to read the box's own." >&2
     exit 1 ;;
esac
box_mem_class(){ python3 -I "$(_lanes_dir)/boxmem.py" class; }   # 128, 64 or none
fitting_lanes(){ python3 -I "$(_lanes_dir)/boxmem.py" fitting ${MEM_CLASS:+--class "$MEM_CLASS"}; }   # the lanes that fit
# $1 a lane, by install.sh's name; the class install.sh read (MEM_CLASS) when it has one
lane_fits(){ python3 -I "$(_lanes_dir)/boxmem.py" fits "$1" ${MEM_CLASS:+--class "$MEM_CLASS"}; }
target_fits(){ python3 -I "$(_lanes_dir)/boxmem.py" fits-target "$1" ${MEM_CLASS:+--class "$MEM_CLASS"}; }   # $1 a target

# The text lanes a side lane takes the boot from and gives it back to: SGLang's 27B and flash, the Qwen4 35B-A3B lane,
# which a new 128 GB box serves from its first install since v1.63.0, and Nemotron 3.5 Bolt, which a new 64 GB box serves
# (v1.40.0) and any box may boot once it is loaded. Without the Qwen4 lane, a box that loaded Kolibri over it and
# uninstalled Kolibri got no lane at boot and an opencode pointed at a 27B it never downloaded (code review of v1.63.1);
# without Bolt, a 64 GB box that loaded the image lane over it got the 27B back at that lane's uninstall (v1.63.4). In
# this order, the fallback when nothing noted can start (text_lane_back).
TEXT_LANE_UNITS="qwen38-sglang.service qwen38-flash.service qwen38-qwen4-35b.service qwen38-nemotron.service"
text_lane_note(){  # $1 unit: the box's text lane is this one; anything but a text lane's unit is ignored
  local cur
  case "$1" in qwen38-sglang.service|qwen38-flash.service|qwen38-qwen4-35b.service|qwen38-nemotron.service) ;; *) return 0 ;; esac
  mkdir -p "$CONFIG_DIR"; cur="$(cat "$CONFIG_DIR/text-lane" 2>/dev/null || true)"
  case "$cur" in
    qwen38-sglang.service|qwen38-flash.service|qwen38-qwen4-35b.service|qwen38-nemotron.service)
      # the one noted until now, of any engine, is the one before (text_lane_back): kept as an SGLang lane alone, the Qwen4
      # lane Bolt was loaded over was lost, and Bolt's uninstall gave the 27B the boot (second code review of v1.63.4)
      [ "$cur" = "$1" ] || printf '%s\n' "$cur" > "$CONFIG_DIR/text-lane-before"
      # the box's SGLang lane, the 27B or the flash noted last (text_lane_sglang): install.sh updates it, and took any
      # other record for the 27B, a flash box loaded with Bolt then a side lane (code review of v1.63.4)
      case "$cur" in qwen38-sglang.service|qwen38-flash.service) printf '%s\n' "$cur" > "$CONFIG_DIR/text-lane-sglang" ;; esac ;;
  esac
  case "$1" in qwen38-sglang.service|qwen38-flash.service) printf '%s\n' "$1" > "$CONFIG_DIR/text-lane-sglang" ;; esac
  printf '%s\n' "$1" > "$CONFIG_DIR/text-lane"
}

text_lane_sglang(){  # the box's SGLang text lane, the 27B or the flash: the record's, or the one it named before a text
                     # lane of another engine (the Qwen4 lane, Bolt) was noted over it; else nothing
  local u
  u="$(text_lane_last)"
  case "$u" in
    qwen38-sglang.service|qwen38-flash.service) echo "$u"; return 0 ;;
    qwen38-qwen4-35b.service|qwen38-nemotron.service) ;;
    # no record: nothing, as install.sh read it before. A file an earlier life of the box left is no record: read
    # alone it made a reinstall cut before its 27B unit a flash box, which fetched 152 GB (code review of v1.63.4)
    *) return 0 ;;
  esac
  # a record of v1.63.2 or v1.63.3 noted the Qwen4 lane with no file beside it: nothing, and install.sh takes the 27B as
  # v1.63.3 did. installed.json's lane is no answer: install.sh writes it and a switch does not, so a 27B loaded from the
  # cockpit on a box installed as flash read as the flash (second code review of v1.63.4)
  u="$(cat "$CONFIG_DIR/text-lane-sglang" 2>/dev/null || true)"
  case "$u" in qwen38-sglang.service|qwen38-flash.service) echo "$u" ;; esac
  return 0
}

text_lane_before(){  # the text lane noted before the one the record names, of any engine; nothing with no record
  local u
  [ -n "$(text_lane_last)" ] || return 0
  u="$(cat "$CONFIG_DIR/text-lane-before" 2>/dev/null || true)"
  case "$u" in qwen38-sglang.service|qwen38-flash.service|qwen38-qwen4-35b.service|qwen38-nemotron.service) echo "$u" ;; esac
  return 0
}

text_lane_last(){  # [$1 the side lane at boot] [$2 a file]: the text lane noted, else the one the links of v1.29 lead to
  # With $2, the record is not read, and only the links newer than that file are followed: the
  # record knows better than a link written before it (text_lane_migrate's second reading).
  local noted cur side ref="${2:-}"
  if [ -z "$ref" ]; then
    noted="$(cat "$CONFIG_DIR/text-lane" 2>/dev/null || true)"
    case "$noted" in
      qwen38-sglang.service|qwen38-flash.service|qwen38-qwen4-35b.service|qwen38-nemotron.service) echo "$noted"; return 0 ;;
    esac
  fi
  # A box switched before v1.30 has only the links: they are followed from the side lane at boot
  # first (the others may be older than its switch), at most once through each side lane.
  for side in ${1:+"$1"} image video kolibri; do
    cur="qwen38-$side.service"
    for _ in 1 2 3 4; do               # its own link, then each other side lane's once
      case "$cur" in
        qwen38-sglang.service|qwen38-flash.service) echo "$cur"; return 0 ;;
        qwen38-image.service|qwen38-video.service|qwen38-kolibri.service)
          cur="${cur#qwen38-}"; cur="$CONFIG_DIR/lane-before-${cur%.service}"
          if [ -n "$ref" ] && ! [ "$cur" -nt "$ref" ]; then break; fi
          cur="$(cat "$cur" 2>/dev/null || true)" ;;
        *) break ;;
      esac
    done
  done
  return 0
}

text_lane_migrate(){  # once, on a box switched before v1.30: what its links say becomes the record
  local u="" side t f was="" ref=""
  if [ -s "$CONFIG_DIR/text-lane" ]; then
    # A link newer than the record was written after it by a version before v1.30 (the box
    # went back to one): it says what that version saw, so the links newer than the record are
    # read again, and the record answers where they lead to an older one (found in review,
    # 2026-10-14). v1.30 writes no link.
    for f in "$CONFIG_DIR/lane-before-image" "$CONFIG_DIR/lane-before-video" "$CONFIG_DIR/lane-before-kolibri"; do
      if [ -e "$f" ] && [ "$f" -nt "$CONFIG_DIR/text-lane" ]; then was="$(cat "$CONFIG_DIR/text-lane")"; fi
    done
    [ -n "$was" ] || return 0
    ref="$CONFIG_DIR/text-lane"
  fi
  # a text lane at boot is the text lane; else the links, from the side lane at boot first
  for t in qwen38-sglang.service qwen38-flash.service; do
    systemctl is-enabled --quiet "$t" 2>/dev/null && { u="$t"; break; }
  done
  if [ -z "$u" ]; then
    for side in image video kolibri; do
      if systemctl is-enabled --quiet "qwen38-$side.service" 2>/dev/null; then u="$(text_lane_last "$side" "$ref")"; break; fi
    done
  fi
  [ -n "$u" ] || u="$(text_lane_last "" "$ref")"
  [ -n "$u" ] || u="$was"              # links that lead nowhere new: the record stays what it said
  [ -z "$u" ] || text_lane_note "$u"
  return 0
}

text_lane_back(){  # [$1 the side lane at boot]: the text unit to give the boot back to, or nothing
  local u b
  u="$(text_lane_last "${1:-}")"
  if [ -n "$u" ] && [ -f "$LANES_UNIT_DIR/$u" ] && text_unit_ready "$u"; then echo "$u"; return 0; fi
  # the one noted is gone or cannot start: the one noted before it, of any engine (Bolt over the Qwen4 lane, then a side
  # lane, then Bolt uninstalled: second code review of v1.63.4), then the box's SGLang lane, the 27B or the flash noted
  # last (Bolt loaded again over a side lane, then uninstalled, gave a flash box to the 27B: code review of v1.63.4)
  for b in "$(text_lane_before)" "$(text_lane_sglang)"; do
    if [ -n "$b" ] && [ "$b" != "$u" ] && [ -f "$LANES_UNIT_DIR/$b" ] && text_unit_ready "$b"; then echo "$b"; return 0; fi
  done
  # or nothing was noted: whichever text lane is installed and can start, the 27B first, then the flash, then the Qwen4
  # 35B-A3B lane, then Bolt
  for u in $TEXT_LANE_UNITS; do
    [ -f "$LANES_UNIT_DIR/$u" ] && text_unit_ready "$u" && { echo "$u"; return 0; }
  done
  return 0
}
# The text unit the box comes back to, whether it can start or not: the one noted, else one installed,
# the 27B first (text_lane_back before v1.37.7). What opencode's default follows when no text lane can
# start (vllm-lane.sh): a lane the box has, not the 27B on a box without one (found in review, 2026-10-21).
text_lane_home(){  # [$1 the side lane at boot]
  local u b
  u="$(text_lane_last "${1:-}")"
  if [ -n "$u" ] && [ -f "$LANES_UNIT_DIR/$u" ]; then echo "$u"; return 0; fi
  for b in "$(text_lane_before)" "$(text_lane_sglang)"; do
    if [ -n "$b" ] && [ -f "$LANES_UNIT_DIR/$b" ]; then echo "$b"; return 0; fi
  done
  for u in $TEXT_LANE_UNITS; do
    [ -f "$LANES_UNIT_DIR/$u" ] && { echo "$u"; return 0; }
  done
  return 0
}
# A text lane given the boot has to start: its image and its checkpoint on the box. A lane installed
# on demand and never loaded has neither, and a lane left out beside a side lane at boot gets its
# units at the release's pins and none of its downloads (issue #57): given the boot, it pulled its
# image at boot, or started again every 15 s with no checkpoint (found in review, 2026-10-21).
text_unit_ready(){  # $1 a text unit
  case "$1" in
    qwen38-flash.service) text_lane_prepared flash ;;
    qwen38-sglang.service) text_lane_prepared 27b ;;
    qwen38-qwen4-35b.service) text_lane_prepared qwen4-35b ;;
    qwen38-nemotron.service) bolt_ready ;;
    *) return 1 ;;
  esac
}

# The uninstall of a side lane at boot gives the boot back (text_lane_back) and says so, "as it was
# before" only of the lane it noted; with none that can start it enables none and says how to get one.
# Each uninstall had its own copy, which said "as it was before" of any lane, and with none advised
# `systemctl enable --now qwen38-sglang.service`, a lane that may not be there or may not start
# (found in review, 2026-10-21).
text_lane_give_back(){  # $1 the side lane (text_lane_back's argument), $2 that lane in words
  local back noted
  back="$(text_lane_back "$1")"; noted="$(text_lane_last "$1")"
  # the record names the lane removed itself (Bolt loaded again over a side lane): the lane before it is the one noted
  # before, else the box's SGLang lane, not Bolt "before Bolt" (code reviews of v1.63.4)
  if [ "$noted" = "qwen38-$1.service" ]; then
    noted="$(text_lane_before)"
    [ -n "$noted" ] && [ "$noted" != "qwen38-$1.service" ] || noted="$(text_lane_sglang)"
  fi
  if [ -z "$back" ]; then
    local how="./install.sh installs one"
    case "$(text_lane_home "$1")" in
      qwen38-sglang.service) how="./lanes/prepare-lane.sh 27b stock, then ./switch-model.sh stock" ;;
      qwen38-flash.service) how="./lanes/prepare-lane.sh flash flash, then ./switch-model.sh flash" ;;
      qwen38-qwen4-35b.service) how="./lanes/prepare-lane.sh qwen4-35b, then ./switch-model.sh qwen4-35b" ;;
      qwen38-nemotron.service) how="./lanes/prepare-lane.sh nemotron, then ./switch-model.sh nemotron" ;;
    esac
    echo "NOTE: no engine is enabled at boot any more: no text lane on this box can start (its image and its checkpoint)."
    echo "      Load one from the cockpit's Lanes view, or: $how"
    return 0
  fi
  sudo systemctl enable "$back"
  if [ "$back" = "$noted" ]; then
    echo "$back is enabled at boot again, as it was before $2; start it now with: sudo systemctl start $back   (or the cockpit)"
  else
    echo "$back is enabled at boot, a text lane that can start${noted:+ (the one before $2, $noted, cannot: it is gone, or its image or its checkpoint is not on the box)}; start it now with: sudo systemctl start $back   (or the cockpit)"
  fi
}

# The other text lane, installed beside the lane that serves, is on demand too: an update builds
# it whole only when it is installed as its launcher (flash) or unit (27B) names it, the image
# it runs on the box, the draft vocabulary the flash launcher waits for when it waits for one,
# the 27B's DFlash2 draft, and the checkpoint it serves whole in the cache it mounts (every box
# installed before this is). An update builds a lane whole on that target: the image alone read
# as prepared, and a first Load of flash-nvda stopped after its pull was finished on the default;
# with the vocabulary, a Load stopped before its switch (the page closed, then an update) still
# was, a checkpoint of 135 GB nobody chose, and a 27B Load of fp8 stopped in its download was
# finished on stock (found in review, 2026-10-15).
# Nemotron 3.5 Bolt's unit, a vLLM one (a text lane since v1.63.4): ready when it names its image and its checkpoint's
# revision and the box has all it reads, its drafter included (unit_needs: a line for each thing it lacks, or for a
# docker or a cache that cannot be asked). An empty unit, or one an install cut short left, names nothing and so lacks
# nothing: it is no lane that can start.
bolt_ready(){
  local needs f="$LANES_UNIT_DIR/qwen38-nemotron.service"
  grep -qE 'qwen38-nemotron:[A-Za-z0-9._-]+|@sha256:[0-9a-f]{64}' "$f" 2>/dev/null \
    && grep -qE -- '--revision [^ ]+' "$f" 2>/dev/null \
    && needs="$(unit_needs "$f")" && [ -z "$needs" ]
}

text_lane_prepared(){  # $1 flash|27b|qwen4-35b
  local f img map model rev hf
  case "$1" in
    flash) f="$CONFIG_DIR/launch-flash.sh" ;;
    # its unit names its image, checkpoint and DFlash2 draft the way the 27B's does (--model-path, --revision,
    # --speculative-draft-model-path and -revision, the cache it mounts)
    qwen4-35b) f="$LANES_UNIT_DIR/qwen38-qwen4-35b.service" ;;
    *) f="${SGL_UNIT_PATH:-$LANES_UNIT_DIR/qwen38-sglang.service}" ;;
  esac
  img="$(engine_image "$f")"
  if [ -z "$img" ] || ! docker image inspect "$img" >/dev/null 2>&1; then return 1; fi
  if [ "$1" = flash ]; then
    map="$({ grep -m1 -oE '\[ -s "[^"]+" \] && TIER\+=\(--speculative-token-map' "$f" 2>/dev/null || true; } | head -1 | cut -d'"' -f2)"
    [ -z "$map" ] || [ -s "$map" ] || return 1
  else
    draft_in_cache "$f" || return 1
  fi
  if [ "$1" = 27b ]; then
    local checkpoint
    checkpoint="$(unit_checkpoint_27b "$f")" || return 1
    IFS='|' read -r model rev hf <<< "$checkpoint"
  else
    model="$({ grep -m1 -oE -- '--model-path [^ ]+' "$f" 2>/dev/null || true; } | head -1 | cut -d' ' -f2)"
    rev="$({ grep -m1 -oE -- '--revision [^ ]+' "$f" 2>/dev/null || true; } | head -1 | cut -d' ' -f2)"
    hf="$(unit_hf_cache "$f")"
  fi
  [ -n "$model" ] && ckpt_cached "${hf:-${HF_CACHE:-$HOME/.cache/huggingface}}/hub/models--${model//\//--}" "${rev:-main}"
}

# A lane's unit, put in place. The [Unit] lines that name the other lanes (Conflicts=, After= and
# the like) order and exclude them, and systemd applies them at its daemon-reload: the engine reads
# none of them. A lane added to the box changes them in every other unit, and its update read as a
# change of what each engine runs: install.sh restarted the text lane that served (5 to 15 min), and
# the other installers said theirs ran older files (found in review, 2026-10-15). Changed only
# there, the unit keeps its date, the one lane_serves_older and engine-inputs.py go by, which leaves
# those lines out too. Prints same, deps (only those lines changed) or new.
UNIT_DEP_KEYS='^(Description|Documentation|Wants|Requires|Requisite|BindsTo|PartOf|Conflicts|After|Before)='
# An update downloads nothing large (2026-11-16 and 17): an installer that
# sets PENDING_PUT=1 on an installed box puts a lane's new unit in place only when this box has everything it reads.
# When it does not, while the unit in place has all it reads (the lane serves, or can, as it is), the new one waits in
# $CONFIG_DIR/pending/<unit>, what it lacks beside it (<unit>.needs): the lane keeps serving what it served, at its next
# boot too, and its Load from the cockpit downloads what it lacks, then puts that unit in place. Prints pending.
# A unit in place that already lacks what it reads (a lane never loaded, or emptied) has nothing to keep: the new one
# goes in place, and the lane's Load prepares it, as before. Nor when unit_needs cannot conclude on the unit in place
# (docker did not answer, the cache cannot be read: an "unknown" line): it keeps serving what it served, the new one
# waits, never the reverse (review of v1.52.0, 2026-11-19). PENDING_FORCE=1 waits the new unit even when it reads
# nothing the box lacks, and even when the unit in place already lacks what it reads too (install.sh's
# side_install, when a side lane's runtime moved: the new unit must not run on the old venv at the lane's next
# boot, and the wait is what tells the lane's Load to prepare, the venv again, then pose it).
# Share the config directory lock with the cockpit, without a lock file to
# replace or remove. Fail fast even when invoked by another installer. Hold it
# only in the writing shell or subshell, never while waiting for another writer.
pending_start_fd=""
unit_pending_lock(){
  local dir="${CONFIG_DIR:-$HOME/.config/qwen38}"
  mkdir -p "$dir" && exec {pending_fd}<"$dir" || return 1
  if ! flock -n "$pending_fd"; then
    exec {pending_fd}<&-
    echo "ERROR: cannot lock $dir for a unit update. Retry when no other update or switch is running." >&2
    return 1
  fi
}
unit_install_lock(){
  unit_pending_lock || return 1
  if ! unit_start_lock "$1"; then unit_pending_unlock; return 1; fi
}
unit_start_lock(){
  # When installing a pair, also exclude a concurrent restart through
  # daemon-reload. After a rename the manager still has the old command.
  local start
  case "${1:-}" in
    qwen38-sglang.service|qwen38-flash.service) start="$CONFIG_DIR/.start-$1" ;;
    *) return 1 ;;
  esac
  unit_stage_locked && [ -z "$pending_start_fd" ] || return 1
  if ! (umask 077; mkdir -p -- "$start") || [ -L "$start" ] ||
     ! exec {pending_start_fd}<"$start" || ! flock -n "$pending_start_fd"; then
    echo "ERROR: cannot lock $1. If the engine is starting, let it finish or stop it, then retry." >&2
    return 1
  fi
}
unit_start_unlock(){
  if [ -n "$pending_start_fd" ]; then
    exec {pending_start_fd}<&-
    pending_start_fd=""
  fi
}
unit_pending_unlock(){
  unit_start_unlock
  exec {pending_fd}<&-
}
# Rendering can outlive a competing update. Record the inputs before the
# installer reads preferences, then compare under the writer lock. Unlike
# a Load, an install may repair a missing or incomplete wait. Track those
# states too. stat also works for old root-only units needing mode repair.
unit_switch_stamp(){
  if [[ -L $1 || -e $1 && ( ! -f $1 || -s $1 ) ]]; then
    echo "ERROR: unexpected switch stamp at $1. Check this path before switching." >&2
    return 1
  fi
}
unit_render_generation(){
  local file d="${CONFIG_DIR:-$HOME/.config/qwen38}/pending" n="${1##*/}"
  local -a files=()
  # This is an empty marker, never a service file. A switch replaces its
  # inode. Never open a custom file or a link found in its place.
  if [ "$n" = switch-generation ]; then
    unit_switch_stamp "$1" || return 1
    # A bare return in an EXIT trap can repeat the failing command's status.
    if [ -e "$1" ]; then LC_ALL=C TZ=UTC stat -c '%d:%i:%f:%s:%y:%z' -- "$1"; else echo absent; fi || return 1
    return 0
  fi
  [ "${2:-}" = pending ] || files+=("$1")
  if [ "$n" = launch-flash.sh ]; then
    files+=("$d/$n" "$LANES_UNIT_DIR/qwen38-flash.service")
    n=qwen38-flash.service
  fi
  files+=("$d/$n" "$d/$n.base" "$d/$n.needs")
  for file in "${files[@]}"; do
    if [ -e "$file" ] || [ -L "$file" ]; then
      [ -f "$file" ] && LC_ALL=C TZ=UTC stat -Lc '%d:%i:%f:%s:%y:%z' -- "$file" || return 1
      if [ -r "$file" ]; then sha256sum < "$file" || return 1; fi
    else
      echo absent
    fi
  done
}
declare -A unit_render_inputs=()
unit_render_begin(){
  local generation
  generation="$(unit_render_generation "$1")" || { echo "ERROR: cannot inspect $1 before rendering" >&2; return 1; }
  unit_render_inputs[$1]="$generation"
}
unit_render_check(){
  local now
  [ -n "${unit_render_inputs[$1]:-}" ] || return 0
  now="$(unit_render_generation "$1")" && [ "$now" = "${unit_render_inputs[$1]}" ] || {
    echo "ERROR: $1 or its update changed since rendering began. Retry the operation." >&2
    return 1
  }
}
# Lane installers declare their own destination before sourcing this file.
if [ -n "${INSTALLED:-}" ] && [ "${INSTALLED##*/}" = "${UNIT:-}" ] && [ "${ACTION:-}" != uninstall ]; then
  unit_render_begin "$INSTALLED" || exit 1
fi
# Whether a rendered unit or launcher waits for its lane's Load while the one in place stays: this very decision,
# one reading for unit_put and for install.sh's flash launcher, not two copies that diverge (fourth review of
# v1.52.0, 2026-11-19, GLM 5.3: the launcher's own test read an "unknown" line, not empty, as "the launcher in
# place lacks its image", and the new launcher, which read a checkpoint absent, went in place; and a PENDING_FORCE
# unit went in place when the unit in place already lacked what it reads, losing the moved runtime in silence).
unit_put_waits(){  # $1 the rendered unit or launcher, $2 the one in place
  # 0 waits, 1 installs, 2 refuses either operation. Callers test all three.
  local new_needs old_needs rendered before after
  rendered="$(unit_pending_digest "$1")" || return 2
  [ -f "$2" ] || return 2
  if [ "${PENDING_FORCE:-0}" = 1 ]; then
    if [ ! -s "$2" ]; then
      echo "ERROR: cannot stage a forced update from an empty $2" >&2
      return 2
    fi
    return 0
  fi
  # The probes may outlive an uninstall, a repair or a second update.
  # An empty file has no base digest. Check its identity and the wait too.
  before="$(unit_render_generation "$2")" || return 2
  new_needs="$(unit_needs "$1")" && old_needs="$(unit_needs "$2")" || return 2
  [ "$rendered" = "$(unit_pending_digest "$1")" ] || {
    echo "ERROR: $1 changed during preparation. Retry the update." >&2
    return 2
  }
  if ! after="$(unit_render_generation "$2")" || [ ! -f "$2" ] || [ "$after" != "$before" ]; then
    echo "ERROR: $2 or its update changed during preparation. Retry the update." >&2
    return 2
  fi
  unit_render_check "$2" || return 2
  # There is no working unit to keep and no sound base for a wait.
  [ -s "$2" ] || return 1
  # an "unknown" line on the unit in place: unit_needs could not conclude on it (docker did not answer, the
  # cache cannot be read), so it keeps serving what it served and the new unit waits for its Load, never the
  # reverse (review of v1.52.0, 2026-11-19: a docker down during the update made the unit in place look
  # emptied, and the new unit, whose checkpoint was not there, went in place)
  { [ -z "$old_needs" ] || ! printf '%s\n' "$old_needs" | grep -qv '^unknown '; } && [ -n "$new_needs" ]
}
# Static target, revision and cache of the 27B ExecStart. Also read by
# the cockpit before a deferred install and again when patching its config.
unit_checkpoint_27b(){ python3 -IB "$(_lanes_dir)/checkpoint_27b.py" "$1"; }
# The revision an image or video unit says it serves of a repository (X-Checkpoint=, its template says why); nothing for
# a unit without the line, or one that names another repository.
unit_checkpoint_rev(){  # $1 a unit, $2 the repository
  { grep -m1 -F "X-Checkpoint=$2@" "$1" 2>/dev/null || true; } | { grep -E '^X-Checkpoint=' || true; } | sed 's/.*@//'
}
# install(1) can truncate a live service before a failed copy. Write
# and compare beside the destination, then rename in place.
# The random staging file is not a unit name, even on a forced shutdown.
unit_staged_file=""
unit_file_cleanup(){
  if [ -n "$unit_staged_file" ] && [ -f "$unit_staged_file" ]; then
    sudo rm -f -- "$unit_staged_file" || echo "Could not remove $unit_staged_file" >&2
  fi
  unit_staged_file=""
}
unit_put_file(){
  local dir="${2%/*}" stage result=0
  [ "$dir" != "$2" ] || dir=.
  stage="$(sudo mktemp -- "$dir/.alzeo-unit.XXXXXXXX")" || return 1
  [[ "$stage" == "$dir"/.alzeo-unit.???????? && -f "$stage" && ! -L "$stage" ]] || return 1
  unit_staged_file="$stage"
  sudo install -m 644 "$1" "$stage" && cmp -s "$1" "$stage" || return 1
  if [ -n "${3:-}" ]; then sudo touch -m -d "@$3" "$stage" || return 1; fi
  unit_render_check "$2" || return 1
  if [ "$2" = "$unit_template_target" ]; then unit_install_template publish || return 1; fi
  sudo mv -fT -- "$stage" "$2" || result=1
  [ ! -e "$stage" ] && [ -f "$2" ] && [ ! -L "$2" ] && cmp -s "$1" "$2" || return 1
  unit_staged_file=""
  # A restart before the rename still read the old command. Date a new
  # command after publication, leaving an explicit dependency date alone.
  if [ -z "${3:-}" ] && ! sudo touch -chm -- "$2"; then
    echo "ERROR: installed $2 but could not refresh its timestamp. Reload systemd and restart the service before trusting its status." >&2
    result=1
  fi
  # Even a late error can leave the verified new unit in place. Its
  # previous wait is obsolete. Do not clear it for a missing or edited file.
  [ -f "$2" ] && [ ! -L "$2" ] && cmp -s "$1" "$2" && unit_pending_clear "$2" || return 1
  return "$result"
}
unit_put(){  # $1 the rendered unit, $2 where it goes (root's: read and written with sudo)
  ( trap unit_file_cleanup EXIT; unit_pending_lock && unit_put_locked "$@" && echo "$UNIT_PUT" )
}
# The main installer calls this directly so its EXIT handler sees the
# publication state, including the final timestamp. unit_put keeps the
# printed result for the lane installers.
unit_put_locked(){
  unit_render_check "$2" || return 1
  unit_pending_digest "$1" >/dev/null || {
    echo "ERROR: empty or unreadable candidate $1. The update is refused." >&2
    return 1
  }
  # Each step returns on its failure: a function run in $(...) does not stop at one under set -e,
  # and the caller, which assigns what it prints, stops on that return.
  # PENDING_FORCE=1 (install.sh's side_install, when a side lane's runtime moved): the rendered unit waits
  # even when it reads nothing the box lacks and is identical to the one in place, or it would run on the old
  # venv at the lane's next boot (review of v1.52.0, 2026-11-19, GLM 5.3).
  # comments (a line that begins with # or ;, as systemd reads it) are never read by systemd: a unit whose comments alone
  # changed goes in place at its date, as one whose lines naming the other lanes alone changed (v1.64.0, the private
  # references taken out of ten templates: else a lane that serves was restarted, or said to serve older files)
  local old keys="$UNIT_DEP_KEYS|^[[:space:]]*[#;]"
  if [ "${PENDING_FORCE:-0}" != 1 ] && [ -f "$2" ] && sudo cmp -s "$1" "$2"; then
    # An unchanged command can still need a new template. Keep the
    # previous wait until publication succeeds, as for a changed unit.
    if [ "$2" = "$unit_template_target" ]; then unit_install_template publish || return 1; fi
    unit_pending_clear "$2" || return 1
    UNIT_PUT=same; return 0
  fi
  if [ "${PENDING_PUT:-0}" = 1 ] && [ -f "$2" ]; then
    if unit_put_waits "$1" "$2"; then
      unit_pending_put "$1" "$2" || {
        echo "ERROR: could not stage the update of $1 or $2" >&2
        return 1
      }
      UNIT_PUT=pending; return 0
    elif [ "$?" != 1 ]; then
      echo "ERROR: could not check the update of $1 or $2" >&2
      return 1
    fi
  fi
  # a unit from before its X-Checkpoint line takes it, and the words that say it, as it takes those lines: the engine
  # serves what it served
  if [ -f "$2" ] && grep -q '^X-Checkpoint=' "$1" && ! sudo cat "$2" | grep '^X-Checkpoint=' >/dev/null; then keys="$keys|^X-Checkpoint=|^#"; fi
  if [ -f "$2" ] && cmp -s <(sudo cat "$2" | grep -vE "$keys" || true) <(grep -vE "$keys" "$1" || true); then
    old="$(stat -c %Y "$2")" || return 1
    unit_put_file "$1" "$2" "$old" || return 1
    UNIT_PUT=deps; return 0
  fi
  unit_put_file "$1" "$2" || return 1
  UNIT_PUT=new
}

# One bounded call to docker: a daemon that does not answer (suspended, not refusing) must not hold an update
# forever, and a probe that ran out answers like one that refused, which unit_needs says "unknown", never
# "missing" (fourth review of v1.52.0, 2026-11-19, GLM 5.3, "à vérifier": the two probes of unit_needs had no
# delay). The bound is generous for a healthy daemon, which answers both in well under a second.
docker_probe(){  # same argv as docker
  timeout -k 2 "${QWEN38_DOCKER_PROBE_TIMEOUT:-10}" docker "$@"
}

# What a unit reads at a path it names by itself (--model-path, or --speculative-config.model with a path):
# nothing when the box has it whole, "path <path>" when it lacks it. A bare snapshot folder
# (.../hub/models--<org>--<name>/snapshots/<commit>, nothing after it, as the MiniMax-H3-Image lane's unit names
# its model, install-image-h3.sh's MODEL_SNAP) is whole only when every shard its index names is in it, read as
# ckpt_cached reads a checkpoint by repo and revision: a begun fetch of the revision leaves the folder there
# and must not read as whole (fourth review of v1.52.0, 2026-11-19, GLM 5.3: [ -e ] read it as whole, and
# unit_put posed the unit reading it). Any other path exists or it does not. A container's cache path
# (/root/.cache/huggingface/..., as a unit that mounts the host's cache there names its GGUF) is read where
# that mount puts it on the host, as the snapshot paths below.
unit_path_needs(){  # $1 the path as the unit names it, $2 the cache the unit mounts (its hf)
  local f="$1" dir rev repo
  case "$f" in /root/.cache/huggingface/*) f="$2${f#/root/.cache/huggingface}" ;; esac
  case "$f" in
    */hub/models--*/snapshots/*)
      dir="${f%%/snapshots/*}"; rev="${f##*/snapshots/}"; rev="${rev%/}"
      if [[ "$rev" =~ ^[0-9a-f]{40}$ ]]; then
        repo="${dir##*/models--}"; repo="${repo/--//}"
        ckpt_cached "$dir" "$rev" "$(ckpt_served "$repo")" || echo "path $f"
      else
        [ -e "$f" ] || echo "path $f"
      fi ;;
    *) [ -e "$f" ] || echo "path $f" ;;
  esac
}

# What a lane's unit (or launcher) reads that this box does not have: one line each, "image <ref>" (by its digest or
# its local build's tag, as docker names it), "checkpoint <repo>@<revision>" (whole, as ckpt_cached reads it, in the
# cache the unit mounts), "draft <repo>@<revision>" (the 27B's DFlash2 draft, draft_in_cache, and the Nemotron lanes'
# vLLM drafter), "path <path>" (a model the unit names by its path: a GGUF part, a snapshot folder), "table <folder>
# (...)" (the FP4-Local lane's copies of its n-gram table), "unreadable <file>" (a unit this user cannot read), "unknown
# ..." (this cannot conclude: docker did not answer, the cache cannot be read; unit_put keeps the unit in place on such a
# line, never the reverse). Nothing when it has it all.
unit_needs(){  # $1 a unit or a launcher (a file: read more than once)
  local hf img repo rev f pre snap files seen=" " hf_known=1 want tgt copies=0 gone=0 dir=""
  # a unit this user cannot read (root's 0600, as the image lane's were before a fix) is not taken for whole: its
  # new unit goes in place as before v1.52.0 (Vibe's blind review of v1.52.0, Mistral Large 4)
  [ -r "$1" ] || { echo "unreadable $1"; return 0; }
  # the cache a container mounts, or the one a native lane names in its environment (the image and video lanes: code
  # review of v1.52.0, read in the default cache they were not)
  local checkpoint=""
  if [ "${1##*/}" = qwen38-sglang.service ] && grep -qE -- '--model-path|sglang\.launch_server' "$1"; then
    checkpoint="$(unit_checkpoint_27b "$1")" || { echo "unknown 27B checkpoint"; return 0; }
    IFS='|' read -r repo rev hf <<< "$checkpoint"
  else
    hf="$(unit_hf_cache "$1")"
  fi
  # read to the end of the line: the cache's path may hold a space (a HOME with one), as the switch reads it
  # (cut -d= -f3-) (fifth review of v1.52.0, 2026-11-19, GLM 5.3: [^ ]+ stopped at the space)
  [ -n "$hf" ] || hf="$({ grep -m1 -oE '^Environment=HF_HOME=.*' "$1" || true; } | cut -d= -f3- | tr -s /)"
  hf="${hf:-${HF_CACHE:-$HOME/.cache/huggingface}}"
  # a cache that exists but cannot be read (a disk not mounted, a permission): nothing read from it can be
  # concluded, and the line says unknown rather than missing (review of v1.52.0, 2026-11-19: a docker that did
  # not answer, or an unreadable cache, made the unit in place look emptied, and a new unit whose checkpoint
  # was not there went in place)
  [ ! -e "$hf" ] || [ -r "$hf" ] || { hf_known=0; echo "unknown cache $hf"; }
  # a daemon that does not answer (suspended, not refusing) is not asked forever: each probe is bounded, and a
  # probe that ran out is the "did not answer" of the line below, never a missing image (fourth review of
  # v1.52.0, 2026-11-19, GLM 5.3, "à vérifier": these two calls had no delay at all)
  for img in $(engine_image "$1") $({ grep -oE '[A-Za-z0-9._/-]+@sha256:[0-9a-f]{64}' "$1" || true; }) \
             $({ grep -oE 'qwen38-(kolibri|nemotron|mistral-5-nano):[A-Za-z0-9._-]+' "$1" || true; }); do
    case "$seen" in *" $img "*) continue ;; esac
    seen="$seen$img "
    if docker_probe image inspect "$img" >/dev/null 2>&1; then continue; fi
    # the daemon not answering is not the image missing: said unknown, and unit_put keeps the unit in place
    if docker_probe info >/dev/null 2>&1; then echo "image $img"; else echo "unknown image $img (docker did not answer)"; fi
  done
  if [ "$hf_known" = 1 ]; then
  if [ -z "$checkpoint" ]; then
    repo="$({ grep -m1 -oE -- '(--model-path|vllm serve) [^ ]+' "$1" || true; } | head -1 | awk '{print $NF}')"
    # Kolibri's and the Nemotron lanes' units name their model as the first word of its own line, before its revision
    [ -n "$repo" ] || repo="$({ grep -m1 -oE '^[[:space:]]*[A-Za-z0-9._-]+/[A-Za-z0-9._-]+ --revision ' "$1" || true; } | awk '{print $1}')"
    # the CPU embedding lanes' servers name their model --model-id (install-embeddings.sh), with its revision beside it; a
    # name without a slash is neither a repository nor a path: ds4-dfm-rs's --model-id is the name the DeepSeek lane serves
    # under, and read as a repository its checkpoint was never there, so every update took the lane for one that lacked it
    # and skipped the rest of its update, and a new unit of it never waited for its Load (found in review, 2026-12-17)
    [ -n "$repo" ] || repo="$({ grep -m1 -oE -- '--model-id [^ ]*/[^ ]*' "$1" || true; } | awk '{print $2}')"
    rev="$({ grep -m1 -oE -- '--revision [^ ]+' "$1" || true; } | head -1 | cut -d' ' -f2)"
    [ -n "$rev" ] || [ -z "$repo" ] || rev="$(unit_checkpoint_rev "$1" "$repo")"
  fi
  # Nano binds eight resolved files. Recognize the earlier repository-only bind as well.
  if grep -qE 'qwen38-mistral-5-nano:[A-Za-z0-9._-]+' "$1"; then
    local nano_unit
    nano_unit="$(tr -s / < "$1")"
    if [[ "$rev" =~ ^[0-9a-f]{40}$ ]] &&
       { grep -Fq -- "--mount type=bind,source=$hf/hub/models--mistralai--NemoChonk-Nano-95B-A7B-Preview,target=/checkpoint,readonly" <<< "$nano_unit" ||
         { grep -Fq -- "/nano-preflight.sh --mounts $hf $rev /checkpoint)" <<< "$nano_unit" &&
           grep -Fq -- '"$${mounts[@]}"' <<< "$nano_unit"; }; } &&
       grep -Fq -- " /checkpoint/snapshots/$rev --revision $rev" <<< "$nano_unit"; then
      repo="mistralai/NemoChonk-Nano-95B-A7B-Preview"
    else
      echo "unknown checkpoint mount for Mistral 5 Nano"
      repo=""
    fi
  fi
  case "$repo" in
    "") ;;
    /*) unit_path_needs "$repo" "$hf" ;;
    *) ckpt_cached "$hf/hub/models--${repo//\//--}" "${rev:-main}" \
         "$(ckpt_served "$repo" "$({ grep -m1 -oE -- '--model-variant [^ ]+' "$1" || true; } | cut -d' ' -f2)")" \
         || echo "checkpoint $repo@${rev:-main}" ;;
  esac
  if ! draft_in_cache "$1"; then
    repo="$({ grep -m1 -oE -- '--speculative-draft-model-path [^ ]+' "$1" || true; } | cut -d' ' -f2)"
    rev="$({ grep -m1 -oE -- '--speculative-draft-model-revision [^ ]+' "$1" || true; } | cut -d' ' -f2)"
    # named by its snapshot's folder (the Muse Glimmer unit's): said by its repository and revision too, not by a path of
    # the container's
    case "$repo" in */models--*/snapshots/*)
      rev="${repo##*/}"; repo="${repo#*/models--}"; repo="${repo%%/snapshots/*}"; repo="${repo/--//}" ;;
    esac
    echo "draft $repo@$rev"
  fi
  # vLLM's drafter, the Nemotron lanes': --speculative-config.model and .revision (Vibe's blind review of v1.52.0,
  # GLM 5.3: a new drafter pin went in place unseen, and the lane found it nowhere at its next start)
  repo="$({ grep -m1 -oE -- '--speculative-config\.model [^ ]+' "$1" || true; } | awk '{print $2}')"
  if [ -n "$repo" ]; then
    rev="$({ grep -m1 -oE -- '--speculative-config\.revision [^ ]+' "$1" || true; } | awk '{print $2}')"
    case "$repo" in
      /*) unit_path_needs "$repo" "$hf" ;;
      *) ckpt_cached "$hf/hub/models--${repo//\//--}" "${rev:-main}" || echo "draft $repo@${rev:-main}" ;;
    esac
  fi
  # every path inside a hub snapshot the unit names, not only its model: the GGUF parts a llama.cpp lane
  # serves, and the folders a lane loads, as the image-h3 lane's text_encoder, named by --text-encoder-path
  # (review of v1.52.0, 2026-11-19: a pin that moved went in place unseen, and the lane found no encoder at
  # its next start)
  # read line by line, and the quoted form beside the plain one: a path with a space (a HOME or a cache with
  # one) is one path whole, and a for over $(...) cut it at the space (fifth review of v1.52.0, 2026-11-19,
  # GLM 5.3: the snapshot pattern refused the space, and a spaced cache read truncated or nowhere)
  while IFS= read -r f; do
    # a GGUF the unit names as its container sees it (-m /root/.cache/huggingface/... when it mounts the host's
    # cache there, another than the default one or not: hf, unit_hf_cache's) is looked for where that mount puts
    # it on the host: /root is 0700, so the container's path tested as it is never exists (review of v1.52.0,
    # 2026-11-19). A path already on the host matches no mount and stays as it is.
    case "$f" in /root/.cache/huggingface/*) f="$hf${f#/root/.cache/huggingface}" ;; esac
    if [ -d "$f" ]; then
      # a folder it loads is whole only when its index's shards are all there (text_encoder/ holds one)
      if [ -f "$f/model.safetensors.index.json" ]; then ckpt_snap_cached "$f" || echo "path $f"
      else [ -n "$(ls -A "$f" 2>/dev/null)" ] || echo "path $f"; fi
    else
      [ -e "$f" ] || echo "path $f"
    fi
  done < <({ grep -oE '/[^ \"=]*/hub/models--[^ \"/]+/snapshots/[0-9a-f]{40}/[^ \"]+' "$1" || true; }
            { grep -oE '"[^"]*/hub/models--[^"]+/snapshots/[0-9a-f]{40}/[^"]+"' "$1" \
                | sed -e 's/^"//' -e 's/"$//' || true; } | sort -u)
  # The copies of its n-gram table the Qwen3.8 Flash-Next FP4-Local lane's unit mounts over the cache's own files, each
  # there with its original's size, as its start reads them (flash-local-files.sh) and as the cockpit does
  # (lane_startable). Deleted from the cockpit's Library, they are its Load's to copy again: an update that did not see
  # them missing copied 32 GB back onto the disk they had just left (2026-11-30). One line for them all, and none for a
  # copy whose original is not there: the checkpoint's own line says that.
  while IFS= read -r f; do
    copies=$((copies + 1)); dir="${f%%:*}"; dir="${dir%/*}"
    want="$(stat -L -c %s "$hf${f#*:/root/.cache/huggingface}" 2>/dev/null || true)"; tgt="${f##*/}"; f="${f%%:*}"
    if [ ! -f "$f" ] || [ ! -s "$f" ] || { [ -n "$want" ] && [ "$(stat -c %s "$f")" != "$want" ]; }; then gone=$((gone + 1))
    # a copy of another repository's file than the blob it is served over (the MTP head diffbot retrained): the unit's
    # check looks for its original by its name in every repository of the cache, and refuses the start without it.
    # That repository deleted (the Library), an update saw nothing missing and installed the lane whole, downloading
    # it again (code review of v1.61.0): it is a lack, and the update waits for the Load, which fetches it
    elif [ "${f##*/}" != "$tgt" ] && ! compgen -G "$hf/hub/models--*/blobs/${f##*/}" > /dev/null; then gone=$((gone + 1)); fi
  done < <({ grep -oE -- '-v [^ :]+:/root/\.cache/huggingface/hub/[^ :]+/blobs/[0-9a-f]{64}:ro' "$1" || true; } \
             | sed -e 's/^-v //' -e 's/:ro$//')
  [ "$gone" -eq 0 ] || echo "table $dir ($gone of the $copies copies of its n-gram table)"
  # a unit that checks its snapshot's files itself before its engine starts, each by its name (the embed lane's
  # preflight: snap="..."; for f in ...; do [ -f "$snap/$f" ]): each of them by that same rule, as its start
  # stops at 78 without any, where ckpt_cached read the snapshot whole off its safetensors alone (code review of
  # v1.60.0). A snapshot not there at all is said once, above.
  pre="$({ grep -m1 -oE 'snap="[^"]+"; for f in [^;]+; do \[ -f "\$snap/\$f" \]' "$1" || true; })"
  if [ -n "$pre" ]; then
    snap="${pre#snap=\"}"; snap="${snap%%\"*}"
    files="${pre#*; for f in }"; files="${files%%; do *}"
    if [ -d "$snap" ]; then
      for f in $files; do [ -f "$snap/$f" ] || echo "path $snap/$f"; done
    fi
  fi
  fi
  # a file a unit's head checks by its path before its engine starts, and refuses the start without ([ -f "..." ] || { echo
  # "preflight: ..."): the OvisOCR3 lane's PDF reader, unpacked into a folder named by its wheel's digest, which its Load
  # fetches. Unseen, a new pin of the reader went in place with the unit, which then would not start until a Load (v1.62).
  while IFS= read -r f; do
    [ -e "$f" ] || echo "path $f"
  done < <({ grep -oE '\[ -f "[^"$]+" \] \|\| \{ echo "preflight:' "$1" | sed -e 's/^\[ -f "//' -e 's/" \] .*//' | sort -u || true; })
  # a file the unit bind-mounts by its own source (--mount type=bind,source=...): the vLLM lanes' chat template
  # and api key, mounted that way on purpose so that a missing source fails the start where -v made a
  # root-owned directory in its place (their templates say why). Read where it is, a host path already. The
  # gates (a switch, apply_pending) read unit_needs alone, and without this a wait could be posed with its
  # mount absent (third review of v1.52.0, 2026-11-19, GLM 5.3). Line by line as above: the source is one
  # path even with a space in it.
  # A folder it mounts that is a view of links (a TensorFold lane's, <lane>-view/model and <lane>-view/drafter, made by
  # tensorfold-lane.sh): each link's file there too, as its start checks them (tensorfold-files.sh). The Library deleted a
  # checkpoint its view points into, and an update took the lane for whole and put a unit in place that would not start
  # until a Load. No other folder a unit mounts is read this way.
  while IFS= read -r f; do
    if [ ! -e "$f" ]; then
      echo "path $f"
    elif [ -d "$f" ] && [[ "$f" == *-view/model || "$f" == *-view/drafter ]]; then
      find "$f" -maxdepth 2 -xtype l 2>/dev/null | head -1 | sed 's/^/path /'
    fi
  done < <({ grep -oE -- '--mount type=bind,source=[^,]+' "$1" | sed -e 's/.*source=//' | sort -u || true; })
}
# No proof (including a torn write) is not evidence of a switch. Keep the files
# for a fresh render, never install or rebase them on trust.
unit_pending_digest(){
  local sha
  [ -f "$1" ] && [ -s "$1" ] || return 1
  sha="$(sha256sum < "$1")" || return 1
  sha="${sha%% *}"
  [[ "$sha" =~ ^[0-9a-f]{64}$ ]] || return 1
  printf '%s\n' "$sha"
}
unit_pending_state(){  # installed unit or Flash launcher, as in cockpit.py
  local d="${CONFIG_DIR:-$HOME/.config/qwen38}/pending" n="${1##*/}" sha base
  if [ "$n" = launch-flash.sh ]; then
    [ -f "$d/$n" ] && [ -s "$d/$n" ] || { echo incomplete; return; }
    n=qwen38-flash.service
  fi
  if [ -f "$d/$n" ] && [ -s "$d/$n" ] \
     && [ -f "$d/$n.base" ] && sha="$(unit_pending_digest "$1")" \
     && base="$(head -c 66 "$d/$n.base")" && [[ "$base" =~ ^[0-9a-f]{64}$ ]] \
     && { cmp -s "$d/$n.base" <(printf '%s\n' "$base") || cmp -s "$d/$n.base" <(printf '%s' "$base"); }; then
    if [ "$sha" = "$base" ]; then echo current; else echo stale; fi
  else
    echo incomplete
  fi
}
unit_pending_switch(){  # $2=current after the (potentially slow) unit_needs probe
  local state
  state="$(unit_pending_state "$1")" || return 1
  if [ "$state" = incomplete ]; then
    echo "ERROR: incomplete update for $1. The wait is kept. Run ./install.sh again." >&2
    return 1
  fi
  if [ "${2:-}" = current ]; then
    [ "$state" = current ] || { echo "ERROR: $1 changed during preparation. Retry the Load." >&2; return 1; }
  else
    echo "$state"
  fi
}
# Same minimum checks as the cockpit for a service (the base only
# identifies the installed file). Reject binary or truncated candidates.
unit_pending_candidate(){
  LC_ALL=C awk '
    /^[[:blank:]]*[#;]/ { next }
    {
      sub(/\r$/, "")
      if (continued && /^[[:blank:]]*$/) next
      skip = continued
      # Only an unpaired final backslash continues the directive.
      match($0, /\\*$/)
      continued = RLENGTH % 2
      sub(/^[[:blank:]]*/, "")
      if (skip) {
        if (/^\[[A-Za-z]+\][[:blank:]]*$/) broken = 1
        next
      }
      if (/^\[/) service = /^\[Service\][[:blank:]]*$/
      if (/^ExecStart[[:blank:]]*=/) {
        if (!service) broken = 1
        command = /^ExecStart[[:blank:]]*=[[:blank:]]*[^[:space:]\\]/
      }
    }
    END { exit !(command && !continued && !broken) }
  ' "$1" &&
    cmp -s "$1" <(tr -d '\000' < "$1") || {
      echo "ERROR: incomplete candidate $1. The wait is kept. Run ./install.sh again." >&2
      return 1
    }
}
# While the checkpoint downloads there is no lock. A new render on the
# same base also invalidates the selection made before that download.
unit_pending_snapshot(){
  local src="${CONFIG_DIR:-$HOME/.config/qwen38}/pending/${1##*/}"
  [ -s "$1" ] && [ -r "$1" ] || { echo "ERROR: cannot read $1. Run ./install.sh to repair the unit and its permissions." >&2; return 1; }
  # A writer interrupted before the final rename can leave only side files.
  if [ -f "$src" ] || [ -f "$src.needs" ] || [ -f "$src.base" ]; then
    unit_pending_switch "$1" || return 1
    unit_pending_candidate "$src" || return 1
  fi
  unit_render_generation "$1"
}
# These switches always render a fresh service, even when one waits.
# Downloads alone do not consume the wait. On a Load verify the choice
# under the writer lock both before the render and before the install.
unit_stage_select(){
  [ "$FETCH_ONLY" -eq 0 ] || return 0
  stage_destination="$1"
  stage_selection="$(unit_pending_snapshot "$1")" || return 1
}
# The directory may have been replaced while a renderer was running.
# A descriptor on the old directory no longer excludes another writer.
unit_stage_locked(){
  if ! [[ "$CONFIG_DIR" -ef "/proc/self/fd/${pending_fd:-}" ]]; then
    echo "ERROR: the configuration directory changed during the switch. Retry the Load." >&2
    return 1
  fi
}
# A fixed staging name may survive interruption. Never write through a
# link, or accept a previous service when a renderer writes nothing.
unit_stage_reset(){
  unit_stage_locked || return 1
  if [ -L "$1" ] || { [ -e "$1" ] && { [ ! -f "$1" ] || [ "$(stat -c %h -- "$1")" != 1 ]; }; }; then
    echo "ERROR: unexpected staging path: $1" >&2
    return 1
  fi
  rm -f -- "$1"
}
# The fixed staging path can be reused. Verify the bytes across each install.
unit_stage_digest(){
  unit_stage_locked && [ -f "$1" ] && [ ! -L "$1" ] && [ "$(stat -c %h -- "$1")" = 1 ] &&
    unit_pending_digest "$1"
}
# All checkpoints of an engine read the same template at startup. Keep
# the old bytes, mode and timestamp with the invocation until boot commits.
template_stamp(){
  [ -f "$1" ] && [ ! -L "$1" ] && [ "$(stat -c %h -- "$1")" = 1 ] &&
    LC_ALL=C TZ=UTC stat -c '%f:%s:%y' -- "$1" && sha256sum < "$1"
}
template_prepare(){
  [ ! -L "$TEMPLATE" ] || die "cannot inspect the current template $TEMPLATE"
  unit_render_begin "$TEMPLATE"
  if [ -e "$TEMPLATE" ] || [ -L "$TEMPLATE" ]; then
    TEMPLATE_OLD="$(template_stamp "$TEMPLATE")" || die "cannot inspect the current template $TEMPLATE"
    cp --preserve=mode,timestamps -- "$TEMPLATE" "$TEMPLATE_DIR/previous"
    [ "$TEMPLATE_OLD" = "$(template_stamp "$TEMPLATE_DIR/previous")" ] || die "cannot verify the backup of $TEMPLATE"
    # The patcher reads the old template to retain the selected reasoning effort.
    cp -- "$TEMPLATE_DIR/previous" "$TEMPLATE_DIR/next"
    chmod u+rw "$TEMPLATE_DIR/next"
  fi
}
template_seal(){
  if [ -n "$TEMPLATE_OLD" ]; then chmod --reference="$TEMPLATE_DIR/previous" "$TEMPLATE_DIR/next"; fi
  TEMPLATE_NEXT="$(template_stamp "$TEMPLATE_DIR/next")" || die "cannot verify the new template"
}
template_put(){
  unit_stage_locked && unit_render_check "$TEMPLATE" || return 1
  [ "$TEMPLATE_NEXT" = "$(template_stamp "$TEMPLATE_DIR/next")" ] || return 1
  if cmp -s "$TEMPLATE" "$TEMPLATE_DIR/next"; then
    TEMPLATE_NEXT="$TEMPLATE_OLD"
    return 0
  fi
  # Rendering can predate an engine restart. Date changed bytes now,
  # while the lock is held, and recheck the mode and digest after touch.
  local rendered="$TEMPLATE_NEXT"
  touch -chm -- "$TEMPLATE_DIR/next" || return 1
  TEMPLATE_NEXT="$(template_stamp "$TEMPLATE_DIR/next")" || return 1
  [ "${rendered%%:*}" = "${TEMPLATE_NEXT%%:*}" ] && [ "${rendered##*$'\n'}" = "${TEMPLATE_NEXT##*$'\n'}" ] || return 1
  TEMPLATE_PUBLISH=1
  mv -fT -- "$TEMPLATE_DIR/next" "$TEMPLATE" &&
    [ "$TEMPLATE_NEXT" = "$(template_stamp "$TEMPLATE")" ]
}
template_recoverable(){
  # A signal can arrive before the atomic rename. Do not overwrite
  # another writer's edits or remove them to restore an absent template.
  if [ -f "$TEMPLATE_DIR/next" ]; then unit_render_check "$TEMPLATE" || return 1; return 0; fi
  [ "$TEMPLATE_NEXT" = "$(template_stamp "$TEMPLATE")" ] || return 1
  [ -z "$TEMPLATE_OLD" ] || [ "$TEMPLATE_OLD" = "$(template_stamp "$TEMPLATE_DIR/previous")" ]
}
template_restore(){
  template_recoverable || return 1
  [ ! -f "$TEMPLATE_DIR/next" ] || return 0
  if [ -n "$TEMPLATE_OLD" ]; then
    mv -fT -- "$TEMPLATE_DIR/previous" "$TEMPLATE" &&
      [ "$TEMPLATE_OLD" = "$(template_stamp "$TEMPLATE")" ]
  else
    rm -f -- "$TEMPLATE"
  fi
}
# An installer can wait for a later Load instead of replacing its unit.
# Only put the template when that decision is made, with the lock held.
# Retain the expected invocation if a signal cuts installation short.
unit_template_target=""
unit_pair_target=""
unit_pair_created=0
unit_install_context=0
unit_context_dirty=0
unit_kept_template=""
# A custom checkpoint has no upstream template we can regenerate. A retry
# may keep the existing file only for the same model and the same bytes.
unit_kept_digest(){
  local digest sum
  digest="$(unit_pending_digest "$TEMPLATE")" || return 1
  sum="$(printf '%s\0%s\0' "$MODEL_REPO" "$digest" | sha256sum)" || return 1
  [[ "${sum%% *}" =~ ^[0-9a-f]{64}$ ]] || return 1
  printf '%s\n' "${sum%% *}"
}
unit_kept_matches(){
  local owner="${2:-installer}" entries
  local hint="$1/$owner/kept-$unit_kept_template"
  # Only one owner and its empty proof may be moved aside at completion.
  [ -n "$unit_kept_template" ] && [ ! -L "$1/$owner" ] &&
    [ -d "$hint" ] && [ ! -L "$hint" ] && [ "$unit_kept_template" = "$(unit_kept_digest)" ] &&
    entries="$(find "$1" -mindepth 1 -maxdepth 3 -printf .)" && [ "$entries" = .. ]
}
unit_kept_committed(){
  # A cockpit Load can be interrupted after publishing the pair but
  # before completing the reload or context patch. It leaves its proof
  # and a wait whose base and candidate both equal the live unit.
  local src="$CONFIG_DIR/pending/qwen38-sglang.service" model
  [ -n "$unit_kept_template" ] && [ "$UNIT_NAME" = qwen38-sglang.service ] &&
    unit_pair_held "$UNIT_NAME" && unit_kept_matches "$1" verified &&
    [ ! -L "$src" ] && [ ! -L "$src.base" ] && [ ! -L "$SGL_UNIT_PATH" ] &&
    [ "$(unit_pending_state "$SGL_UNIT_PATH")" = current ] && cmp -s -- "$src" "$SGL_UNIT_PATH" &&
    model="$(unit_checkpoint_27b "$src")" &&
    [ -n "${model%%|*}" ] && [ "${model%%|*}" = "$MODEL_REPO" ]
}
unit_pair_ready(){
  local marker="$CONFIG_DIR/.start-$1/applying" lane=27b
  [ "$1" != qwen38-flash.service ] || lane=flash
  if [ -e "$marker" ] || [ -L "$marker" ]; then
    if [ "$lane" = 27b ] && [ -d "$marker/verified" ]; then
      echo "ERROR: check the command, model and chat template for the interrupted 27B update. If you edited chat-template-sglang.jinja, restore its previous contents before retrying Load. To replace the custom setup, back it up first and reinstall with an explicit MODEL_CHOICE." >&2
      return 1
    fi
    if [ -d "$marker/installer" ]; then
      echo "ERROR: incomplete installation of $1. Rerun ./install.sh --with-$lane with the intended checkpoint before Load or restart." >&2
      return 1
    fi
    echo "ERROR: incomplete update of $1. If a complete update waits for its Load, retry the Load. Otherwise rerun ./install.sh --with-$lane with the intended checkpoint before restarting." >&2
    return 1
  fi
}
unit_pair_held(){
  local start="$CONFIG_DIR/.start-$1"
  unit_stage_locked && [ -n "$pending_start_fd" ] && [ ! -L "$start" ] &&
    [[ "$start" -ef "/proc/self/fd/$pending_start_fd" ]] &&
    [ ! -L "$start/applying" ] && [ ! -L "$start/applying/installer" ]
}
# Both engines use host networking. A different program may already be
# serving /health on that port while docker run is still starting. Match
# the loopback listener to the running container without entering it.
unit_pair_listener(){
  local details id sockets port="$2"
  details="$(timeout -k 1 3 docker inspect --type container \
    --format '{{.Id}} {{.State.Running}} {{.HostConfig.NetworkMode}}' "${1%.service}" 2>/dev/null)" || return 1
  id="${details%% *}"
  [[ "$id" =~ ^[a-f0-9]{64}$ && "$details" = "$id true host" ]] || return 1
  sockets="$(timeout -k 1 2 ss -H -O -ltne "sport = :$port" 2>/dev/null)" || return 1
  awk -v port="$port" -v id="$id" '
    $1 == "LISTEN" {
      a=$4
      if (!sub(":" port "$", "", a)) next
      sub(/%[^]]*$/, "", a)
      if (sub(/^\[::ffff:/, "", a)) sub(/\]$/, "", a)
      if (a!="127.0.0.1" && a!="0.0.0.0" && a!="*") next
      seen++
      matched=0
      # The parent can be a custom or per-user slice. Require the full
      # container ID as the last component, with either Docker driver.
      for (i=6; i<=NF; i++)
        if ($i ~ /^cgroup:\// && ($i ~ ("/docker-" id "[.]scope$") || $i ~ ("/" id "$"))) matched++
      if (matched!=1) unknown=1
    }
    END { exit !(seen && !unknown) }
  ' <<< "$sockets" || return 1
  printf '%s\n' "$id"
}

# Check after posting the block, before touching anything the engine reads.
# A pending start may already have passed the old preflight. The loaded
# command, not the file on disk, tells us which guard will run next.
unit_pair_start_safe(){
  local unit="$1" file="$LANES_UNIT_DIR/$1" cmd state="" sub="" invocation="" port status snapshot key value pre head
  case "$unit" in qwen38-sglang.service|qwen38-flash.service) ;; *) return 1 ;; esac
  if [ ! -e "$file" ] && [ ! -L "$file" ]; then
    # A removed file can still have a loaded command. Only a fresh
    # install has no guard to verify.
    snapshot="$(timeout -k 2 4 systemctl show -p LoadState,ActiveState "$unit")" &&
      grep -Fxq 'LoadState=not-found' <<< "$snapshot" &&
      grep -Exq 'ActiveState=(inactive|failed)' <<< "$snapshot"
    return
  fi
  [ -f "$file" ] && [ -r "$file" ] || return 1
  # A reload during publication must not replace a guarded service with
  # an unguarded one. Both templates have used this preflight since 1.21.
  if ! awk -v hook="$CONFIG_DIR/engine-preflight.sh" -v unit="$unit" '
      !sub(/^[[:space:]]*ExecStartPre[[:space:]]*=[[:space:]]*/, "") { next }
      NF == 0 { ok=0 }
      $1 == "/bin/bash" && $2 == hook && $3 == unit && NF == 3 { ok=1 }
      END { exit !ok }
    ' "$file"; then
    echo "ERROR: $unit needs its start check. See docs/cockpit.md (Legacy services) before retrying." >&2
    return 1
  fi
  if [ -L "$CONFIG_DIR/lane-head.sh" ] || ! cmp -s "$REPO_DIR/lanes/lane-head.sh" "$CONFIG_DIR/lane-head.sh"; then
    echo "ERROR: run ./install.sh first to update lane-head.sh." >&2
    return 1
  fi
  cmd="$(timeout -k 2 4 systemctl show -p ExecStart --value "$unit")" && [ -n "$cmd" ] || return 1
  # The manager may still hold the previous command. A direct head or
  # the 27B wrapper that propagates exit 78 can enforce the marker itself.
  # Otherwise require a mandatory preflight in the *loaded* unit too.
  head="/bin/bash $CONFIG_DIR/lane-head.sh $unit http://"
  case "$cmd" in
    "{ path=/bin/bash ; argv[]=$head"*|"{ path=/bin/bash ; argv[]=/bin/bash -c $head"*'/health; [ $$? = 78 ] && exit 78; '*) ;;
    *)
      if [ -L "$CONFIG_DIR/engine-preflight.sh" ] ||
         ! cmp -s "$REPO_DIR/lanes/engine-preflight.sh" "$CONFIG_DIR/engine-preflight.sh" ||
         ! pre="$(timeout -k 2 4 systemctl show -p ExecStartPre --value "$unit")" ||
         ! awk -v hook="$CONFIG_DIR/engine-preflight.sh" -v unit="$unit" '
           index($0, "{ path=/bin/bash ; argv[]=/bin/bash " hook " " unit " ; ignore_errors=no ;") == 1 { ok=1 }
           END { exit !ok }
         ' <<< "$pre"; then
        echo "ERROR: cannot verify the loaded preflight of $unit. Check its overrides, run sudo systemctl daemon-reload and retry ./install.sh." >&2
        return 1
      fi ;;
  esac
  snapshot="$(timeout -k 2 4 systemctl show -p ActiveState,SubState,InvocationID "$unit")" || return 1
  while IFS='=' read -r key value; do
    case "$key" in ActiveState) state=$value ;; SubState) sub=$value ;; InvocationID) invocation=$value ;; esac
  done <<< "$snapshot"
  case "$state" in
    inactive|failed) return 0 ;;
    activating)
      # There is no live start between automatic attempts. The next one
      # runs the new preflight and sees the marker.
      case "$sub" in auto-restart|auto-restart-queued) return 0 ;; *) return 1 ;; esac ;;
    active)
      # Type=simple can be active long before the engine has read the
      # template. Let an already serving engine stay up during an update.
      [ "$sub" = running ] && [ -n "$invocation" ] || return 1
      if [ "$unit" = qwen38-flash.service ]; then
        cmd="$(cat "$CONFIG_DIR/launch-flash.sh")" || return 1
      fi
      local port_arg="--port[[:space:]]+([1-9][0-9]{0,4})([[:space:]']|$)"
      [[ "$cmd" =~ $port_arg ]] || return 1
      port="${BASH_REMATCH[1]}"
      (( port <= 65535 )) || return 1
      local container after
      container="$(unit_pair_listener "$unit" "$port")" || return 1
      status="$(curl -q --noproxy '*' -fsS -m 2 -o /dev/null -w '%{http_code}' "http://127.0.0.1:$port/health" 2>/dev/null)" &&
        [ "$status" = 200 ] &&
        after="$(unit_pair_listener "$unit" "$port")" && [ "$after" = "$container" ] &&
        status="$(timeout -k 2 4 systemctl show -p ActiveState,SubState,InvocationID "$unit")" &&
        [ "$status" = "$snapshot" ] ;;
    *) return 1 ;;
  esac
}
unit_pair_mark(){
  local marker="$CONFIG_DIR/.start-$1/applying" hint stage
  unit_pair_held "$1" || return 1
  # The cockpit can finish its own pending update. An installer or
  # switch also owes the context, wrapper, boot selection or reload.
  if [ ! -d "$marker" ]; then
    [ ! -e "$marker" ] && [ ! -L "$marker" ] || return 1
    # A crash while creating the proof must not leave a partial marker.
    stage="$(mktemp -d -- "$marker.XXXXXXXX")" || return 1
    mkdir -m 700 -- "$stage/installer" || return 1
    if [ -n "$unit_kept_template" ]; then
      mkdir -m 700 -- "$stage/installer/kept-$unit_kept_template" || return 1
    fi
    [ ! -e "$marker" ] && [ ! -L "$marker" ] && mv -T -- "$stage" "$marker" || return 1
    unit_pair_created=1
  fi
  # An existing block may belong to a cockpit retry or identify a kept
  # checkpoint. Do not take it over until the update can actually proceed.
  if ! unit_pair_start_safe "$1"; then
    echo "ERROR: could not verify the start of $1. Let it finish and retry. If its listener cannot be verified, stop that lane first." >&2
    if (( unit_pair_created )); then
      unit_pair_clear "$1" || return 1
      unit_pair_created=0
    fi
    return 1
  fi
  unit_pair_held "$1" || return 1
  if [ -e "$marker/verified" ] || [ -L "$marker/verified" ]; then
    [ -d "$marker/verified" ] && [ ! -L "$marker/verified" ] && [ ! -e "$marker/installer" ] || return 1
    if [ -n "$unit_kept_template" ]; then unit_kept_committed "$marker" || return 1; fi
    # Hand off a committed cockpit pair before changing anything.
    mv -T -- "$marker/verified" "$marker/installer" || return 1
  fi
  [ -d "$marker/installer" ] || mkdir -m 700 -- "$marker/installer" || return 1
  if [ -n "$unit_kept_template" ]; then
    unit_kept_matches "$marker" || return 1
  else
    # A full replacement supersedes the custom installation. Invalidate
    # its retry proof before changing even the first checkpoint config.
    for hint in "$marker/installer"/kept-*; do
      [[ "${hint##*/}" =~ ^kept-[0-9a-f]{64}$ ]] || continue
      [ ! -L "$hint" ] && rmdir -- "$hint" || return 1
    done
  fi
  unit_pair_held "$1"
}
unit_pair_clear(){
  local start="$CONFIG_DIR/.start-$1" marker="$CONFIG_DIR/.start-$1/applying" retired
  unit_pair_held "$1" || return 1
  if [ -n "$unit_kept_template" ]; then
    unit_kept_matches "$marker" || return 1
    # Never leave a custom install blocked without its proof of identity.
    retired="$(mktemp -d -- "$start/.finished.XXXXXXXX")" || return 1
    mv -T -- "$marker" "$retired" || return 1
    marker="$retired"
    rmdir -- "$marker/installer/kept-$unit_kept_template" || return 1
  fi
  rmdir -- "$marker/installer" && rmdir -- "$marker"
}
# The manager can still have the old command even after both files are in
# place. Only retire the marker under the original locks after daemon-reload.
unit_pair_finish(){
  if [ -z "$unit_pair_target" ]; then unit_pair_ready "$1"; return; fi
  if [ "$unit_template_expected" != "$(unit_stage_digest "$unit_pair_target")" ] ||
     { [ -n "${TEMPLATE_DIR:-}" ] && [ "$TEMPLATE_NEXT" != "$(template_stamp "$TEMPLATE")" ]; } ||
     ! unit_pair_clear "$1"; then
    echo "ERROR: could not verify the installed command and template of $1. Rerun ./install.sh before restarting." >&2
    return 1
  fi
  unit_pair_target=""
}
unit_install_template(){
  local marker="$CONFIG_DIR/.start-$UNIT_NAME/applying"
  if [ "$1" = check ] && (( unit_install_context )) && [ "${KEEP_MODEL_VERBATIM:-0}" = 1 ] && [ -z "${TEMPLATE_DIR:-}" ]; then
    unit_kept_template="$(unit_kept_digest)" || return 1
  fi
  if [ -e "$marker" ] || [ -L "$marker" ]; then
    if [ -L "$marker" ] || [ ! -d "$marker" ] || [ "$1" = foreground ] ||
       { [ -z "${TEMPLATE_DIR:-}" ] && ! unit_kept_matches "$marker" && ! unit_kept_committed "$marker"; }; then
      unit_pair_ready "$UNIT_NAME"
      return 1
    fi
  fi
  if [ "$1" = publish ]; then
    if [ -n "$unit_template_target" ]; then
      unit_pair_mark "$UNIT_NAME" || return 1
      unit_pair_target="$unit_template_target"
      # Only a command going live can change the context. A pending
      # selection must leave both of the previous checkpoint files alone.
      if (( unit_install_context )); then
        apply_context_configs || return 1
      fi
    fi
    [ -n "${TEMPLATE_DIR:-}" ] || return 0
    template_put || { echo "ERROR: could not install $TEMPLATE. Retry before starting the model." >&2; return 1; }
    return 0
  fi
  if [ "$#" = 3 ] && { (( unit_install_context )) || [ -n "${TEMPLATE_DIR:-}" ]; }; then
    unit_template_expected="$(unit_pending_digest "$2")" || return 1
    unit_template_target="$3"
  fi
  [ -n "${TEMPLATE_DIR:-}" ] || return 0
  unit_stage_locked && unit_render_check "$CONFIG_DIR/switch-generation" &&
    unit_render_check "$TEMPLATE" && [ "$TEMPLATE_NEXT" = "$(template_stamp "$TEMPLATE_DIR/next")" ] || {
      echo "ERROR: chat template changed during installation. Retry before starting the model." >&2
      return 1
    }
  if [ "$1" = foreground ] && ! cmp -s "$TEMPLATE" "$TEMPLATE_DIR/next"; then
    local marker
    for marker in "$CONFIG_DIR/pending/qwen38-sglang.service"{,.base,.needs}; do
      if [ -e "$marker" ] || [ -L "$marker" ]; then
        echo "ERROR: a 27B update is pending. Finish its Load or rerun ./install.sh before changing the shared template with --no-service." >&2
        return 1
      fi
    done
  fi
}
unit_template_recover(){
  unit_stage_locked && unit_render_check "$CONFIG_DIR/switch-generation" && template_recoverable || return 1
  # The invocation may have been fully installed before a later step
  # failed. Keep that pair. Only restore for the exact original selection.
  if [ ! -f "$TEMPLATE_DIR/next" ] &&
     [ "$unit_template_expected" = "$(unit_stage_digest "$unit_template_target")" ]; then return 0; fi
  unit_render_check "$unit_template_target" && template_restore || return 1
  # The original command was never replaced. After a verified rollback
  # remove only a block we created, never one inherited from an earlier run.
  if (( unit_pair_created )); then
    # The two cached configs have their own recovery procedure. Rolling
    # back the command and template cannot vouch for either of them.
    if (( unit_context_dirty )); then
      echo "ERROR: check the 27B context. Rerun ./install.sh --with-27b with the intended window before loading the model." >&2
      return 0
    fi
    unit_render_check "$unit_template_target" && unit_pair_clear "$UNIT_NAME" || return 1
  fi
}
forget_install_template(){
  [ -n "${TEMPLATE_DIR:-}" ] && [ ! -L "$TEMPLATE_DIR" ] || return 0
  if [ -n "$unit_template_target" ] && (( TEMPLATE_PUBLISH || unit_pair_created )); then
    trap '' HUP TERM INT PIPE
    if ! unit_template_recover; then
      echo "ERROR: check $TEMPLATE and $unit_template_target before restarting. Recovery files kept in $TEMPLATE_DIR" >&2
      return 0
    fi
  fi
  rm -f -- "$TEMPLATE_DIR/previous" "$TEMPLATE_DIR/next" && rmdir -- "$TEMPLATE_DIR" ||
    echo "Could not remove $TEMPLATE_DIR" >&2
  return 0
}
# Pass the expected SHA-256, source, destination and optional -D.
unit_stage_put(){
  local sha=$1 src=$2 dest=$3
  shift 3
  [[ $# == 0 || ( $# == 1 && $1 == -D ) ]] || return 1
  [ -n "$sha" ] && [ "$(unit_stage_digest "$src")" = "$sha" ] &&
    sudo install -m 644 "$@" "$src" "$dest" &&
    [ "$(unit_stage_digest "$dest")" = "$sha" ] || {
      echo "ERROR: could not install the verified stage for $dest" >&2
      return 1
    }
}
# Copy the saved bytes via the same fixed name. Retain the backup on failure.
unit_stage_restore(){
  local saved=$1 sha=$2 stage=$3
  shift 3
  [ -n "$sha" ] && [ "$(unit_stage_digest "$saved")" = "$sha" ] &&
    unit_stage_reset "$stage" && (umask 077; set -C; cat -- "$saved" > "$stage") &&
    unit_stage_put "$sha" "$stage" "$@"
}
# The 27B and Flash switches rewrite the active configuration. Keep a
# private copy until systemd has accepted the new boot selection.
unit_rewrite_put(){
  local source=$1 dest=$2
  rewrite_expected="$(unit_stage_digest "$source")" || return 1
  rewrite_original="$(unit_stage_digest "$dest")" || return 1
  if [ "${dest##*/}" = launch-flash.sh ]; then
    rewrite_mode="$(stat -c %a -- "$dest")" && [[ "$rewrite_mode" =~ ^[0-7]{3}$ ]] || return 1
  fi
  rewrite_wait="$(unit_render_generation "$dest" pending)" || return 1
  rewrite_saved="$(mktemp "$CONFIG_DIR/.switch-backup.XXXXXXXX")" || return 1
  cp -- "$dest" "$rewrite_saved" &&
    [ "$(unit_stage_digest "$rewrite_saved")" = "$rewrite_original" ] &&
    unit_render_check "$dest" || return 1
  rewrite_dest="$dest"
  if [ "${dest##*/}" = launch-flash.sh ]; then
    # Keep local restrictions on who can read or run the launcher.
    install -m "$rewrite_mode" "$source" "$dest" &&
      [ "$(stat -c %a -- "$dest")" = "$rewrite_mode" ] &&
      [ "$(unit_stage_digest "$dest")" = "$rewrite_expected" ] || return 1
  else
    unit_stage_put "$rewrite_expected" "$source" "$dest" || return 1
  fi
}
unit_rewrite_verify(){
  [ -n "${rewrite_dest:-}" ] || return 0
  [ "$(unit_stage_digest "$rewrite_dest")" = "$rewrite_expected" ] &&
    [ "$(unit_render_generation "$rewrite_dest" pending)" = "$rewrite_wait" ]
}
unit_rewrite_restore(){
  [ -n "${rewrite_dest:-}" ] || return 0
  if [ "${rewrite_dest##*/}" = launch-flash.sh ]; then
    [ "$(unit_stage_digest "$rewrite_saved")" = "$rewrite_original" ] &&
      install -m "$rewrite_mode" "$rewrite_saved" "$rewrite_dest" &&
      [ "$(stat -c %a -- "$rewrite_dest")" = "$rewrite_mode" ] &&
      [ "$(unit_stage_digest "$rewrite_dest")" = "$rewrite_original" ]
  else
    [ "$(unit_stage_digest "$rewrite_dest")" != "$rewrite_original" ] || return 0
    unit_stage_restore "$rewrite_saved" "$rewrite_original" "$STAGE_UNIT" "$rewrite_dest"
  fi
}
unit_rewrite_commit(){
  local dest="${rewrite_dest:-}" d="$CONFIG_DIR/pending"
  [ -n "$dest" ] || return 0
  if [ -f "$d/${dest##*/}" ] || [ -f "$d/$TARGET_UNIT_NAME" ]; then
    unit_pending_clear "$dest" || return 1
    if [ "${dest##*/}" = launch-flash.sh ]; then unit_pending_clear "$FLASH_UNIT" || return 1; fi
    echo "the update that waited for this lane was dropped: ${dest##*/} changed since it was rendered; ./install.sh writes it again"
  fi
}
# A failed probe and a disabled unit can both give a nonzero status.
# Require the corresponding state before changing any boot links.
unit_boot_state(){
  local state rc=0
  state="$(LC_ALL=C systemctl is-enabled "$1" 2>/dev/null)" || rc=$?
  case "$rc:$state" in
    0:enabled|1:disabled) printf '%s\n' "$state"; return 0 ;;
    4:not-found|1:masked|1:masked-runtime)
      if [ "${2:-}" = optional ]; then echo disabled; return 0; fi ;;
  esac
  echo "ERROR: cannot confirm the boot state of $1 (status $rc). Check systemctl is-enabled $1." >&2
  return 1
}
# On rollback only, re-read an ambiguous answer once before giving up.
# Both probes must meet the same requirements as at discovery.
unit_boot_recheck(){
  unit_boot_state "$1" || unit_boot_state "$1"
}
# A command can fail after changing the links or succeed without doing it.
# Confirm every write, retry once only on evidence it is still needed.
unit_boot_restore_link(){
  local unit=$1 want=$2 verb=enable state attempt
  if [ "$want" = disabled ]; then verb=disable; fi
  state="$(unit_boot_recheck "$unit")" || return 1
  for attempt in 1 2; do
    [ "$state" != "$want" ] || return 0
    if ! sudo systemctl "$verb" "$unit"; then
      echo "WARNING: systemctl $verb $unit failed during rollback (attempt $attempt of 2). Checking the boot links." >&2
    fi
    state="$(unit_boot_recheck "$unit")" || return 1
  done
  [ "$state" = "$want" ] && return 0
  echo "ERROR: $unit is still $state. Expected $want at boot." >&2
  return 1
}
# Only settle on the new engine if it is definitely enabled. Check all
# participants before touching any more links. Stop if a probe is ambiguous.
unit_boot_fallback(){
  local target=$1 previous
  shift
  [ "$(unit_boot_recheck "$target")" = enabled ] || return 1
  for previous in "$@"; do
    unit_boot_recheck "$previous" >/dev/null || return 1
  done
  for previous in "$@"; do
    [ "$(unit_boot_recheck "$target")" = enabled ] || return 1
    unit_boot_restore_link "$previous" disabled || return 1
  done
  unit_boot_check "$target" "$@"
}
# target, was added, then units enabled before the switch. 0 = restored,
# 1 = incomplete, 2 = only the new engine, 3 = ambiguous. For 2 and 3 keep
# the selected settings, any matching ceiling and the original backups.
unit_boot_undo(){
  local target=$1 added=$2 previous failed=0 engines=0 restored=0 state
  local -a sides=() peers=()
  shift 2
  for previous in "$@"; do
    case "$previous" in
      qwen38-ocr.service|qwen38-clipstral.service) sides+=("$previous"); continue ;;
    esac
    peers+=("$previous")
    engines=$((engines+1))
    if unit_boot_restore_link "$previous" enabled; then
      restored=1
    else
      failed=1
    fi
  done
  if (( added )); then
    # Never remove the only known engine. If we cannot remove the
    # target even after restoring the old links, resolve the conflict.
    if (( engines && ! restored )) || ! unit_boot_restore_link "$target" disabled; then
      state="$(unit_boot_recheck "$target")" || state=unknown
      if [ "$state" = enabled ] && unit_boot_fallback "$target" "${sides[@]}" "${peers[@]}"; then
        echo "ERROR: rollback could not restore the previous boot selection. $target remains enabled. Check boot links and settings before rebooting." >&2
        return 2
      elif [ "$state" != disabled ]; then
        echo "ERROR: boot selection uncertain. Check the systemd links and saved settings before rebooting." >&2
        return 3
      fi
    fi
  fi
  # Never re-enable OCR or Clipstral alongside a newly added Nano.
  for previous in "${sides[@]}"; do
    unit_boot_restore_link "$previous" enabled || failed=1
  done
  return "$failed"
}
# Check the actual state of every unit touched.
unit_boot_check(){
  local target=$1 previous
  shift
  [ "$(unit_boot_state "$target")" = enabled ] || return 1
  for previous in "$@"; do
    [ "$(unit_boot_state "$previous")" = disabled ] || return 1
  done
  return 0
}
unit_stage_check(){
  local now
  unit_stage_locked || return 1
  now="$(unit_pending_snapshot "$1")" || return 1
  if [ "$1" != "${stage_destination:-}" ] || [ "$now" != "${stage_selection:-}" ]; then
    echo "ERROR: the unit or its update changed during the download or render. Retry the Load." >&2
    return 1
  fi
  if [ "$#" -eq 2 ]; then
    if [ ! -f "$2" ] || [ -L "$2" ]; then
      echo "ERROR: not a staged service file: $2" >&2
      return 1
    fi
    unit_pending_candidate "$2" || return 1
  fi
}
# A silent failed probe is not a successful one. Recheck both the unit
# and the waiting bytes even if a new render would have the same base.
unit_pending_probe(){  # installed unit
  local src="${CONFIG_DIR:-$HOME/.config/qwen38}/pending/${1##*/}" sha needs
  sha="$(unit_pending_digest "$src")" || return 1
  unit_pending_candidate "$src" || return 1
  needs="$(unit_needs "$src")" || { echo "ERROR: could not check $src" >&2; return 1; }
  unit_pending_switch "$1" current || return 1
  [ "$sha" = "$(unit_pending_digest "$src")" ] || { echo "ERROR: $src changed during preparation" >&2; return 1; }
  printf '%s' "$needs"
}
unit_pending_rebase(){  # after an intentional rewrite of a verified wait's unit
  local base="${CONFIG_DIR:-$HOME/.config/qwen38}/pending/${1##*/}.base" tmp
  tmp="$(mktemp "$base.XXXXXX")" || return 1
  unit_pending_digest "$1" > "$tmp" && mv -fT "$tmp" "$base" || { rm -f "$tmp"; return 1; }
}
unit_pending_put(){  # rendered file, installed file, optional Flash wrapper (only a marker)
  (
    local d="${CONFIG_DIR:-$HOME/.config/qwen38}/pending" n="${2##*/}" tmp sha
    local rendered staged before marker_sha needs_sha replacing=0
    # A committed custom Load still needs its wait to match the live command
    # until reload and context repair finish. Only a live install can take it over.
    local pair_dir="${CONFIG_DIR:-$HOME/.config/qwen38}/.start-$n/applying" hint
    if [ "$n" = qwen38-sglang.service ] && { [ -e "$pair_dir/verified" ] || [ -L "$pair_dir/verified" ]; }; then
      echo "ERROR: retry the Load of $n to finish the previous update before staging another one." >&2
      return 1
    fi
    rendered="$(unit_pending_digest "$1")" || return 1
    before="$(unit_render_generation "$2")" || return 1
    mkdir -p "$d" || return 1
    tmp="$(mktemp -d "$d/.stage.XXXXXX")" || return 1
    pending_stage_cleanup(){
      if [ -f "$tmp/previous/$n" ] && { [ "$replacing" = 1 ] || [ ! -f "$d/$n" ]; }; then
        echo "ERROR: previous update saved in $tmp/previous. Rerun ./install.sh before loading this lane." >&2
        return 0
      fi
      rm -rf -- "$tmp"
    }
    trap pending_stage_cleanup EXIT
    sha="$(unit_pending_digest "$2")" || return 1
    if [ -n "${3:-}" ]; then
      n=qwen38-flash.service
      install -m 755 "$1" "$tmp/launch-flash.sh" || return 1
      if [ -s "$3" ]; then cp "$3" "$tmp/$n" || return 1; else cp "$1" "$tmp/$n" || return 1; fi
    else
      cp "$1" "$tmp/$n" || return 1
    fi
    staged="$tmp/$n"
    if [ -n "${3:-}" ]; then staged="$tmp/launch-flash.sh"; fi
    unit_needs "$staged" > "$tmp/needs" || return 1
    if [ -n "${PENDING_RUNTIME:-}" ]; then printf '%s\n' "$PENDING_RUNTIME" >> "$tmp/needs" || return 1; fi
    # A timed-out custom install or an interrupted Load retry can leave the
    # proof with the installer. Preserve its wait until a live repair succeeds.
    # An ordinary installer marker without that proof can still queue a repair.
    if [ "$n" = qwen38-sglang.service ]; then
      for hint in "$pair_dir/installer"/kept-*; do
        [[ "${hint##*/}" =~ ^kept-[0-9a-f]{64}$ ]] || continue
        echo "ERROR: the interrupted custom 27B update is kept. Fetch any missing files shown below, then rerun ./install.sh --with-27b before Load." >&2
        cat "$tmp/needs" >&2
        return 1
      done
    fi
    printf '%s\n' "$sha" > "$tmp/base" || return 1
    [ "$rendered" = "$(unit_pending_digest "$staged")" ] || return 1
    cmp -s "$1" "$staged" || return 1
    marker_sha="$(unit_pending_digest "$tmp/$n")" || return 1
    needs_sha="$(sha256sum < "$tmp/needs")" || return 1  # may be empty
    # An older job already past its name check ignores the writer lock.
    # Detect a cleanup or install both before and after the final rename.
    pending_parts_match(){
      [ "$sha" = "$(unit_pending_digest "$1")" ] &&
        cmp -s "$d/$n.base" <(printf '%s\n' "$sha") &&
        [ "$needs_sha" = "$(sha256sum < "$d/$n.needs")" ] &&
        { [ "$staged" = "$tmp/$n" ] || [ "$rendered" = "$(unit_pending_digest "$d/launch-flash.sh")" ]; }
    }
    [ "$before" = "$(unit_render_generation "$2")" ] || return 1
    unit_render_check "$2" || return 1
    # If only the unit changed, publish it with one rename. The old
    # complete wait remains usable right up to that point.
    if [ -f "$d/$n" ] && [ -f "$d/$n.needs" ] && [ -f "$d/$n.base" ] && pending_parts_match "$2"; then
      mv -fT "$tmp/$n" "$d/$n" || return 1
      pending_parts_match "$2" && [ "$marker_sha" = "$(unit_pending_digest "$d/$n")" ] || return 1
      return 0
    fi
    # When the side files also change we must hide the old unit. Keep
    # its complete set together in the private staging directory until
    # the replacement is visible. Never feed an interrupted set to Load.
    if [ -f "$d/$n.needs" ] && [ "$(unit_pending_state "$2")" = current ]; then
      local part
      local -a previous=("$n.needs" "$n.base")
      if [ -n "${3:-}" ]; then previous+=(launch-flash.sh); fi
      mkdir -m 700 "$tmp/previous" || return 1
      for part in "${previous[@]}" "$n"; do
        [ -f "$d/$part" ] && [ ! -L "$d/$part" ] &&
          cp --preserve=mode,timestamps -- "$d/$part" "$tmp/previous/$part" &&
          cmp -s "$d/$part" "$tmp/previous/$part" || return 1
      done
      [ "$before" = "$(unit_render_generation "$2")" ] || return 1
    fi
    # v1.73.3 checks the unit name first, accepts an absent proof and deletes
    # the whole wait on a mismatch. Hide that name before changing anything
    # beside it. Only the last rename makes the new wait visible to a Load.
    rm -f -- "$d/$n" || return 1
    replacing=1
    mv -fT "$tmp/needs" "$d/$n.needs" || return 1
    if [ -n "${3:-}" ]; then mv -fT "$tmp/launch-flash.sh" "$d/launch-flash.sh" || return 1; fi
    mv -fT "$tmp/base" "$d/$n.base" || return 1
    pending_parts_match "$2" || return 1
    mv -fT "$tmp/$n" "$d/$n" || return 1
    pending_parts_match "$2" && [ "$marker_sha" = "$(unit_pending_digest "$d/$n")" ] || return 1
    replacing=0
  )
}
unit_pending_says(){  # $1 where a unit goes: what its unit waiting in $CONFIG_DIR/pending lacks, in one line
  paste -sd ';' "${CONFIG_DIR:-$HOME/.config/qwen38}/pending/$(basename "$1").needs" 2>/dev/null | sed 's/;/; /g'
}
unit_pending_clear(){  # $1 where a unit goes: it is in place, nothing waits for it any more
  # the flash lane's wait is its launch script's (install.sh): its unit, which only runs that script, clears nothing
  [ "$(basename "$1")" = qwen38-flash.service ] && [ -f "${CONFIG_DIR:-$HOME/.config/qwen38}/pending/launch-flash.sh" ] && return 0
  rm -f "${CONFIG_DIR:-$HOME/.config/qwen38}/pending/$(basename "$1")" "${CONFIG_DIR:-$HOME/.config/qwen38}/pending/$(basename "$1").needs" \
        "${CONFIG_DIR:-$HOME/.config/qwen38}/pending/$(basename "$1").base"
}

patch_draft_window(){  # 27B unit, cache, draft repo, draft revision
  if grep -q -- '--context-length 1010000' "$1"; then
    python3 "$(_lanes_dir)/patch-yarn.py" "$2" "$3" "$4" || die "YaRN patch failed on the DFlash2 draft"
  else
    python3 "$(_lanes_dir)/patch-yarn.py" --restore "$2" "$3" "$4" || die "YaRN restore failed on the DFlash2 draft"
  fi
}
# The switch's steps 2, 2a and 2b after its fetch, as one function the switch and the cockpit's
# apply_pending both call, so a checkpoint the Load fetched is patched the same way whichever of
# the two runs them: switch-model.sh calls it with the unit in place, apply_pending
# (patch_waiting_checkpoint) with the unit that waited, once that unit is in place, each with the
# cache that unit mounts. A Load's prepare (prepare-lane.sh) does not call it since v1.53.1. The
# patches are
# idempotent (patch-yarn.py, patch-kv.py and patch-template.py all say so), so a run of both on
# the same checkpoint, as a Load toward another target than the one that served does, changes
# nothing twice.
#   $1 the lane (27b|flash), $2 the switch target (arete and daisyrose say so), $3 the unit or launcher that
#      will serve the checkpoint (read for the 1M window flag), $4 the cache it mounts,
#      $5 the checkpoint's repo, $6 its revision.
patch_served_checkpoint(){  # 27b|flash, target, unit, hf cache, repo, revision, [staged template [mode]]
  # Load renders a private template before the install and patches the
  # checkpoint configs afterwards. A switch keeps its current draft and
  # window. Only apply_pending can put a different draft or window in place.
  # An older checkout silently ignores extra arguments. A Load checks
  # support before rendering a template against a still pending command.
  if [ "$#" = 1 ] && [ "$1" = --modes ]; then echo "template-only config-only"; return; fi
  local lane="$1" choice="$2" unit="$3" hf="$4" repo="$5" rev="$6" out mode="${8-}"
  local -a yarn_args=("$hf" "$repo" "$rev")
  if [ "$choice" = custom ]; then yarn_args+=(--kept); fi
  case "$#:$mode" in
    6:|7:|8:config-only|8:target-config|8:template-only) ;;
    *) die "unknown checkpoint patch mode: $mode" ;;
  esac
  # 2) 1M YaRN patch on the target's cached config.json (27B pair only, and only
  #    if its unit uses it; flash serves its native window)
  if [ "$mode" = template-only ]; then
    [ -n "$7" ] || die "a staged template path is required"
  elif [ "$lane" = "27b" ] && grep -q -- '--context-length 1010000' "$unit"; then
    python3 "$(_lanes_dir)/patch-yarn.py" "${yarn_args[@]}" || die "YaRN patch failed"
  elif [ "$lane" = "27b" ]; then
    # A native unit crashes at load on a YaRN-patched config, and a target this box served
    # while it was in 1m keeps its patch in the cache after the box went back to native
    # (install.sh restores the target it installs, not the others). So the target's config
    # is restored here, idempotently; the restore refuses, before the unit is touched, when
    # a patched config lost its backup (found in review, 2026-09-24).
    echo "unit does not use the 1M context flag: restoring the target's native config if it carries YaRN"
    python3 "$(_lanes_dir)/patch-yarn.py" --restore "${yarn_args[@]}" \
      || die "the target's config carries the 1M YaRN patch and could not be restored"
  fi
  # 2a) Arete's checkpoint declares no KV cache, and served so it gets a bf16 one and about half
  #     the pool: the lane's fp8 declaration goes into its config, as install.sh writes it, and its
  #     unit stays stock's, with no --kv-cache-dtype (patch-kv.py says why). After the window's
  #     configs: a YaRN restore puts back a config saved before the declaration.
  # DaisyRose's checkpoint declares no KV cache either (the same lane's fp8 declaration, in the same place)
  if [ "$mode" != template-only ] && { [ "$choice" = arete ] || [ "$choice" = daisyrose ]; }; then
    python3 "$(_lanes_dir)/patch-kv.py" "$hf" "$repo" "$rev" \
      || die "the fp8 KV cache declaration failed for $repo"
  fi
  if [ "$mode" = config-only ] && [ "$lane" = 27b ]; then
    local draft drev
    draft="$(awk '$1 !~ /^[#;]/ {for (i=1; i<NF; i++) if ($i=="--speculative-draft-model-path") {print $(i+1); exit}}' "$unit")" || die "cannot read the draft model"
    if [ -n "$draft" ]; then
      drev="$(awk '$1 !~ /^[#;]/ {for (i=1; i<NF; i++) if ($i=="--speculative-draft-model-revision") {print $(i+1); exit}}' "$unit")" || die "cannot read the draft revision"
      patch_draft_window "$unit" "$hf" "$draft" "${drev:-main}"
    fi
  fi
  case "$mode" in config-only|target-config) return 0 ;; esac
  # 2b) regenerate the patched chat template FROM the target's own snapshot.
  # The switch renders a private copy until the invocation is ready.
  out="${CONFIG_DIR:-$HOME/.config/qwen38}/chat-template-sglang.jinja"
  [ "$lane" = "flash" ] && out="${CONFIG_DIR:-$HOME/.config/qwen38}/chat-template-flashnext.jinja"
  python3 "$(_lanes_dir)/patch-template.py" "$hf" "${7:-$out}" "$rev" "$repo" \
    || die "template patch failed for $repo"
}
# The lane that serves or loads now, by its unit, whatever starts at boot; nothing when none does. One at most, as each
# lane's unit is in Conflicts= with the others. A lane that loads counts (activating: its preflight waits for the GPU's
# memory, or systemd for the next start of one that failed), and is-active does not see it.
lane_serving(){
  local u
  for u in qwen38-sglang.service qwen38-flash.service qwen38-image.service qwen38-video.service qwen38-kolibri.service qwen38-nemotron.service qwen38-nemotron-super.service qwen38-flash-local.service qwen38-ornith-122b.service qwen38-flash-unsloth.service qwen38-image-h3.service qwen38-transcribe.service qwen38-lfm25.service qwen38-lfm3.service qwen38-inkling.service qwen38-muse-glimmer.service qwen38-qwen4-35b.service qwen38-qwen4-35b-fp8.service qwen38-cyber-frost-35b.service qwen38-deepseek-v41.service qwen38-mistral-5-nano.service; do
    case "$(systemctl show -p ActiveState --value "$u" 2>/dev/null)" in
      active|activating|reloading) echo "$u"; return 0 ;;
    esac
  done
  return 0
}

lane_stopped(){  # $1 unit: true when it ran since the box started and was stopped: its last run ended well, and nothing starts it again
  # Never one that failed (failed, or activating between two starts), nor one the boot has not reached: 0 is systemd's
  # "never since the box started". One stopped before its engine ran (its preflight waiting for the GPU's memory) is failed to
  # systemd, with a signal's result; one that a signal ends by itself is not, as Restart=always starts it again (systemd 255,
  # tried on the reference box on 2026-12-01). A stop on its way ends first.
  local at state n=0
  state="$(systemctl show -p ActiveState --value "$1" 2>/dev/null)"
  while [ "$state" = deactivating ] && [ "$n" -lt 90 ]; do
    sleep 1; n=$((n + 1)); state="$(systemctl show -p ActiveState --value "$1" 2>/dev/null)"
  done
  case "$state:$(systemctl show -p Result --value "$1" 2>/dev/null)" in
    inactive:success) ;;
    failed:signal|failed:timeout) [ "$(systemctl show -p Restart --value "$1" 2>/dev/null)" = always ] || return 1 ;;
    *) return 1 ;;
  esac
  at="$(systemctl show -p InactiveEnterTimestampMonotonic --value "$1" 2>/dev/null | tr -dc '0-9')"
  [ -n "$at" ] && [ "$at" -gt 0 ]
}

beside_port_moved(){  # $1 a unit beside every lane, $2 its port before this run, $3 its port now
  # It goes on answering on the port it started with, and the proxy and the cockpit ask the one its unit names: every request
  # through the proxy was a 503, the card "starting" for good, and Load said it was already serving (review of v1.60.0).
  { [ -n "$2" ] && [ "$2" != "$3" ] && systemctl is-active --quiet "$1" 2>/dev/null; } || return 0
  if sudo systemctl restart "$1"; then echo "its port moved from $2 to $3: restarted there"
  else echo "NOTE: $1 still answers on port $2, and its unit names $3 now: sudo systemctl restart $1"; fi
}

# What every main lane starts with, put in place together in the config folder before its unit names it: the start guard,
# the head of its ExecStart (v1.70.2) and the table of the needs the guard reads beside itself. A file already the same
# keeps its date, which lane_serves_older reads.
# Each is written beside the old one, then put over it in one step: install empties the file it replaces first, and a disk that
# fills would leave the guard every lane starts with cut short.
lane_start_files_put(){
  local f mode
  mkdir -p "$CONFIG_DIR"
  for f in engine-preflight.sh lane-head.sh room.json; do
    cmp -s "$HERE/lanes/$f" "$CONFIG_DIR/$f" && continue
    mode=755; [ "$f" != room.json ] || mode=644
    install -m "$mode" "$HERE/lanes/$f" "$CONFIG_DIR/$f.new" && mv -f "$CONFIG_DIR/$f.new" "$CONFIG_DIR/$f" && continue
    rm -f "$CONFIG_DIR/$f.new"
    die "could not write $CONFIG_DIR/$f (is that disk full?): the one in place is kept"
  done
}

lane_serves_older(){  # $1 unit, $2... its files: true when it serves and one of them is newer than its start
  local unit="$1" started f; shift
  [ "$(systemctl show -p ActiveState --value "$unit" 2>/dev/null)" = active ] || return 1
  started="$(systemctl show -p ExecMainStartTimestamp --value --timestamp=unix "$unit" 2>/dev/null | tr -dc '0-9')"
  [ -n "$started" ] || return 1
  for f in "$@"; do
    [ -e "$f" ] && [ "$(stat -L -c %Y "$f")" -gt "$started" ] && return 0
  done
  return 1
}

stale_since(){  # $1 unit, $2... its files: true when it does not serve, or serves older files than these
  local started
  [ "$(systemctl show -p ActiveState --value "$1" 2>/dev/null)" = active ] || return 0
  started="$(systemctl show -p ExecMainStartTimestamp --value --timestamp=unix "$1" 2>/dev/null | tr -dc '0-9')"
  [ -n "$started" ] || return 0
  lane_serves_older "$@"
}

# The builds of a vLLM lane's image that no installed unit names, once the unit names this run's.
# One image can serve two lanes (the Nemotron lanes', install-nemotron-super.sh says why): a build
# goes when no unit names it any more, and not when its own lane's unit names another, which took
# away the build Super VL's unit still named, and its next Load looped on preparing one already
# built (found in review, 2026-10-16). -w: a tag that is the start of another is not that one.
lane_prune_images(){  # $1 the image's repository (qwen38-nemotron), $2 the build kept ("" for none)
  local img
  for img in $(docker images --format '{{.Repository}}:{{.Tag}}' "$1" 2>/dev/null); do
    [ "$img" = "$2" ] && continue
    if grep -qsFw -- "$img" "$LANES_UNIT_DIR"/qwen38-*.service; then
      echo "image kept: $img, which an installed lane's unit names"
    else
      docker rmi "$img" >/dev/null 2>&1 && echo "image removed: $img"
    fi
  done
  return 0
}

# The flash lane's reduced draft vocabulary, built once into $CONFIG_DIR, by install.sh and by the
# lane's first Load when it is installed on demand (prepare-lane.sh flash). Built inside the
# serving image, so the tokenizer that ranks the ids is the one the served model ships, not
# whatever the host has (the host has no transformers at all). Corpus-free by default: the
# ranking falls back to the tokenizer's own construction order, which is a frequency ranking
# learned over the tokenizer's training corpus. Drop a corpus.jsonl in the config directory (one
# JSON object per line with a "text" field, ideally the model's own output) and it is used as
# the primary ranking instead, which is what the model's drafter actually has to predict.
# Needs REPO_DIR (build-token-map.py) and CONFIG_DIR.
flash_token_map(){  # $1 image, $2 HF cache, $3 repo, $4 revision, $5 size, $6 what to say when no snapshot is there yet
  local image="$1" hf="$2" repo="$3" rev="$4" size="$5" name="token-map-$5.pt" cache corpus=()
  if [ -s "$CONFIG_DIR/$name" ]; then
    echo "reduced draft vocabulary already built: $CONFIG_DIR/$name"
    return 0
  fi
  echo "building the reduced draft vocabulary ($size ids, ~30 s)"
  # the commit a ref names (MODEL_REV=main): snapshots/main never exists, and the map was
  # skipped on every run (found in review, 2026-09-24)
  cache="$hf/hub/models--${repo//\//--}"
  [ -f "$cache/refs/$rev" ] && rev="$(cat "$cache/refs/$rev")"
  if [ ! -d "$cache/snapshots/$rev" ]; then
    echo "NOTE: no snapshot at the pinned revision yet; the draft vocabulary is skipped this run."
    echo "      $6"
    return 0
  fi
  [ -s "$CONFIG_DIR/corpus.jsonl" ] && corpus=(--corpus /out/corpus.jsonl)
  # --init: a job the cockpit stops takes its container with it (switch-model.sh says why)
  docker run --rm --init --entrypoint python3 \
    -v "$hf":/root/.cache/huggingface \
    -v "$CONFIG_DIR":/out \
    -v "$REPO_DIR":/repo:ro \
    "$image" \
    /repo/lanes/build-token-map.py \
      --snapshot "/root/.cache/huggingface/hub/models--${repo//\//--}/snapshots/$rev" \
      --out "/out/$name" --size "$size" "${corpus[@]}" \
    || return 1
}

# A digest pull leaves the image with no tag, and to Docker an image with no tag is
# dangling: `docker image prune` or `docker system prune`, the usual way to win back room
# on a full disk, deletes it, and the lane pulls 30 GB again at its next start (both
# serving images of the reference box were listed dangling, 2026-09-23). A local tag takes
# it out of that set, for both lanes' pins when they are here (install.sh), and for the image
# a lane's first Load pulls (prepare-lane.sh). uninstall.sh knows the name.
pin_tag() {   # $1 lane, $2 image: a digest reference present on this box gets its local tag
  local tag id
  case "$2" in *@sha256:*) ;; *) return 0 ;; esac
  id="$(docker image inspect "$2" --format '{{.Id}}' 2>/dev/null)" || return 0   # not on this box
  tag="qwen38-pinned:$1-$(printf '%s' "${2##*@sha256:}" | cut -c1-12)"
  if [ "$(docker image inspect "$tag" --format '{{.Id}}' 2>/dev/null || true)" = "$id" ]; then
    return 0   # already tagged
  fi
  if docker tag "$2" "$tag"; then
    echo "tagged $tag, so a docker image prune leaves it alone"
  else
    echo "NOTE: could not tag $2; a docker image prune would delete it"
  fi
}
# A lane's own local tags, and only its own: qwen38-pinned:<lane>-<12 hex>. A glob on the lane's
# name and a dash also takes the tags of every lane whose name starts with it: the flash lane's
# install would have untagged the Qwen3.8 Flash-Next FP4-Local lane's image, whose tag starts with flash-
# (found in review, 2026-10-19).
pin_tags_of() {   # $1 lane: its tags, one per line, each with its image id
  docker images --no-trunc --format '{{.Repository}}:{{.Tag}} {{.ID}}' qwen38-pinned 2>/dev/null \
    | grep -E "^qwen38-pinned:$1-[0-9a-f]{12} " || true
}
# A pin that moves leaves its tag behind, and the tag keeps the retired image out of every
# prune: 30 to 39 GB per release that bumps a pin (found in review, 2026-09-24). Once the
# lane's current pin is here and tagged, the lane's other tags go, unless a container still
# uses their image; the image is then merely dangling, and the usual prune reclaims it.
unpin_stale() {   # $1 lane, $2 the image the lane is pinned to now
  local cur tag id
  cur="$(docker image inspect "$2" --format '{{.Id}}' 2>/dev/null)" || return 0
  # the lane's own tags only: flash- is how the Qwen3.8 Flash-Next FP4-Local lane's tags begin too
  pin_tags_of "$1" \
    | while read -r tag id; do
        if [ "$id" = "$cur" ] || [ -n "$(docker ps -aq --filter "ancestor=$id" 2>/dev/null)" ]; then
          continue
        fi
        if docker rmi "$tag" >/dev/null 2>&1; then
          echo "untagged $tag, a pin this release no longer uses: a docker image prune can reclaim it"
        fi
      done
}
pin_untag() {   # $1 lane: its tags go (its uninstall); the image is then merely dangling
  local tag id left unit other
  pin_tags_of "$1" | while read -r tag id; do
    docker rmi "$tag" >/dev/null 2>&1 || continue
    # The Qwen3.8 Flash-Next FP4-Local and Ornith lanes pin one image, each with its own tag: the other lane's
    # tag keeps it, and no prune reclaims it while that lane is installed.
    left="$(docker image inspect "$id" --format '{{range .RepoTags}}{{println .}}{{end}}' 2>/dev/null | grep -m1 '^qwen38-pinned:' || true)"
    if [ -n "$left" ]; then
      echo "untagged $tag: the image stays, $left still names it"
      continue
    fi
    # A lane loaded from the cockpit after the other had pulled the image found it there, and its
    # preparation, which tags, was not run: an installed unit that runs the image by its digest gets
    # its lane's tag now (found in review, 2026-10-22).
    for unit in "${LANES_UNIT_DIR:-/etc/systemd/system}"/qwen38-*.service; do
      other="${unit##*/qwen38-}"; other="${other%.service}"
      [ "$other" != "$1" ] && grep -qsE "@sha256:${tag##*-}[0-9a-f]{52}" "$unit" || continue
      if docker tag "$id" "qwen38-pinned:$other-${tag##*-}" >/dev/null 2>&1; then
        left="qwen38-pinned:$other-${tag##*-}"
        break
      fi
    done
    if [ -n "$left" ]; then
      echo "untagged $tag: the image stays, tagged $left, as the $other lane's unit runs it"
    else
      echo "untagged $tag: a docker image prune can reclaim it"
    fi
  done
  return 0
}

flash_cannot_start(){
  # Prints why this GPU cannot start the flash lane and returns 0, or returns 1. Only the check's
  # status 1 says so (HMM or None, issue #54): any other, a check that is not there or cannot
  # run included, is no answer, and the engine decides as before. Read as "cannot", a missing
  # check stopped the lane for good, with no reason given (found in review, 2026-10-19).
  local why rc=0
  why="$(bash "$REPO_DIR/lanes/flash-ats-check.sh" 2>/dev/null)" || rc=$?
  [ "$rc" -eq 1 ] && [ -n "$why" ] || return 1
  printf '%s\n' "$why"
}

# The image a text lane's launcher (flash) or unit (27B) runs: the word on the line before its
# server command, whatever its form (a digest pin, a tag an operator passed, a local build).
engine_image(){  # $1 the launcher or the unit
  { grep -B1 -m1 -- 'python3 -m sglang.launch_server' "$1" 2>/dev/null || true; } | head -1 | awk '{print $1}'
}
# Whether a checkpoint is whole in a cache: every weights file its lane reads is in the snapshot of the
# revision, since a file appears there only once its blob is whole (a link to a blob gone is not). The same
# answer as the cockpit's registry.snapshot_complete and ckpt-fetch.py's complete, which tests/test_ckpt_whole.py
# holds on every pinned layout: this read the indexes of a snapshot's first level alone, under one name, and a
# whole MiniMax-H3 partition or Qwen-Image 2.1 Turbo read as missing at every update since v1.52.0 (2026-11-30).
ckpt_cached(){  # $1 = the repo's cache folder, $2 = the revision (a commit or a ref name), [$3 = the patterns of what
                # its lane serves of it (ckpt_served): all of it without]
  python3 - "$1" "$2" "${3:-}" <<'PY'
import fnmatch, json, pathlib, re, sys
repo, rev, allow = pathlib.Path(sys.argv[1]), sys.argv[2], sys.argv[3].split()
# what a lane loads that nothing of its repository names: Inkling 2 Mini's draft head
# dealignai's Qwen4 checkpoint carries a copy of the draft in dflash2/, fetched with it though no unit loads it (v1.64.5)
UNINDEXED = {"models--thinkingmachines--Inkling-2-Mini": "mtp.safetensors",
             "models--dealignai--Qwen4-35B-A3B-UNCENSORED-NVFP4": "dflash2/model.safetensors"}
ref = repo / "refs" / rev
if not re.fullmatch(r"[a-f0-9]{40}", rev) and ref.is_file():
    rev = ref.read_text().strip()
snap = repo / "snapshots" / rev
def covered(p):
    return not allow or any(fnmatch.fnmatchcase(p.relative_to(snap).as_posix(), a) for a in allow)
def served(name):
    return [p for p in snap.rglob(name) if covered(p)]
def shards(index):
    return [index.parent / s for s in set(json.loads(index.read_text())["weight_map"].values())]
try:
    if repo.name == "models--mistralai--NemoChonk-Nano-95B-A7B-Preview":
        files = shards(snap / "consolidated.safetensors.index.json")
        expected = {snap / f"consolidated-{i:05d}-of-00004.safetensors" for i in range(1, 5)}
        matching = set(files) == expected
        files.extend(snap / name for name in ("params.json", "tekken.json", "LICENSE.md"))
        if snap.name == "8b1fcd46eae2d962c3ccdab0d1dc929990ac2a07" and matching:
            sizes = (3010, 19998636842, 19978548978, 19998712196, 3314684526,
                     5169469, 3908, 33528416)
            all_files = sorted(files + [snap / "consolidated.safetensors.index.json"])
            matching = tuple(f.stat().st_size for f in all_files) == sizes
        sys.exit(0 if matching and all(f.is_file() and f.stat().st_size for f in files) else 1)
    elif (snap / "model.safetensors.index.json").is_file():
        files = shards(snap / "model.safetensors.index.json")
    elif (snap / "model_index.json").is_file():
        # a diffusion repository: its weights are in the folders that hold a config.json, at any depth, behind an
        # index of either name, or in one file; a part of a split asks for the others until its index, which comes
        # after them, names them
        files = [f for index in served("*.safetensors.index.json") for f in shards(index)]
        # and what model_index.json names by itself (MiniMax-H3-Image's fused heads)
        files += [f for n in re.findall(r'"([^"\\]+\.safetensors)"', (snap / "model_index.json").read_text())
                  for f in [snap / n] if covered(f)]
        for config in served("config.json"):
            if config.parent != snap:
                files += sorted(config.parent.rglob("*.safetensors")) or [config.parent / "its weights"]
        for part in served("*.safetensors"):
            m = re.fullmatch(r"(.+)-\d{5}-of-(\d{5})\.safetensors", part.name)
            if m and not (part.parent / (m[1] + ".safetensors.index.json")).is_file():
                files += [part.parent / f"{m[1]}-{i:05d}-of-{m[2]}.safetensors" for i in range(1, int(m[2]) + 1)]
    else:
        files = [snap / "model.safetensors"]
    if repo.name in UNINDEXED:
        files.append(snap / UNINDEXED[repo.name])
except (OSError, ValueError, KeyError, TypeError, AttributeError):
    files = []
sys.exit(0 if files and all(f.exists() for f in files) else 1)
PY
}
# The patterns of what a lane serves of its repository, as its fetch asks for them, when not all of it: a full pull
# of the rest may have begun beside it. MiniMax-H3's partition (--model-variant), and the folders of MiniMax-H3-Image
# its installer lists. Nothing for a repository served whole.
ckpt_served(){  # $1 the repository, [$2 the variant its unit serves]
  case "$1" in
    MiniMaxAI/MiniMax-H3) if [ "${2:-}" = ref2va ]; then echo 'Ref2VA/*'; else echo 'FL2VA/*'; fi ;;
    MiniMaxAI/MiniMax-H3-Image) sed -n 's/^ALLOW="\(.*\)"$/\1/p' "$(_lanes_dir)/install-image-h3.sh" 2>/dev/null || true ;;
  esac
}
# Whether a snapshot folder is whole, when the unit names the folder itself rather than its repository:
# every shard its index names is in it. A folder a lane loads holds the same index (the image-h3 lane's
# text_encoder/ does), so a begun fetch of it reads as not whole, as ckpt_cached reads a begun checkpoint.
ckpt_snap_cached(){  # $1 = a snapshot folder
  python3 - "$1" <<'PY'
import json, pathlib, sys
snap = pathlib.Path(sys.argv[1])
try:
    shards = set(json.loads((snap / "model.safetensors.index.json").read_text())["weight_map"].values())
except (OSError, ValueError, KeyError, TypeError, AttributeError):
    shards = set()
sys.exit(0 if shards and all((snap / s).exists() for s in shards) else 1)
PY
}
# The Hugging Face cache the first of these units or launchers mounts (-v <cache>:/root/.cache/
# huggingface), nothing when none does; and the nearest folder of a path that exists, where df and
# stat can look. One reading each for every script: they were copied into a dozen places, a fix to
# one missing from the next (found in review, 2026-10-16).
unit_hf_cache(){  # $1... units or launchers; one slash at a time, as a unit rendered from a home with a
  # trailing slash wrote "//" and the home is spelled without it now (install.sh, 2026-10-22). The cache's
  # path may hold a space (a HOME with one): read whole, to the colon that ends it, quotes off (sixth review
  # of v1.52.0, 2026-11-19, GLM 5.3: [^ :]+ stopped at the space and the cache read truncated)
  # A lane mounting only its checkpoint can declare HF_HOME in its unit.
  { grep -hoE -- '-v [^:]+:/root/\.cache/huggingface|^Environment=HF_HOME=/.*' "$@" 2>/dev/null || true; } \
    | head -1 | sed -e 's/^Environment=HF_HOME=//' -e 's/^-v //' -e 's|:/root/\.cache/huggingface$||' -e 's/^"//' -e 's/"$//' | tr -s /
}
# The window one request of a llama.cpp unit gets (v1.48): the -c of its engine, which its requests at once share with
# -kvu (one request may take it whole), or which holds a window for each of its -np requests without it. Read in the
# unit's lines, its comments left out. Nothing when it names no -c.
llamacpp_window(){  # $1 a unit file
  local cmd c np
  cmd="$({ grep -v '^[[:space:]]*#' "$1" 2>/dev/null || true; } | tr '\n' ' ')"
  c="$(printf '%s\n' "$cmd" | { grep -oE -- ' -c [0-9]+' || true; } | awk 'NR == 1 {print $2}')"
  [ -n "$c" ] || return 0
  np="$(printf '%s\n' "$cmd" | { grep -oE -- ' -np [0-9]+' || true; } | awk 'NR == 1 {print $2}')"
  case " $cmd " in *" -kvu "*) ;; *) [ -z "$np" ] || [ "$np" -le 1 ] || c=$((c / np)) ;; esac
  printf '%s\n' "$c"
}
# The target of the Unsloth GGUF lane a unit serves (v1.49), by the folder of Unsloth's repository its engine's -m names
# (read in the unit's lines, its comments left out), as the lane's installer pins the first part of each target:
# flash-unsloth-iq3 in FLASH_UNSLOTH_IQ3_PART1's folder (UD-IQ3_XXS), flash-unsloth in FLASH_UNSLOTH_PART1's
# (UD-Q4_K_XL). Nothing for a unit that names neither, or none. One reading for the installer, which keeps the target
# its unit serves, and for the switch and install.sh, which name it to the clients.
flash_unsloth_target(){  # $1 a unit file, $2 install-flash-unsloth.sh
  local m pair dir
  m="$({ grep -v '^[[:space:]]*#' "$1" 2>/dev/null || true; } | tr '\n' ' ' | { grep -oE -- '[[:space:]]-m [^ ]+' || true; } \
       | awk 'NR == 1 {print $2}')"
  [ -n "$m" ] || return 0
  for pair in "FLASH_UNSLOTH_IQ3_PART1 flash-unsloth-iq3" "FLASH_UNSLOTH_PART1 flash-unsloth"; do
    dir="$(sed -n "s|^${pair% *}=\"\\([^/\"]*\\)/.*|\\1|p" "$2" 2>/dev/null | head -1)"
    case "$m" in */"$dir"/*) [ -z "$dir" ] || { printf '%s\n' "${pair#* }"; return 0; } ;; esac
  done
  return 0
}
# The Qwen4 35B-A3B checkpoint a unit names (read in its lines, its comments left out): qwen4-35b-uncensored when its
# --model-path is dealignai's, as install-qwen4-35b.sh pins it, qwen4-35b for any other; nothing for no unit. One reading
# for install.sh, which names it to the clients, and for the lane's installer, which keeps it (review of v1.64.5).
qwen4_35b_target(){  # $1 a unit file, $2 install-qwen4-35b.sh
  local unc
  [ -f "$1" ] || return 0
  unc="$(sed -n 's/^QWEN4_35B_UNC_REPO="\([^"]*\)"$/\1/p' "$2" 2>/dev/null | head -1)"
  if [ -n "$unc" ] && { grep -v '^[[:space:]]*#' "$1" 2>/dev/null || true; } | grep -qF -- "--model-path $unc --revision"; then
    echo qwen4-35b-uncensored
  else
    echo qwen4-35b
  fi
}
# Its size at the end of an install, for that checkpoint: its checkpoint and draft, and its image at its pull's peak, as
# its installer counts them (QWEN4_35B_GB or QWEN4_35B_UNC_GB, and IMAGE_GB).
qwen4_35b_size(){  # $1 qwen4-35b or qwen4-35b-uncensored, $2 install-qwen4-35b.sh
  local var=QWEN4_35B_GB w i
  [ "$1" = qwen4-35b-uncensored ] && var=QWEN4_35B_UNC_GB
  w="$(sed -n "s/^$var=\"\([0-9][0-9]*\)\"$/\1/p" "$2" 2>/dev/null | head -1)"
  i="$(sed -n 's/^IMAGE_GB=\([0-9][0-9]*\)$/\1/p' "$2" 2>/dev/null | head -1)"
  echo "$(( ${w:-0} + ${i:-0} )) GB"
}
# Two lanes offer an opt-in alternative for slow file-backed transfers. Keep an installed
# choice on a refresh (including a Muse profile switch). The input selects fixed template
# lines only, never shell text. Detect the actual option, ignoring examples in comments.
lane_weight_mode(){  # $1 name, $2 explicit value, $3 installed unit
  case "$2" in
    default|eager) echo "$2"; return 0 ;;
    "") ;;
    *) die "$1 takes default or eager" ;;
  esac
  if [ "${QWEN38_RECOMMENDED:-0}" = 1 ] || [ ! -f "$3" ]; then echo default; return 0; fi
  # The refresh plan and the installer must agree, including a pending unit's base hash.
  python3 -IB "$(_lanes_dir)/conformity.py" weight-mode --config-dir "$CONFIG_DIR" "$1" "$3"
}
lane_weight_reuse(){  # $1 name, $2 installed unit, stdin holds the proposed unit
  # A later release may change the model revision, assistant or image, even on a plain update.
  python3 -IB "$(_lanes_dir)/conformity.py" weight-mode --config-dir "$CONFIG_DIR" --check-eager "$1" "$2"
}

# The Muse Glimmer 1.5 30B checkpoint a unit names, and the disk its lane takes for one, read as the Qwen4 lane's two are:
# muse-glimmer-derisked when its --model-path is Blackfrost AI's, muse-glimmer for any other, nothing for no unit; and the
# checkpoint with its assistant, and its image while it is pulled (IMAGE_GB, in GiB), in GB of 10^9 bytes, rounded up.
muse_glimmer_target(){  # $1 a unit file, $2 install-muse-glimmer.sh
  local derisked
  [ -f "$1" ] || return 0
  derisked="$(sed -n 's/^MUSE_DERISKED_REPO="\([^"]*\)"$/\1/p' "$2" 2>/dev/null | head -1)"
  if [ -n "$derisked" ] && { grep -v '^[[:space:]]*#' "$1" 2>/dev/null || true; } | grep -qF -- "--model-path $derisked --revision"; then
    echo muse-glimmer-derisked
  else
    echo muse-glimmer
  fi
}
# The window of a request the unit in place names, in tokens (its choice, clients/oc-muse-glimmer.py): the clients' names say it.
muse_glimmer_window(){  # $1 a unit file, $2 oc-muse-glimmer.py
  local w m t=""
  read -r w m < <(python3 -IB "$2" --installed "$1" 2>/dev/null) || true
  read -r t _ < <(python3 -IB "$2" --pair "${w:-1m}" "${m:-shared}" 2>/dev/null) || true
  echo "${t:-1048576}"
}
muse_glimmer_size(){  # $1 muse-glimmer or muse-glimmer-derisked, $2 install-muse-glimmer.sh
  local var=MUSE_GB w i
  [ "$1" = muse-glimmer-derisked ] && var=MUSE_DERISKED_GB
  w="$(sed -n "s/^$var=\"\([0-9][0-9]*\)\"$/\1/p" "$2" 2>/dev/null | head -1)"
  i="$(sed -n 's/^IMAGE_GB=\([0-9][0-9]*\)$/\1/p' "$2" 2>/dev/null | head -1)"
  echo "$(( ${w:-0} + (${i:-0} * 1073741824 + 999999999) / 1000000000 )) GB"
}
# The target the Unsloth GGUF lane declares as its default: the one line of its installer that sets it (v1.49.0),
# read by install.sh once and by its clients' block through the same door (independent review of v1.49.0).
flash_unsloth_default(){  # $1 install-flash-unsloth.sh
  { sed -n 's/^FLASH_UNSLOTH_DEFAULT="\([a-z0-9-]*\)"$/\1/p' "$1" 2>/dev/null || true; } | head -1   # (the installer may be absent: a pipefail run must not die on the empty answer)
}
# Whether the pinned MiniMax-H3 revision already holds the text encoder's 14 shards whole in any of
# its three text_encoder folders (the root's, FL2VA's or Ref2VA's: the same blobs), so a fetch of
# text_encoder/ only links what is there. $1 the snapshot folder of the pinned revision. One reading
# for the lane's installer and the switch: two copies of this heredoc meant a rename by MiniMax
# fixed one and left the other re-downloading 63 GiB (found in review of v1.50).
h3_encoder_cached(){  # $1 snapshot dir
  python3 -I - "$1" <<'PY'
import json, pathlib, sys
snap = pathlib.Path(sys.argv[1])
for d in (snap / "text_encoder", snap / "FL2VA" / "text_encoder", snap / "Ref2VA" / "text_encoder"):
    try:
        shards = set(json.loads((d / "model.safetensors.index.json").read_text())["weight_map"].values())
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        continue
    if shards and all((d / s).exists() for s in shards):
        sys.exit(0)
sys.exit(1)
PY
}

existing(){  # $1 a path
  local p="$1"; while [ ! -e "$p" ]; do p="$(dirname "$p")"; done; printf '%s\n' "$p"
}

# Whether an SGLang unit's DFlash draft is whole in its cache. A draft can be named as a repo and
# revision (the 27B), or as an absolute snapshot path in the container (Muse Glimmer).
draft_in_cache(){  # $1 the unit
  local repo rev hf snap f needs
  repo="$({ grep -oE -- '--speculative-draft-model-path [^ ]+' "$1" 2>/dev/null || true; } | head -1 | cut -d' ' -f2)"
  [ -n "$repo" ] || return 0   # no draft named: its image is all the lane needs
  rev="$({ grep -oE -- '--speculative-draft-model-revision [^ ]+' "$1" || true; } | head -1 | cut -d' ' -f2)"
  hf="$(unit_hf_cache "$1")"
  hf="${hf:-${HF_CACHE:-$HOME/.cache/huggingface}}"
  case "$repo" in
    /root/.cache/huggingface/*)
      needs="$(unit_path_needs "$repo" "$hf")"
      [ -z "$needs" ]
      return ;;
  esac
  snap="$hf/hub/models--${repo//\//--}"
  [ -n "$rev" ] || rev=main
  if [ -f "$snap/refs/$rev" ]; then rev="$(cat "$snap/refs/$rev")"; fi
  [ -f "$snap/snapshots/$rev/config.json" ] || return 1
  for f in "$snap/snapshots/$rev"/*.safetensors; do [ -e "$f" ] && return 0; done
  return 1
}
# Room on the disk that holds a path, in GB: the nearest folder of it that exists.
free_gb_at(){  # $1 a path
  { df -BG --output=avail "$(existing "$1")" 2>/dev/null || true; } | tail -1 | tr -dc '0-9'
}

# The video lane's runtime writes two caches of its own at its first start, reused after, on the
# disk of $HOME and outside the lane's folder: copies of 52 transformed DiT weights (fused q/k/v,
# reordered rows) as file mappings, 11.2 GiB, and the video decoder's weights converted to its
# decode dtype, 4.5 GiB (reference box, 2026-09-25). One line each, folder|GiB still needed|what
# (what is already there comes off): install-video.sh counts them with the runtime, and
# switch-model.sh with the checkpoint, on the disk each lands on.
video_first_start_caches(){
  local p d gb what have n
  for p in "$HOME/.cache/sglang/diffusion/host_spill|12|the runtime's transformed weights" \
           "$HOME/.cache/sgl_diffusion/decode_dtype_store|5|the decoder's converted weights"; do
    IFS='|' read -r d gb what <<< "$p"
    have="$({ du -s --apparent-size -B1 "$d" 2>/dev/null || true; } | cut -f1)"
    n=$(( (gb * 1073741824 - ${have:-0}) / 1073741824 )); [ "$n" -ge 0 ] || n=0
    printf '%s|%s|%s\n' "$d" "$n" "$what"
  done
}

# The room a diffusion lane's runtime asks of its folder's disk, whole GiB: its installer's number when it
# is to build, 1 when it is built at the wheel and the commit pinned (the wheel's note is written once the
# whole runtime is in), where an update builds nothing. It was asked whole at every update (2026-11-30).
runtime_room_gb(){  # $1 the lane's folder, $2 its wheel, $3 its SGLang commit, $4 the GiB of a build
  if [ -x "$1/venv/bin/python" ] && [ "$(cat "$1/sglang-wheel" 2>/dev/null)" = "$2" ] \
     && [ "$(git -C "$1/sglang" rev-parse HEAD 2>/dev/null)" = "$3" ]; then echo 1; else echo "$4"; fi
}

# The room a text lane's checkpoint asks of its cache's disk, with its caches, whole GiB still
# needed, as install.sh counts it: 1 when the target is whole in the cache, else 45 for a 27B
# target (its DFlash2 draft in it) and 180 for flash, what the cache holds of the repo off, 10 at
# least. The switch checks it (switch-model.sh), and so does a first Load before its first
# download (prepare-lane.sh). A flash checkpoint already whole was asked 54 here and 10 by
# install.sh, and a first Load after a Download from Library was refused for want of room it
# did not need (found in review, 2026-10-15). A whole one was then asked 10, with nothing to come
# (the caches it writes are in CONFIG_DIR): on a disk with 2 GiB left, no Load of a lane already
# there passed (2026-11-30).
ckpt_room_gb(){  # $1 flash|27b, $2 the HF cache, $3 the repo, $4 its revision
  local n=45 have dir="$2/hub/models--${3//\//--}"; [ "$1" = flash ] && n=180
  if ckpt_cached "$dir" "${4:-main}"; then echo 1; return 0; fi
  have="$({ du -s --apparent-size -B1 "$dir/blobs" 2>/dev/null || true; } | cut -f1)"
  n=$(( n - ${have:-0} / 1073741824 )); [ "$n" -ge 10 ] || n=10
  echo "$n"
}
# What a first Load downloads, summed on each disk before the first byte: "path|GiB|what" each.
# Each part checked its own room as it came, so a disk with room for the image and the
# checkpoint and not for the PLE table beside them took 150 GB, then stopped (found in review,
# 2026-10-15); install.sh sums its parts on each disk too. The refusal names the disk by the
# folders of its parts: "on one disk" left a box with two to guess which (the same review).
room_per_disk(){
  local -A need=() free=() what=() at=()
  local part path gb w p dev
  for part in "$@"; do
    IFS='|' read -r path gb w <<< "$part"
    [ "${gb:-0}" -gt 0 ] || continue
    p="$(existing "$path")"
    dev="$(stat -L -c %d "$p")"
    need[$dev]=$(( ${need[$dev]:-0} + gb )); free[$dev]="$(free_gb_at "$path")"
    what[$dev]="${what[$dev]:+${what[$dev]}; }$gb for $w"; at[$dev]="${at[$dev]:+${at[$dev]} and }$path"
  done
  for dev in "${!need[@]}"; do
    [ "${free[$dev]:-0}" -ge "${need[$dev]}" ] \
      || die "need ~${need[$dev]} GiB free on the disk of ${at[$dev]} for this first Load (${what[$dev]}); found ${free[$dev]:-unknown} GiB. Free some space, then Load the lane again: what came already is kept."
  done
}

# ── What a box fresh from its first-boot setup lacks, put right where a script needs it ──────────
# The docker group. NVIDIA's first-boot setup puts the account it creates in adm, sudo, audio, dip,
# plugdev, users and lpadmin, never docker (its oobe-admin, DGX OS 7.6.0 on an ASUS GX10), and the
# daemon's socket is root:docker 0660: the engines, the cockpit and these scripts run their
# containers as that account. The one-liner stopped at its first check on every new box, and its
# fix told a desktop user to log out (found on an ASUS GX10, 2026-10-20). An account added to the
# group has it from its next login on; a terminal opened before, the install's own included, keeps
# the groups of its login, and the scripts run from it come through docker_session.

# A script started again by docker_relaunch ignores again what it ignored before: sg sets SIGHUP,
# SIGINT, SIGQUIT and the terminal-stop signals back to their defaults in the run it starts, and a
# run under nohup lost its SIGHUP there (measured, 2026-10-20).
for _sig in ${QWEN38_SIG_IGNORED:-}; do
  case "$_sig" in HUP|INT|QUIT|TSTP|TTIN|TTOU) trap '' "$_sig" ;; esac
done
unset _sig

docker_in_session(){  # this process has the docker group
  local line gid
  line="$(getent group docker 2>/dev/null)" || return 1
  gid="${line#*:*:}"; gid="${gid%%:*}"
  case " $(id -G) " in *" $gid "*) return 0 ;; esac
  return 1
}

docker_in_group(){  # the account is in the docker group, as its next login will have it
  case " $(id -nG "$(id -un)" 2>/dev/null) " in *" docker "*) return 0 ;; esac
  return 1
}

# docker_relaunch_ok CMD...: docker_relaunch below can start CMD again here: not done already; sg,
# env, setsid and /proc there; the account's own group with a name (sg takes no number); the account
# named in the docker group's own member list (an account a directory service puts in the group
# without it is asked a group password by sg); no word of CMD, of the paths of sg and env, of the
# account's group, or of a value to hand back past sg, holding a character sg's `sh -c` would read as
# its own; and sg going to docker without a password, tried with no terminal to ask one on. sg takes
# the members from /etc/gshadow, which usermod writes as well: an account added to /etc/group alone,
# by hand, is asked the group's password there, and the run ended on "Invalid password." (measured
# with Ubuntu 24.04's login 1:4.13, 2026-10-21).
docker_relaunch_ok(){
  local v line own
  [ -z "${QWEN38_DOCKER_RELAUNCHED:-}" ] || return 1
  command -v sg >/dev/null 2>&1 && command -v env >/dev/null 2>&1 && command -v setsid >/dev/null 2>&1 \
    && [ -r "/proc/$$/environ" ] || return 1
  own="$(id -gn "$(id -un)" 2>/dev/null)" || return 1
  line="$(getent group docker 2>/dev/null)" || return 1
  case ",${line##*:}," in *",$(id -un),"*) ;; *) return 1 ;; esac
  for v in "$(command -v sg)" "$(command -v env)" "$own" "$@"; do
    case "$v" in ''|*[!A-Za-z0-9._/:=@+,-]*) return 1 ;; esac
  done
  while IFS= read -r -d '' v; do
    case "${v%%=*}" in
      GCONV_PATH|GETCONF_DIR|GLIBC_TUNABLES|HOSTALIASES|LD_*|LOCALDOMAIN|LOCPATH|MALLOC_*|NIS_PATH|NLSPATH|RESOLV_HOST_CONF|RES_OPTIONS|TMPDIR|TZDIR)
        case "$v" in *[!A-Za-z0-9._/:=@+,-]*) return 1 ;; esac ;;
    esac
  done < "/proc/$$/environ"
  # tried once: docker_relaunch asks this function again, and sg's answer holds for the run
  [ -n "${_docker_sg_tried:-}" ] && return 0
  setsid -w "$(command -v sg)" docker -c true < /dev/null > /dev/null 2>&1 || return 1
  _docker_sg_tried=1
  return 0
}

# docker_relaunch WHY CMD...: CMD again, with the groups a new login has, for the rest of this run:
# sg to docker, then to the account's own group, which a lone `sg docker` leaves in docker's place (the
# units take it for their Group=; measured on the reference box, 2026-10-20). sg runs CMD as a child
# it waits for and passes its exit status back (measured): the run is then the child of the second sg
# and the grandchild of the first, both waiting with SIGINT and SIGHUP ignored, so it stops by its
# process group (Ctrl+C, systemd, the cockpit), and a kill of the first PID stops only that sg. CMD
# gets the environment this process started with: what it exported since is taken out, what it
# changed is set back. The start's values it left as they were pass in the environment, never in a
# command line; those it changed are set back as env's arguments, and the variables the C library
# takes from a setuid program's environment (TMPDIR and the like), handed back after sg, go into its
# `sh -c` line: neither is a key the scripts read. The signals this process ignores
# are ignored again (lanes.sh, above), and WHY is said to the run it starts (QWEN38_DOCKER_RELAUNCHED).
# Returns 1, having run nothing, where docker_relaunch_ok says no or a step here fails: the callers
# then say the way out.
docker_relaunch(){
  local why="$1" sg envp own n v back="" ign="" mask sig
  local -a start=() fix=()
  local -A at_start=()
  shift
  docker_relaunch_ok "$@" || return 1
  sg="$(command -v sg)" && envp="$(command -v env)" && own="$(id -gn "$(id -un)")" || return 1
  mapfile -d '' -t start < "/proc/$$/environ" 2>/dev/null || return 1
  for v in "${start[@]}"; do
    n="${v%%=*}"
    case "$n" in ''|[0-9]*|*[!A-Za-z0-9_]*) continue ;; esac
    at_start[$n]="${v#*=}"
    case "$n" in
      GCONV_PATH|GETCONF_DIR|GLIBC_TUNABLES|HOSTALIASES|LD_*|LOCALDOMAIN|LOCPATH|MALLOC_*|NIS_PATH|NLSPATH|RESOLV_HOST_CONF|RES_OPTIONS|TMPDIR|TZDIR)
        back="$back $v" ;;
    esac
  done
  while IFS= read -r n; do
    [ -n "${at_start[$n]+x}" ] || fix+=(-u "$n")
  done < <(compgen -e)
  for n in "${!at_start[@]}"; do
    case "$n" in _|SHLVL|PWD|OLDPWD) continue ;; esac
    if [ "${!n-}" != "${at_start[$n]}" ] || ! printenv "$n" >/dev/null; then
      fix+=("$n=${at_start[$n]}")
    fi
  done
  mask="$(awk '/^SigIgn:/ {print $2}' "/proc/$$/status" 2>/dev/null)" || mask=0
  for sig in 1:HUP 2:INT 3:QUIT 20:TSTP 21:TTIN 22:TTOU; do
    [ $(( 0x${mask:-0} >> (${sig%%:*} - 1) & 1 )) -eq 0 ] || ign="$ign ${sig#*:}"
  done
  exec "$envp" "${fix[@]}" QWEN38_DOCKER_RELAUNCHED="$why" QWEN38_SIG_IGNORED="${ign# }" \
    "$sg" docker -c "exec $sg $own -c 'exec $envp$back $*'"
}

# docker_session CMD...: the account is in the docker group and this process is not (its terminal
# was opened before the account joined): CMD again with the group, as from a new login. Otherwise
# nothing: a docker that refuses for another reason says so where it is reached.
docker_session(){
  docker_in_session && return 0
  docker_in_group || return 0
  if docker_relaunch_ok "$@"; then
    echo "Docker: $(id -un) is in the docker group, and this terminal was opened before it joined; going on with the group (no need to log out)."
    docker_relaunch session "$@" || true
  fi
  die "Docker: this terminal was opened before $(id -un) joined the docker group, and this run cannot start again with it here. Log out and back in (or open a new SSH session), then the same command again."
}

# docker_grant CMD...: docker answers, or this run makes it answer and runs CMD again. A refusal on
# the system's socket (root:docker) of an account outside the group is put right with sudo, said
# before sudo runs: where it asks for the password, a person can stop there. A run that cannot start
# again here (docker_relaunch_ok) still gets the account added, and says to log in again instead of
# going on. DOCKER_GRANT=no (a run that uses no sudo) says how instead. A daemon that is not running,
# a refusal anywhere else (DOCKER_HOST, a context, a rootless Docker), an account sudo refuses or that
# a directory service keeps: each stops with its own way out. No docker command at all is left to the
# caller's own check.
docker_grant(){
  local err who
  command -v docker >/dev/null 2>&1 || return 0
  err="$(docker info 2>&1 >/dev/null)" && return 0
  who="$(id -un)"
  case "$err" in
    */run/docker.sock*) ;;
    *) die "docker does not answer: $(printf '%s' "$err" | tr '\n' ' ' | cut -c1-300)" ;;
  esac
  case "$err" in
    *[Pp]"ermission denied"*) ;;
    *"daemon is running"*|*"docker daemon running"*|*"Cannot connect to the Docker daemon"*)
      die "Docker is installed, but its service is not running. Run sudo systemctl enable --now docker, then the same command again." ;;
    *) die "docker does not answer: $(printf '%s' "$err" | tr '\n' ' ' | cut -c1-300)" ;;
  esac
  [ "$(stat -L -c %G /run/docker.sock 2>/dev/null)" = docker ] \
    || die "docker refuses $who on /run/docker.sock, which is not the docker group's ($(stat -L -c '%U:%G %a' /run/docker.sock 2>/dev/null)): $(printf '%s' "$err" | head -1 | cut -c1-200)"
  docker_in_session \
    && die "docker refuses $who on /run/docker.sock, although this process has the docker group: $(printf '%s' "$err" | head -1 | cut -c1-200)"
  docker_session "$@"
  if [ "${DOCKER_GRANT:-yes}" = no ]; then
    die "Docker: $who is not in the docker group, which the engines run their containers through (the box's first-boot setup leaves it out), and this run uses no sudo. Run sudo usermod -aG docker $who, log out and back in, then the same command again."
  fi
  echo "Docker: $who is not in the docker group, which the engines and the cockpit run their containers through (the box's first-boot setup leaves it out)."
  echo "Docker: adding it now, with sudo. A member of that group can run any container, which makes it root on this machine (SECURITY.md)."
  sudo usermod -aG docker "$who" \
    || die "Docker: $who could not be added to the docker group. Run sudo usermod -aG docker $who, log out and back in, then the same command again."
  docker_in_group \
    || die "Docker: usermod said yes, and $who is still not in the docker group (an account of a directory service?). Have it added there, log in again, then the same command again."
  if docker_relaunch_ok "$@"; then
    echo "Docker: $who is in the docker group now; this run goes on with it (no need to log out)."
    docker_relaunch granted "$@" || true
  fi
  die "Docker: $who is in the docker group now, and this run cannot start again with it here. Log out and back in (or open a new SSH session), then the same command again."
}

# docker_snap_engine: what says the Docker engine this account reaches is the Snap package, on
# stdout, and 1 when it is not. Its data root and the paths of its runtimes say it, not which docker
# binary or service the box has: a box with Docker CE beside the Snap engine reached the Snap one
# (issue #58, 2026-10-21).
docker_snap_engine(){
  local root runtimes r
  root="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || true)"
  case "$root" in /var/snap/docker/*) echo "its data in $root"; return 0 ;; esac
  runtimes="$(docker info --format '{{range $k, $v := .Runtimes}}{{$v.Path}} {{end}}' 2>/dev/null || true)"
  for r in $runtimes; do case "$r" in /snap/*) echo "a runtime at $r"; return 0 ;; esac; done
  return 1
}
# host_nvidia_toolkit: the NVIDIA Container Toolkit installed on the host as Ubuntu packages, as DGX
# OS installs it. dpkg-query's lines are read whole before they are looked at: piped into grep -q,
# which ends at the first match, dpkg-query died writing the next one (SIGPIPE, 141), and under
# install.sh's pipefail the check said "not installed" now and then, which let a Snap engine through
# the guard of issue #58 (found by the CI run of v1.39.0, 2026-10-23; its test failed then in 1 run
# of 60 on the reference box).
host_nvidia_toolkit(){
  local st
  st="$(dpkg-query -W -f='${Status}\n' nvidia-container-toolkit nvidia-container-toolkit-base 2>/dev/null || true)"
  grep -qx 'install ok installed' <<< "$st"
}
# docker_engine_line: the engine this account reaches, in one line, for a failure to show
docker_engine_line(){
  printf 'Docker %s, data in %s, endpoint %s, runtimes %s' \
    "$(docker info --format '{{.ServerVersion}}' 2>/dev/null || echo '?')" \
    "$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || echo '?')" \
    "$(docker context inspect --format '{{.Endpoints.docker.Host}}' 2>/dev/null || echo '?')" \
    "$(docker info --format '{{range $k, $v := .Runtimes}}{{$k}}={{$v.Path}} {{end}}' 2>/dev/null || echo '?')"
}

# host_packages WHY PKG...: Ubuntu packages a lane builds or runs with, which the caller found
# missing, installed with sudo, named first. Only where sudo can ask (a terminal) or need not (a
# ticket): the cockpit's Loads have neither, so install.sh puts these in while its terminal is there
# (DGX OS 7.6.0 has neither python3-dev nor ffmpeg; found on an ASUS GX10, 2026-10-20). Once per run:
# the lanes' installers that install.sh calls do not try again. apt is told it has no one to ask
# (needrestart asked in the terminal), or, where sudo says it may not set those variables (a rule for
# apt-get alone), run without them. A sudo that refuses the account or its password is not asked
# again. apt waits up to five minutes for another package manager, and a lock still held then is said
# rather than waited for again. Lists too old for the archive are refreshed once. sudo and apt speak
# English here (LC_ALL=C), whatever the account's language, so that their words can be read. Returns
# 1 when they could not be installed, saying the command: the caller's own check then says what is
# missing.
host_packages(){
  local why="$1" rc out
  shift
  [ "$#" -gt 0 ] || return 0
  [ -z "${QWEN38_HOST_PACKAGES_TRIED:-}" ] || return 1
  export QWEN38_HOST_PACKAGES_TRIED=1
  if ! sudo -n true 2>/dev/null && ! { : < /dev/tty; } 2>/dev/null; then
    echo "NOTE: missing on this box, for $why: $*. No terminal is here for sudo to ask its password: run sudo apt-get install -y $* yourself." >&2
    return 1
  fi
  echo "Installing $* for $why, missing on this box (sudo apt-get install -y $*)."
  out="$(mktemp)"
  local -a apt=(sudo DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l apt-get -o DPkg::Lock::Timeout=300 -q -y)
  if LC_ALL=C "${apt[@]}" install "$@" 2> "$out"; then rm -f "$out"; return 0; else rc=$?; fi
  cat "$out" >&2
  # sudo itself said no (a wrong password three times, an account outside sudoers): never asked again
  if [ "$rc" -eq 1 ] && grep -q -E "incorrect password|password is required|not in the sudoers|not allowed to (run|execute)" "$out"; then
    rm -f "$out"
    echo "NOTE: sudo refused; run sudo apt-get install -y $* yourself." >&2
    return 1
  fi
  if [ "$rc" -eq 1 ] && grep -q "not allowed to set" "$out"; then
    apt=(sudo apt-get -o DPkg::Lock::Timeout=300 -q -y)
    if LC_ALL=C "${apt[@]}" install "$@" 2> "$out"; then rm -f "$out"; return 0; fi
    cat "$out" >&2
  fi
  if grep -q -E "Could not get lock|Unable to acquire the dpkg frontend lock" "$out"; then
    rm -f "$out"
    echo "NOTE: another package manager held apt's lock; run sudo apt-get install -y $* once it is done." >&2
    return 1
  fi
  rm -f "$out"
  "${apt[@]}" update || true
  if "${apt[@]}" install "$@"; then return 0; fi
  echo "NOTE: apt-get could not install $*; run sudo apt-get install -y $* yourself." >&2
  return 1
}

# run_mark CONFIG_DIR: while this run lasts, a file that tells the cockpit an update runs
# ($CONFIG_DIR/install-running.<pid>.json: the pid, its start time as /proc has it, when it started,
# and the release this clone is). A long update showed the banner that asks to run the installer,
# under the installer running (an ASUS Ascent GX10, 2026-10-21: an update of 1 h 45, 144 GB of
# video). The cockpit believes the file while this very process lives (the same pid with the same
# start time: a pid used again is not it), and forget_run_mark, run by the caller's EXIT trap,
# takes it away however the run ends; the next run removes one a run killed outright left. A file
# that cannot be written leaves the run as it was.
RUN_MARK=""
run_mark(){
  local f="$1/install-running.$$.json"
  mkdir -p "$1" 2>/dev/null || return 0
  python3 -I - "$$" "$f" "${REPO_DIR:-.}/CHANGELOG.md" <<'PY' 2>/dev/null && RUN_MARK="$f"
import json, os, re, sys, time
def start_of(pid):  # the 22nd field of /proc/<pid>/stat, after the name in parentheses
    with open(f"/proc/{pid}/stat") as f:
        stat = f.read()
    return stat[stat.rindex(")") + 2:].split()[19]
pid, out, changelog = int(sys.argv[1]), sys.argv[2], sys.argv[3]
start, to = start_of(pid), None
try:
    with open(changelog, encoding="utf-8") as f:
        for line in f:
            m = re.match(r"^## (v\d+\.\d+(?:\.\d+)?)\b", line)
            if m:
                to = m.group(1)
                break
except OSError:
    pass
with open(out + ".tmp", "w") as f:
    json.dump({"pid": pid, "start": start, "started": int(time.time()), "to": to}, f)
os.replace(out + ".tmp", out)
# and the files of runs gone without their trap (a SIGKILL, a power cut): what no process is now
d = os.path.dirname(out)
for name in os.listdir(d):
    m = re.fullmatch(r"install-running\.(\d+)\.json", name)
    if not m or os.path.join(d, name) == out:
        continue
    try:
        with open(os.path.join(d, name)) as f:
            theirs = str(json.load(f)["start"])
        if start_of(int(m.group(1))) == theirs:
            continue
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        pass
    try:
        os.remove(os.path.join(d, name))
    except OSError:
        pass
PY
  return 0
}
forget_run_mark(){ [ -z "$RUN_MARK" ] || rm -f -- "$RUN_MARK"; return 0; }
# runs_beside CONFIG_DIR: what runs on this box now that an install would cut or meet half way, one a line: another install
# (its mark, run_mark), a Load or a Download of this account (switch-model.sh, prepare-lane.sh), which the cockpit's restart
# at the end of an install stops with the cockpit's other jobs.
runs_beside(){
  python3 -I - "$1" "$$" <<'PY' 2>/dev/null || true
import json, os, re, sys
def stat_of(pid):  # the fields of /proc/<pid>/stat after the name in parentheses: the 4th is the parent, the 22nd the start
    with open(f"/proc/{pid}/stat") as f:
        s = f.read()
    return s[s.rindex(")") + 2:].split()
mine, pid = set(), int(sys.argv[2])
while pid > 1:                      # this run and what started it: a Load that runs the installer is not beside it
    mine.add(pid)
    try:
        pid = int(stat_of(pid)[1])
    except (OSError, ValueError, IndexError):
        break
for name in sorted(os.listdir(sys.argv[1]) if os.path.isdir(sys.argv[1]) else []):
    m = re.fullmatch(r"install-running\.(\d+)\.json", name)
    if not m or int(m.group(1)) in mine:
        continue
    try:
        with open(os.path.join(sys.argv[1], name)) as f:
            started = str(json.load(f)["start"])
        if stat_of(int(m.group(1)))[19] == started:
            print(f"another install (pid {m.group(1)})")
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        pass
for d in os.listdir("/proc"):
    if not d.isdigit() or int(d) in mine:
        continue
    try:
        if os.stat(f"/proc/{d}").st_uid != os.getuid():
            continue
        with open(f"/proc/{d}/environ", "rb") as f:     # another home's Load is another box's, the suite's
            home = next((e[5:].decode(errors="replace") for e in f.read().split(b"\0") if e.startswith(b"HOME=")), None)
        if home is not None and os.path.realpath(home) != os.path.realpath(os.environ.get("HOME") or "/"):
            continue
        with open(f"/proc/{d}/cmdline", "rb") as f:
            argv = [a.decode(errors="replace") for a in f.read().split(b"\0")[:-1]]
    except OSError:
        continue
    # a script that runs, by its name or by a shell, not one an editor has open; and what prepare-lane.sh becomes
    names = [os.path.basename(a) for a in argv]
    i = next((k for k, a in enumerate(argv) if k and not a.startswith("-")), 0) if names[:1] and names[0] in ("bash", "sh", "dash") else 0
    if names[i:i + 1] and (names[i] in ("switch-model.sh", "prepare-lane.sh")
                           or (re.fullmatch(r"install-[a-z0-9-]+\.sh", names[i]) and "--prepare" in argv)):
        print(f"{' '.join([names[i], *argv[i + 1:i + 3]])} (pid {d})")
PY
}
# The mount point /etc/fstab has over $1 that is not mounted now; nothing when there is none. A cache on a disk that did not
# mount is an empty folder of the system disk, and an update fetched every weight again under the mount point (2026-11-30).
unmounted_disk_of(){
  local p m
  p="$(realpath -m -- "$1")"
  while read -r _ m _; do
    case "$m" in /|none|swap|"") continue ;; esac
    m="$(printf '%b' "${m//\\/\\0}")"          # fstab writes a space \040
    case "$p/" in "${m%/}"/*) mountpoint -q -- "$m" || { echo "$m"; return 0; } ;; esac
  done < <(grep -vE '^[[:space:]]*(#|$)' "${QWEN38_FSTAB:-/etc/fstab}" 2>/dev/null)
  return 0
}

# A diffusion lane's own sockets (v1.40.6): torch's TCPStore listens on every interface whatever its rendezvous
# address (port 30005), and gloo's and NCCL's bootstrap took the box's LAN address until the unit pinned it to lo
# (the reference box, 2026-10-30, no firewall). A bind on a loopback address, any 127.* or localhost, gets the unit's
# IP filter, IPAddressDeny=any with IPAddressAllow=localhost: the lane talks to loopback alone. A bind past loopback
# serves others on purpose and gets no filter. Printed: the deny list ("any"), or nothing.
lane_ip_deny(){  # $1 the lane's bind
  case "$1" in 127.*|localhost) echo any ;; *) echo "" ;; esac
}

# Shared by install, update and removal. A personal wrapper may mention
# the clone directory too. Check the header for this specific command.
our_launcher(){
  local path="$1" first second marker last
  [ -f "$path" ] && [ ! -L "$path" ] || return 1
  [ "$(stat -c %s -- "$path")" -le 65536 ] || return 1
  { IFS= read -r -n 32 first && IFS= read -r -n 160 second; } < "$path" || return 1
  marker="# ${path##*/} launcher installed by dgx-spark-qwen38"
  [[ "$first" == '#!/bin/bash' && ( "$second" == "$marker" || "$second" == "$marker:"* ) ]] || return 1
  # In particular, do not silently restore --yolo or --auto when a user
  # followed the launcher's advice and removed automatic approval.
  last="$(tail -n 1 -- "$path")" || return 1
  case "${path##*/}" in
    oc) [[ "$last" == 'exec "$OPENCODE_BIN" "$@" --yolo' || "$last" == 'exec "$OPENCODE_BIN" "$@" --auto' ]] ;;
    claude-local) [[ "$last" == 'exec python3 -I "'*'/claude-local.py" "$@"' ]] ;;
    *) return 1 ;;
  esac
}

# Both launchers use this to distinguish an interactive project (including
# ./models) or run from a command that rejects the approval flag. On 2.x,
# ordinary lookups can start the managed service and resume interrupted turns.
oc_launch_mode(){
  local arg parent="" other=approve lookup=private
  for arg in "$@"; do
    case "$arg" in
      --) other=plain; break ;;
      --auto|--auto=*|--no-auto|--no-auto=*|--yolo|--yolo=*|--no-yolo|--no-yolo=*) echo plain; return ;;
      --server|--server=*|--standalone|--standalone=*|--no-standalone|--no-standalone=*) lookup=plain ;;
    esac
  done
  while [ "$#" -gt 0 ]; do
    case "$1" in
      # Both majors accept explicit boolean values. OpenCode 1.x also
      # accepts camelCase aliases. Leave the caller's arguments in order.
      --standalone|--print-logs|--printLogs|--pure)
        shift
        case "${1-}" in true|false|1|0|yes|no|on|off) shift ;; esac ;;
      --standalone=*|--print-logs=*|--printLogs=*|--pure=*|--no-standalone|--no-print-logs|--no-printLogs|--no-pure) shift ;;
      --log-level=*|--logLevel=*|--server=*|--help=false|--version=false|--no-help|--no-version) shift ;;
      --log-level|--logLevel|--server) [ "$#" -ge 2 ] || { echo plain; return; }; shift 2 ;;
      -h|--help|--help=*|-v|--version|--version=*|--completions|--completions=*|--wizard) echo plain; return ;;
      session|debug|auth|mcp) [ -z "$parent" ] || break; parent=$1; shift ;;
      *) break ;;
    esac
  done
  case "$parent:${1-}" in
    :models|:stats|session:list|auth:list|mcp:list|debug:agents|debug:config) echo "$lookup" ;;
    session:*|auth:*|mcp:*|debug:*) echo plain ;;
    :providers|:agent|:plugin|:plug|:acp|:serve|:upgrade|:update|:uninstall) echo plain ;;
    :api|:machine|:pair|:service|:reload|:completion|:db|:export|:import|:github|:pr|:attach|:web|:mini) echo plain ;;
    *) echo "$other" ;;
  esac
}

# The direct command when a user manages their own oc. Select the local
# config explicitly, with no switch granting permission to run tools.
oc_manual_command(){
  local binary=opencode config
  printf -v config %q "$CONFIG_DIR/opencode.json"
  if [ -x "$HOME/.opencode/bin/opencode" ]; then printf -v binary %q "$HOME/.opencode/bin/opencode"; fi
  if [ "${OC_SERVE_MAJOR:-1}" = 2 ]; then
    echo "OPENCODE_CONFIG=$config OPENCODE_DISABLE_CLAUDE_CODE_PROMPT=1 $binary"
  else
    echo "OPENCODE_CONFIG=$config ${OC_OUT_CAP:+OPENCODE_EXPERIMENTAL_OUTPUT_TOKEN_MAX=$OC_OUT_CAP }$binary"
  fi
}

# Write beside the launcher, never through an existing link. A failed
# write leaves the installed command intact. Only replace our own file.
write_launcher(){
  local path="$1" tmp
  tmp="$(mktemp -- "$path.tmp.XXXXXXXX")" || return 1
  if cat > "$tmp"; then
    if our_launcher "$path"; then
      if chmod --reference="$path" "$tmp" && chmod +x "$tmp" && mv -fT -- "$tmp" "$path"; then return 0; fi
    elif [ ! -e "$path" ] && [ ! -L "$path" ]; then
      if chmod +rwx "$tmp" && mv -nT -- "$tmp" "$path" && [ ! -e "$tmp" ]; then return 0; fi
    fi
  fi
  rm -f -- "$tmp"
  return 1
}
