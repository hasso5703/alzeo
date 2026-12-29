#!/usr/bin/env bash
# Before an engine starts: the memory the last one held has to be back.
#
# A crashed engine normally hands its memory back within seconds (measured on the reference
# box, 2026-10-01: the 27B's 92 GB back 2 to 5 s after its scheduler died, and systemd
# relaunches 15 s after the container exits). sglang#40948 is the other case: the driver
# kept a dead engine's memory, the next start piled its allocations on top of it, the driver
# logged NV_ERR_NO_MEMORY and its lock seized, and the whole machine froze until a power
# cycle, 9.5 h later. Waiting longer does not help there; not starting does. So this waits,
# bounded, and refuses a start only when that is what it finds:
#   - GPU memory still held by what is left of an engine: an SGLang or a vLLM process, a
#     llama.cpp lane's llama-server (in its own container), or a process the driver still lists
#     and the system no longer has;
#   - memory the driver keeps that no process accounts for: on this unified-memory machine
#     a GPU allocation is in none of the kernel's own categories, so MemTotal minus all of
#     them is what the driver holds (1.1 GiB with no engine and a desktop session, the
#     engine's size plus 1 to 3 GiB with one, measured);
#   - a driver that does not answer nvidia-smi.
# Anything else never blocks a start, another program's GPU memory included (the journal
# names it): the engine sizes its pool to what it finds, as it always did. The engine of a lane beside
# every lane on the GPU (the OvisOCR3 lane's SGLang, v1.62) is another program while its container runs:
# it serves, beside the lane that starts.
#
# A lane beside every lane runs this with "beside": another lane's engine serves then, so no live process
# is a remnant; a process the driver still lists and the system no longer has, the memory no process
# accounts for and a driver that does not answer still refuse its start.
#
# One attempt waits at most 60 s, plus one nvidia-smi call of at most 12 s and, when the driver
# lists a llama-server or an SGLang or vLLM process, one docker call of at most 7 s: systemd kills
# a start step after TimeoutStartSec, 90 s on every engine unit, and the waiting goes on
# across attempts, since each unit starts again 15 s after a failed one. The lines it
# writes start with "preflight:", and the cockpit reads them to say why a lane is not up.
#
# A main lane also runs it with "room", inside its ExecStart and before its engine (v1.70.2): see the room mode below.
# For a vLLM lane without a measured need: vLLM asks for a fixed share
# of the memory, MemTotal x --gpu-memory-utilization to the byte, and stops at once when it finds less available
# (vllm/v1/worker/utils.py, "Free memory on device ... is less than desired GPU memory utilization"; on GB10 it reads
# what is free as MemAvailable, by psutil). The guard above lets other programs' memory through, as SGLang sizes its pool
# to what it finds, so such a start died and systemd started it again every 15 s, for good. Room reads the share in the
# unit's own command, the one a Load wrote, adds what the engine's own processes take before they measure, waits a little
# for memory still coming back, and refuses with exit 78, which the units do not restart, and a "lacks room" line the
# cockpit shows, with what holds the memory. Kolibri's vLLM 0.29.0, Nemotron's nightly 77154ca6 and the b12x fork of
# FP4-Local and Ornith raise at that check. An engine whose extensible KV cache skips it and sizes itself to what it finds
# (Mistral 5 Nano's and LFM3's vLLM, where it is on by default) would start under its share: the Nano did, and pushed
# another program's memory to swap (2026-12-24), so its unit runs room too; LFM3, not measured, does not.
#
# usage: engine-preflight.sh <unit name> [beside|room|room-measured]
set -u
# a decimal comma from awk (mawk under fr_FR) read as a string past every bound below, and a start was refused
export LC_ALL=C
LANE="${1:-engine}"
MODE="${2:-}"
case "$MODE" in ""|beside|room|room-measured) ;; *) echo "preflight: usage: engine-preflight.sh <unit name> [beside|room|room-measured]" >&2; exit 2 ;; esac
WAIT_S="${QWEN38_PREFLIGHT_WAIT_S:-60}"
HELD_MIB_MAX="${QWEN38_PREFLIGHT_HELD_MIB:-2048}"
ORPHAN_GIB_MAX="${QWEN38_PREFLIGHT_ORPHAN_GIB:-16}"
MEMINFO="${QWEN38_PREFLIGHT_MEMINFO:-/proc/meminfo}"
SMI="${QWEN38_PREFLIGHT_SMI:-nvidia-smi}"
PROC="${QWEN38_PREFLIGHT_PROC:-/proc}"
STEP_S="${QWEN38_PREFLIGHT_STEP_S:-2}"
SMI_TIMEOUT_S="${QWEN38_PREFLIGHT_SMI_TIMEOUT_S:-10}"
# room: what the engine's own processes take before vLLM measures (its API server and engine core, their imports and the
# CUDA context and docker: 2.0 to 2.4 GiB on the reference box between this point of a start and the vLLM engine's own
# measure, 117.5 or 117.1 then 115.1 GiB available, 2026-12-23, and the rest for the other images; an engine that would
# pass with less than that left gives the box under 1 GiB once it holds its share), how long memory still coming back is
# waited for (after the wait above), and the systemctl that shows the unit's command
ROOM_EXTRA_MIB="${QWEN38_PREFLIGHT_ROOM_EXTRA_MIB:-3072}"
ROOM_WAIT_S="${QWEN38_PREFLIGHT_ROOM_WAIT_S:-600}"   # up to 10 min, then refused
ROOM_SAY_S="${QWEN38_PREFLIGHT_ROOM_SAY_S:-30}"     # how often the wait says its numbers
ROOM_FLOOR_MIB="${QWEN38_PREFLIGHT_ROOM_FLOOR_MIB:-3072}"    # the cockpit's memory floor (cockpit.py MEM_FLOOR_GIB)
ROOM_MARGIN_MIB="${QWEN38_PREFLIGHT_ROOM_MARGIN_MIB:-1024}"   # what a measured lowest point moves from one start to the next
SYSTEMCTL="${QWEN38_PREFLIGHT_SYSTEMCTL:-systemctl}"
# The llama.cpp lanes' containers, and the docker that says their ids (2026-11-12; every lane
# of that engine since 2026-11-19, the transcribe lane's included): read in the units' directory,
# where each llama.cpp lane's unit runs the files' check (llamacpp-files.sh, the marker the
# uninstall reads too, llamacpp-lane.sh) and names its container (--name), so a lane added is
# covered with no list to forget. QWEN38_PREFLIGHT_REGISTRY names lane_registry.py instead, for
# the tests: each lane the registry calls llamacpp, its unit's name without ".service".
# QWEN38_PREFLIGHT_LLAMACPP_CONTAINER overrides both with one container, for a test.
llamacpp_containers(){
  local reg u out
  if [ -n "${QWEN38_PREFLIGHT_LLAMACPP_CONTAINER:-}" ]; then
    printf '%s\n' "$QWEN38_PREFLIGHT_LLAMACPP_CONTAINER"; return 0
  fi
  # the registry only when a caller names it (the tests): the script looks for nothing beside itself, as the side
  # lanes run it from a view of the config folder that shows it alone (tests/test_side_lanes_config_read_only.py)
  reg="${QWEN38_PREFLIGHT_REGISTRY:-}"
  if [ -n "$reg" ] && [ -f "$reg" ] && command -v python3 >/dev/null 2>&1; then
    out="$(python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1])
import lane_registry as r
print(" ".join(r.LANES[l]["unit"][:-len(".service")] for l in r.lanes(engine="llamacpp")))' \
      "${reg%/*}" 2>/dev/null)" && [ -n "$out" ] && { printf '%s\n' "$out"; return 0; }
  fi
  for u in $(grep -lsF 'llamacpp-files.sh' "${QWEN38_PREFLIGHT_UNITS_DIR:-/etc/systemd/system}"/qwen38-*.service 2>/dev/null); do
    grep -hoE -- '--name qwen38-[a-z0-9-]+' "$u" 2>/dev/null | awk '{print $2}'
  done | sort -u
}
LLAMACPP_CONTAINERS="$(llamacpp_containers)"
# The containers of the lanes beside every lane that run an engine on the GPU: the OvisOCR3 lane's (install-ocr.sh's
# CONTAINER). QWEN38_PREFLIGHT_BESIDE_CONTAINER names another, for a test.
BESIDE_CONTAINERS="${QWEN38_PREFLIGHT_BESIDE_CONTAINER:-qwen38-ocr}"
DOCKER="${QWEN38_PREFLIGHT_DOCKER:-docker}"
DOCKER_TIMEOUT_S="${QWEN38_PREFLIGHT_DOCKER_TIMEOUT_S:-5}"

# The id of each llama.cpp lane's container and of each lane beside's, one "{{.Name}} {{.Id}}" line each, in one docker
# call; a container docker does not know says nothing. gpu_holders keeps them in llamacpp_ids.
llamacpp_container_ids(){
  local out line name id
  # a container docker does not know answers on stderr and a non-zero status, with the others'
  # lines still on stdout: what it said is kept, not wiped. A docker killed by timeout (rc 124
  # or 137: it did not answer within DOCKER_TIMEOUT_S, a pull or a prune, what a Load runs) said
  # nothing at all: what it would have said is unknown, and no id is read from it, so no live
  # engine is ever counted "beside" for lack of an answer (2026-12-03).
  out="$(timeout -k 2 "$DOCKER_TIMEOUT_S" "$DOCKER" inspect -f '{{.Name}} {{.Id}}' $LLAMACPP_CONTAINERS $BESIDE_CONTAINERS 2>/dev/null)" || true
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    name="${line%% *}"; name="${name#/}"
    id="${line#* }"
    case "$id" in ''|*[!0-9a-f]*) continue ;; esac
    llamacpp_ids["$name"]="$id"
  done <<< "$out"
}

# True when the process $1 runs in one of the llama.cpp lanes' containers, whose id its cgroup
# names. Told by its name alone, a llama-server of another program on the GPU (one of the user's
# own) held every lane's start back after 60 s (code review of v1.48.0, 2026-11-12). The ids are
# asked once a pass, and only when the driver lists a llama-server; a docker that does not
# answer says none is ours. No process of these lanes outlives its container docker knows:
# docker drops a container (--rm, rm -f) only once its exit event says its main process, llama-server,
# was reaped, and refuses to while that process still runs, and the kernel kills the other processes of
# a PID namespace when its first one exits, reaping that one only after them (moby daemon/kill.go,
# delete.go and monitor.go at docker 29.6.2, the box's, read 2026-11-12).
ours_llamacpp() {
  local c
  if [ "${llamacpp_asked:-}" != 1 ]; then
    llamacpp_container_ids; llamacpp_asked=1
  fi
  for c in $LLAMACPP_CONTAINERS; do
    [ -n "${llamacpp_ids[$c]:-}" ] && grep -qF -- "${llamacpp_ids[$c]}" "$PROC/$1/cgroup" 2>/dev/null && return 0
  done
  return 1
}

# True when the process $1 runs in the container of a lane beside every lane, whose id its cgroup names: that lane's engine,
# which serves (the same docker call as ours_llamacpp's, asked once a pass). A docker that did not answer leaves the ids
# empty, and empty ids say no "beside": beside_engine serves the main lanes' preflight only (remnant leaves early in mode
# beside), and there a live SGLang or vLLM holding memory stays a remnant, the guard waits and asks docker again on the
# next pass, and never lets a start through on an unknown (2026-12-03).
beside_engine() {
  local c
  if [ "${llamacpp_asked:-}" != 1 ]; then
    llamacpp_container_ids; llamacpp_asked=1
  fi
  for c in $BESIDE_CONTAINERS; do
    [ -n "${llamacpp_ids[$c]:-}" ] && grep -qF -- "${llamacpp_ids[$c]}" "$PROC/$1/cgroup" 2>/dev/null && return 0
  done
  return 1
}

# The name docker gives the container whose id is $1 ("/qwen38-sglang"), in cname: "" for a container it does not know,
# "?" when it did not answer (a pull or a prune it is busy with, its daemon gone). Asked once a pass for each id, kept in
# gpu_holders' container_names: called as is, never in a $( ), which would lose what it keeps. One that did not answer in
# time is not asked again in that pass: at 7 s an id, a few engines outlasted the unit's start timeout, and the guard was
# killed before it said why (review of v1.71.0).
container_name() {
  local out="" rc=124
  if [ -z "${container_names[$1]+x}" ]; then
    if [ -z "${container_names[silent]:-}" ]; then
      out="$(timeout -k 2 "$DOCKER_TIMEOUT_S" "$DOCKER" inspect -f '{{.Name}}' "$1" 2>&1)"; rc=$?
      case "$rc" in 124|137) container_names[silent]=1 ;; esac
    fi
    if [ "$rc" = 0 ] && [[ "$out" == /* ]]; then container_names[$1]="${out%%$'\n'*}"
    elif [[ "${out,,}" == *"no such object"* ]]; then container_names[$1]=""   # docker 29.0 dropped its capital
    else container_names[$1]="?"
    fi
  fi
  cname="${container_names[$1]}"
}

# True when the process $1 is one of Alzeo's engines: in a lane's container (qwen38-*), in a native lane's unit
# (/system.slice/qwen38-*.service), or in a container docker no longer knows; and, prudence, whenever it cannot tell:
# its cgroup unread, docker not answering, a layout it does not know (code review of v1.70.2). False for the user's own
# (v1.70.2): a user session or service, a system service of theirs, a container docker names otherwise; a vLLM or an
# SGLang of theirs held every lane's start back after 60 s, then again every 15 s, for good, with advice to reboot that
# changed nothing. It is another program now, named in the journal, and the room check decides.
ours_engine() {
  local cg id name cname=""
  cg="$(tail -n 1 "$PROC/$1/cgroup" 2>/dev/null)"
  case "$cg" in 0::*) cg="${cg#0::}" ;; esac   # cgroup v2; a v1 line keeps its "N:controllers:" and stays prudent below
  [ -n "$cg" ] || return 0
  case "$cg" in
    /system.slice/qwen38-*.service|/system.slice/qwen38-*.service/*) return 0 ;;
    # another container runtime's (podman, containerd, CRI-O), which docker never knew: Alzeo's lanes run on docker alone
    */libpod-*|*/cri-containerd-*|*:cri-containerd:*|*/crio-*) return 1 ;;
  esac
  # a container, whatever the layout docker gives it (docker-<id>.scope, /docker/<id>, a cgroup-parent, cgroup v1, a
  # rootless docker's under the user's slice): by its name. One docker does not know is what a lane left behind, except
  # under the user's slice, where it is another docker's: the user's own rootless one, beside the one that runs the lanes
  id="$(grep -oE '[0-9a-f]{64}' <<< "$cg" | tail -1)"
  if [ -n "$id" ]; then
    container_name "$id"; name="$cname"
    case "$name" in "?"|/qwen38-*) return 0 ;; "") case "$cg" in /user.slice/*) return 1 ;; esac; return 0 ;; *) return 1 ;; esac
  fi
  case "$cg" in
    /user.slice/*|/system.slice/*.service|/system.slice/*.service/*) return 1 ;;
  esac
  return 0
}

# True when the process $1 (its comm $2, its command line $3) is what is left of an engine. Beside, a live process is the
# lane that serves: only one the system no longer has is.
remnant() {
  [ ! -d "$PROC/$1" ] && return 0
  [ "$MODE" = beside ] && return 1
  if [[ "$2" == sglang* ]] || [[ "$3" == *sglang* ]] || [[ "$2" == VLLM::* ]] || [[ "$3" == *vllm\ serve* ]] \
     || [[ "$2" == tensorfold* ]] || [[ "$3" == *tensorfold-native* ]]; then
    ! beside_engine "$1" && ours_engine "$1"
    return
  fi
  [[ "$2" == llama-server ]] && ours_llamacpp "$1"
}

# One line, its fields split on the unit separator (read does not merge two of them when
# one is empty, as it does tabs): MiB held by engine remnants, MiB held in all, the
# remnants, the others. Returns 1 when the driver does not answer.
gpu_holders() {
  local out line pid name mib comm cmd eng=0 all=0 rem="" oth=""
  local -A llamacpp_ids=() container_names=()
  local llamacpp_asked=""
  out="$(timeout -k 2 "$SMI_TIMEOUT_S" "$SMI" --query-compute-apps=pid,process_name,used_memory \
           --format=csv,noheader,nounits 2>/dev/null)" || return 1
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    pid="${line%%,*}"; pid="${pid// /}"
    mib="${line##*,}"; mib="${mib// /}"
    name="${line#*,}"; name="${name%,*}"; name="${name# }"     # a name may hold commas
    case "$pid" in ''|*[!0-9]*) continue ;; esac
    case "$mib" in ''|*[!0-9]*) continue ;; esac               # [N/A]: nothing to count
    all=$((all + mib))
    comm="$(cat "$PROC/$pid/comm" 2>/dev/null)"
    cmd="$(tr '\0' ' ' < "$PROC/$pid/cmdline" 2>/dev/null)"
    # SGLang's lanes, and the Kolibri lane's vLLM: its engine core is VLLM::EngineCore (the
    # kernel keeps 15 characters of it) and its API server a python3 running vllm serve. The
    # TensorFold lanes' tensorfold-native (tensorfold-nati in the kernel's 15 characters). And a
    # llama.cpp lane's llama-server, in that lane's container (the speech lane's is built for
    # the CPU, and the driver lists no process of it). Never the engine of a lane beside, in its
    # container, nor, beside, a live process (remnant).
    if remnant "$pid" "$comm" "$cmd"; then
      eng=$((eng + mib)); rem+="$pid ${comm:-gone} $mib MiB; "
    else
      oth+="$pid ${comm:-$name} $mib MiB; "
    fi
  done <<< "$out"
  printf '%d\x1f%d\x1f%s\x1f%s\n' "$eng" "$all" "$rem" "$oth"
}

# GiB the driver holds beyond what the listed processes hold
orphan_gib() {  # $1: MiB held by the listed processes
  awk -v held="$1" '/^(MemTotal|MemFree|Buffers|Cached|SwapCached|AnonPages|KReclaimable|SUnreclaim|KernelStack|PageTables|SecPageTables|Percpu):/ {v[$1] = $2}
    END {u = v["MemTotal:"] - v["MemFree:"] - v["Buffers:"] - v["Cached:"] - v["SwapCached:"] - v["AnonPages:"] \
             - v["KReclaimable:"] - v["SUnreclaim:"] - v["KernelStack:"] - v["PageTables:"] - v["SecPageTables:"] - v["Percpu:"];
         o = (u - held * 1024) / 1048576; printf "%.1f\n", (o > 0 ? o : 0)}' "$MEMINFO"
}

avail_gib() { awk '/^MemAvailable:/ {printf "%.1f\n", $2 / 1048576}' "$MEMINFO"; }

gib() { awk -v k="$1" 'BEGIN {printf "%.1f\n", k / 1048576}'; }   # KiB as GiB
# in a refusal what is needed rounds up and what there is down: 15 MiB short read "needs 116.0 and the box has 116.0"
gib_up() { awk -v k="$1" 'BEGIN {n = int(k * 10 / 1048576); printf "%.1f\n", (n + (n * 1048576 < k * 10)) / 10}'; }
gib_down() { awk -v k="$1" 'BEGIN {printf "%.1f\n", int(k * 10 / 1048576) / 10}'; }

if [ "$MODE" = room ] || [ "$MODE" = room-measured ]; then
  # v1.70.2: a lane's MEASURED need first, from room.json beside this script (lanes/room.json in the repository, put in
  # place by install.sh; read in these modes only, which the lanes beside every lane never run), by the lane's kind:
  #   fixed: its lowest point at its start or in service from an empty box (need_mib), the cockpit's 3 GiB floor and a
  #     1 GiB margin; still short after a calm wait, refused;
  #   adaptive (an engine that sizes its pool to what it finds): the same need and, when measured, the least it starts
  #     with (min_need_mib), between the two it starts with a smaller pool and says so; with no measured minimum it is
  #     never refused, it says the numbers;
  #   share (room mode): the share a vLLM engine asks in its unit's command, what it takes beyond that share (extra_mib,
  #     measured lane by lane: Kolibri 2.0 GiB, FP4-Local 3.3, Bolt 5.3) and the same 4 GiB. Mistral 5 Nano runs it too:
  #     its extensible KV cache skips vLLM's own start check, and started under its share it pushed another program's
  #     memory to swap (2026-12-24).
  # room-measured never reads the share (for SGLang and TensorFold it would refuse starts they make): the unit says so
  # itself, so a missing or older room.json never brings that refusal back. Without either, its engine checks itself.
  room_file="${QWEN38_PREFLIGHT_ROOM_FILE:-${0%/*}/room.json}"
  # the unit's command as systemd runs it: the share a vLLM engine asks, and the settings a need was measured with
  cmd="$(timeout -k 2 10 "$SYSTEMCTL" show -p ExecStart --value "$LANE" 2>/dev/null)" || cmd=""
  rneed=""; rmin=""; rextra=""; rkind=""; rmiss=""
  if [ -f "$room_file" ] && command -v python3 >/dev/null 2>&1; then
    # a need holds only where the unit has every setting it was measured with (measured_with: the 27B's unit is
    # installed from three templates under one name); the first one missing comes last, spaces and all
    read -r rneed rmin rextra rkind rmiss <<< "$(ROOM_CMD="$cmd" python3 -I -c 'import json, os, sys
try:
    e = (json.load(open(sys.argv[1])).get("units") or {}).get(sys.argv[2]) or {}
except Exception:
    e = {}
miss = "-"
def words(s):
    out = []
    for w in s.split():
        w = w.strip("\x27\"")
        out += w.split("=", 1) if w.startswith("--") else [w]
    return out
def given(f):
    # whole words, the last one when it is given twice, as the engine reads it (lifecycle.py has_setting, the same rule)
    want = words(f)
    if len(want) == 1:
        g = [w for w in have if "=" in w and w.partition("=")[0] == want[0].partition("=")[0]]
        return bool(g) and g[-1] == want[0]
    g = [have[i:i + len(want)] for i, w in enumerate(have) if want and w == want[0]]
    return bool(g) and g[-1] == want
have = words(os.environ.get("ROOM_CMD", ""))
if isinstance(e.get("profiles"), list):
    # a lane with a choice of window and memory: one need a choice, the one with the settings its command has (room_state)
    e = dict(e, **next((p for p in e["profiles"] if isinstance(p, dict) and p.get("measured_with") and all(map(given, p["measured_with"]))), {}))
mw = e.get("measured_with")
if isinstance(mw, list) and mw:
    lost = [f for f in mw if not isinstance(f, str) or not given(f)]
    if lost:
        miss = "?" if not have else " ".join(str(lost[0]).split())
        e = {}
def kib(k):
    v = e.get(k)
    return str(int(v) * 1024) if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else "-"
k = e.get("kind")
print(kib("need_mib"), kib("min_need_mib"), kib("extra_mib"), k if k in ("fixed", "adaptive", "share") else "-", miss)' "$room_file" "$LANE" 2>/dev/null)"
    [ "$rneed" = "-" ] && rneed=""; [ "$rmin" = "-" ] && rmin=""; [ "$rextra" = "-" ] && rextra=""; [ "$rkind" = "-" ] && rkind=""
    [ "$rmiss" = "-" ] && rmiss=""
  fi
  keep=$(( (ROOM_FLOOR_MIB + ROOM_MARGIN_MIB) * 1024 ))
  if [ -n "$rneed" ] && [ "$rkind" = adaptive ] && [ -z "$rmin" ]; then
    # a lane that sizes its pool to what it finds, its minimum not measured (the steps of 2026-12-24 under occupied
    # memory pushed the occupier to swap): never refused, told the numbers
    full=$((rneed + keep))
    have="$(awk '/^MemAvailable:/ {print $2; exit}' "$MEMINFO")"
    case "$have" in ''|*[!0-9]*) echo "preflight: $LANE starts: MemAvailable not read, its engine checks its room itself" >&2; exit 0 ;; esac
    if [ "$have" -ge "$full" ]; then
      echo "preflight: $LANE starts: room for its engine, $(gib "$have") GiB available for the $(gib "$full") GiB it needs (what it took at its lowest point from an empty box, measured on the reference box, and a 4 GiB margin)" >&2
    else
      echo "preflight: $LANE starts: with less than its full size, $(gib "$have") GiB available where it takes $(gib "$full") GiB from an empty box; it starts with a smaller pool, and other programs' memory may go to swap" >&2
    fi
    exit 0
  fi
  if [ -n "$rneed" ]; then
    full=$((rneed + keep)); want=$(( ${rmin:-$rneed} + keep ))
    [ "$want" -gt "$full" ] && want=$full
    what="what it took at its lowest point from an empty box, measured on the reference box, and a 4 GiB margin"
  elif [ "$MODE" = room-measured ]; then
    if [ "$rmiss" = "?" ]; then
      echo "preflight: $LANE starts: its command could not be read, its engine checks its room itself" >&2
    elif [ -n "$rmiss" ]; then
      echo "preflight: $LANE starts: its unit is not set as its need was measured ($rmiss is not in its command), its engine checks its room itself" >&2
    else
      echo "preflight: $LANE starts: no measured need, its engine checks its room itself" >&2
    fi
    exit 0
  else
    # the engine's own flag, the last one when a command names it twice
    share="$(grep -oE -- '--gpu-memory-utilization[ =]+[0-9]*\.?[0-9]+' <<< "$cmd" | tail -1 | grep -oE '[0-9]*\.?[0-9]+$')"
    # what vLLM asks: ceil(MemTotal in bytes x share), in KiB rounded up, as MemAvailable is
    need="$(awk -v s="${share:-0}" '/^MemTotal:/ {b = $2 * 1024 * s; c = int(b); if (c < b) c++; printf "%d\n", int((c + 1023) / 1024); exit}' "$MEMINFO")"
    if [ -z "$share" ] || [ -z "$need" ] || [ "$need" -le 0 ]; then
      echo "preflight: $LANE starts: no measured need and no memory share read in its command, its engine checks its room itself" >&2
      exit 0
    fi
    # the share, what its own processes take first, and the box's 4 GiB: with the share and the extra alone the engine
    # starts and leaves the box near 0 GiB available once it holds its share (v1.70.2, measured 2026-12-24)
    want=$((need + ${rextra:-$((ROOM_EXTRA_MIB * 1024))} + keep)); full=$want
    pct="$(awk -v s="$share" 'BEGIN {printf "%g\n", s * 100}')"
    what="$pct% of the memory, what its own processes take first and 4 GiB for the box"
  fi
  holders(){  # the largest processes by resident memory, and the GPU memory the driver lists for others (cat goes on
    # past a process gone since the glob, where gawk stops at the first file it cannot open; a name keeps its spaces)
    local big gpu h rem oth
    # RssAnon: what closing a process gives back, never the file pages MemAvailable counts already (v1.70.2)
    big="$(cat "$PROC"/[0-9]*/status 2>/dev/null | awk '/^Name:/ {n = substr($0, 7)} /^RssAnon:/ {print $2 "\t" n}' | sort -rn \
           | awk -F '\t' '$1 >= 1048576 && k < 3 {printf "%s%s %.1f GiB", (k ? ", " : ""), $2, $1 / 1048576; k++}')"
    gpu=""; if h="$(gpu_holders)"; then IFS=$'\x1f' read -r _ _ rem oth <<< "$h"; gpu="${rem}${oth}"; fi
    printf '%s' "${big}${gpu:+${big:+, }GPU: ${gpu%; }}"
  }
  # more than this box can ever have, even empty (its whole memory less 2 GiB the system keeps): refused at once, no wait
  total="$(awk '/^MemTotal:/ {print $2; exit}' "$MEMINFO")"
  case "$total" in ''|*[!0-9]*) total="" ;; esac
  if [ -n "$total" ] && [ "$want" -gt $((total - 2 * 1048576)) ]; then
    echo "preflight: $LANE lacks room: its engine needs $(gib "$want") GiB available to start ($what), more than this box can ever have with $(gib "$total") GiB of memory in all. Load the lane with a smaller memory setting where it has one" >&2
    sleep 1
    exit 78
  fi
  began(){ [ "$told" -lt 0 ] || [ ! -f "${0%/*}/lane-head.sh" ] || bash "${0%/*}/lane-head.sh" "$LANE" began 2>/dev/null; }   # after a wait
  t0=$SECONDS; told=-1
  while :; do
    have="$(awk '/^MemAvailable:/ {print $2; exit}' "$MEMINFO")"
    case "$have" in ''|*[!0-9]*) echo "preflight: $LANE starts: MemAvailable not read, its engine checks its room itself" >&2; began; exit 0 ;; esac
    if [ "$have" -ge "$full" ]; then
      echo "preflight: $LANE starts: room for its engine, $(gib "$have") GiB available for the $(gib "$full") GiB it needs ($what)" >&2
      began; exit 0
    fi
    if [ "$have" -ge "$want" ]; then
      echo "preflight: $LANE starts: room for a smaller pool, $(gib "$have") GiB available, its full pool needs $(gib "$full") GiB ($what); it starts with less" >&2
      began; exit 0
    fi
    [ $((SECONDS - t0)) -ge "$ROOM_WAIT_S" ] && break
    # a calm wait for memory still coming back or being freed, said with the numbers
    if [ "$told" -lt 0 ] || [ $((SECONDS - told)) -ge "$ROOM_SAY_S" ]; then
      held="$(holders)"
      echo "preflight: $LANE waits for room: its engine needs $(gib_up "$want") GiB available to start and the box has $(gib_down "$have") GiB," \
           "waited $((SECONDS - t0)) s of $ROOM_WAIT_S.${held:+ The largest other holders: $held.}" >&2
      told=$SECONDS
    fi
    sleep "$STEP_S"
  done
  held="$(holders)"
  echo "preflight: $LANE lacks room: its engine needs $(gib_up "$want") GiB available to start ($what) and the box has $(gib_down "$have") GiB.${held:+ The largest other holders: $held.}" \
       "Close what is not needed, or Load the lane with a smaller memory setting where it has one, then start it again" >&2
  sleep 1
  exit 78
fi

# v1.70.2: the same lane refused at two starts in a row stops there, with what to do, instead of being tried again every
# 15 s for good (26 times on the reference box between 2026-11-30 and 2026-12-24: a GPU driver that did not answer never
# came back by itself, only a reboot ended it). The guard runs as ExecStartPre, whose exit 78 systemd starts again all the
# same: at the second refusal it lets the start through to the head of the unit's ExecStart (lane-head.sh), which reads
# what it wrote for this same start ($INVOCATION_ID) and stops it with exit 78. Only for a main lane whose ExecStart runs
# that head: elsewhere a start let through would reach its engine. A start by hand, a Load or a boot (NRestarts at 0)
# starts from zero. The state is kept with the head's, outside the config folder.
STATE_DIR="${QWEN38_LANE_STATE:-${HOME:-/nonexistent}/.local/state/qwen38/lanes}/$LANE"
nrestarts=""
if [ -z "$MODE" ]; then
  nrestarts="$(timeout -k 2 10 "$SYSTEMCTL" show -p NRestarts --value "$LANE" 2>/dev/null)" || nrestarts=""
  # the head starts from zero too, when it runs at that start: one refused here, or by a step before it, leaves it the
  # notes of another day, whose last start then counted against the first of this series (third code review of v1.70.2)
  if [ "$nrestarts" = 0 ]; then
    rm -f "$STATE_DIR/run" "$STATE_DIR/alive" "$STATE_DIR/answered" "$STATE_DIR/fails" "$STATE_DIR/short" 2>/dev/null
  fi
fi
give_up() {  # $1 the reason; returns only when this start is not given up
  local inv="${INVOCATION_ID:-}" n="$nrestarts" prev="" msg
  [ -z "$MODE" ] || return 0
  case "$inv" in ''|*[!0-9a-f]*) return 0 ;; esac
  mkdir -p "$STATE_DIR" 2>/dev/null || return 0
  case "$n" in ''|*[!0-9]*) n=0 ;; esac
  [ -f "$STATE_DIR/refused" ] && IFS= read -r prev < "$STATE_DIR/refused"
  # only where the head can stop that start: the unit runs it, and it is there beside this script (a clone ahead of its
  # last install renders a unit that names it before the head is in place)
  if [ "$n" -gt 0 ] && [ -n "$prev" ] && [ -f "${0%/*}/lane-head.sh" ] \
     && timeout -k 2 10 "$SYSTEMCTL" show -p ExecStart --value "$LANE" 2>/dev/null | grep -qF 'lane-head.sh'; then
    case "$1" in
      "the GPU driver"*) msg="preflight: $LANE needs a reboot: $1, at two starts in a row. Alzeo never reboots the box by itself: reboot it, and the lane starts at boot or with a Load" ;;
      *) msg="preflight: $LANE gave up: $1, at two starts in a row. Stop what holds it, or reboot the box if nothing does, then Load the lane again" ;;
    esac
    # its word for the head written, or no let-through at all (a full disk): the start is refused as before
    if printf '%s %s\n' "$inv" "$msg" > "$STATE_DIR/give-up" 2>/dev/null; then
      rm -f "$STATE_DIR/refused"
      echo "$msg"
      exit 0
    fi
  fi
  printf '%s\n' "$1" > "$STATE_DIR/refused"
}

# The service manager may still hold a command from before v1.70.2,
# without lane-head, even after the installer replaced the unit on disk.
# Refuse it before the GPU wait and check again after a successful wait.
# Newer commands refuse in ExecStart, where exit 78 also stops retries.
check_pair(){
  local pair_dir block proof first cmd head
  # -- main lanes only: side lanes cannot read the config directory --
  if [[ -z $MODE && ( "$LANE" == qwen38-sglang.service || "$LANE" == qwen38-flash.service ) ]]; then
    pair_dir="$(dirname -- "$0")" || exit 78
    block="$pair_dir/.start-$LANE/applying"
    proof="$pair_dir/pending/$LANE.base"
    if [ -e "$block" ] || [ -L "$block" ] ||
       { [ -f "$proof" ] && [ ! -L "$proof" ] && IFS= read -r -n 9 first < "$proof" && [ "$first" = applying ]; }; then
      # Only defer to a head that controls the start. A shell command
      # can mention the script without acting on its refusal.
      if [ -f "$pair_dir/lane-head.sh" ] &&
         cmd="$(timeout -k 2 4 "$SYSTEMCTL" show -p ExecStart --value "$LANE" 2>/dev/null)"; then
        head="/bin/bash $pair_dir/lane-head.sh $LANE http://"
        case "$cmd" in
          "{ path=/bin/bash ; argv[]=$head"*|"{ path=/bin/bash ; argv[]=/bin/bash -c $head"*'/health; [ $$? = 78 ] && exit 78; '*) return 0 ;;
        esac
      fi
      echo "preflight: $LANE update in progress or interrupted. Finish ./install.sh before restarting." >&2
      exit 78
    fi
  fi
  # -- end of main lanes only --
}

check_pair
start=$SECONDS; said=""; oth=""
while :; do
  reason=""
  if ! h="$(gpu_holders)"; then
    reason="the GPU driver does not answer nvidia-smi"
  else
    IFS=$'\x1f' read -r eng all rem oth <<< "$h"
    orphan="$(orphan_gib "$all")"
    if [ "$eng" -gt "$HELD_MIB_MAX" ]; then
      reason="what is left of an engine still holds $((eng / 1024)) GiB of GPU memory: ${rem%; }"
    elif awk -v o="$orphan" -v m="$ORPHAN_GIB_MAX" 'BEGIN {exit !(o > m)}'; then
      reason="the GPU driver holds $orphan GiB that no process accounts for"
    fi
  fi
  if [ -z "$reason" ]; then
    check_pair
    # Nano can be loaded temporarily while a different lane remains the
    # startup choice. A direct Start or reboot bypasses switch-model.sh.
    # -- main lanes only: a lane beside (MODE beside) runs this script from a read-only view of the config folder that
    # shows it alone, and never enters this block (tests/test_side_lanes_config_read_only.py) --
    if [[ -z $MODE && $EUID -ne 0 && -n ${HOME:-} ]]; then
      marker="$HOME/.config/qwen38/nano-client-on-start"
      if [[ -f $marker && ! -L $marker && -O $marker && ! -f $HOME/.config/qwen38/opencode.off ]]; then
        # within systemd's start timeout (90 s, no lane sets another) once the wait above is counted: past it, the
        # start failed and looped (code review of v1.70.0). The marker stays for the next start when there is no time.
        left=$(( ${QWEN38_PREFLIGHT_START_S:-85} - SECONDS )); (( left <= 60 )) || left=60
        if (( left < 5 )); then
          echo "preflight: no time left to refresh client defaults. The next start does it, or use the cockpit." >&2
        elif ! IFS= read -r repo < "$marker" || [[ $repo != /* ]] ||
           ! timeout -k 2 "$left" python3 -IB "$repo/clients/oc-on-start.py" "$LANE" >/dev/null 2>&1; then
          echo "preflight: could not refresh client defaults. Use the cockpit to check the Agent model." >&2
        fi
      fi
    fi
    # -- end of main lanes only --
    [ -z "$MODE" ] && rm -f "$STATE_DIR/refused" 2>/dev/null
    echo "preflight: $LANE starts: no GPU memory held from before, $(avail_gib) GiB available" \
         "($((SECONDS - start)) s)${oth:+; other programs hold GPU memory: ${oth%; }}"
    exit 0
  fi
  if [ $((SECONDS - start)) -ge "$WAIT_S" ]; then
    give_up "$reason"
    echo "preflight: NOT starting $LANE: $reason, still after ${WAIT_S} s. Starting into memory" \
         "the driver has not given back is how sglang#40948 froze a DGX Spark until a power" \
         "cycle. Stop what holds it, or reboot if nothing does; systemd tries again in 15 s."
    exit 1
  fi
  [ "$reason" != "$said" ] && echo "preflight: $LANE waits: $reason" && said="$reason"
  sleep "$STEP_S"
done
