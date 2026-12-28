#!/usr/bin/env bash
# The head of a main lane's start (v1.70.2): it runs first in the unit's ExecStart, so that a start which cannot succeed
# stops with exit 78, which the units do not start again (RestartPreventExitStatus=78 holds for the main process alone:
# an ExecStartPre that exits 78 is started again all the same, systemd.service(5)). Before it, each unit started again
# every 15 s, for good: 26 times between 2026-11-30 and 2026-12-24 on the reference box, and 18 times for a user whose
# box held its memory elsewhere.
#
# It stops a start:
#   - when its engine stopped twice in a row while it loaded, before it answered: each try reloads tens of GB for
#     nothing. One that stops within seconds has loaded nothing, and what it lacks may be on its way (a disk or docker
#     late at boot, memory being freed: the OCR lane stopped nine times in 30 s each on 2026-12-04 and came up by itself
#     after six minutes): it is tried again as before, every 15 s, for 10 minutes at most. The lane notes itself how long
#     its engine lived and that it answered: a watcher this head leaves in the unit's cgroup asks the engine's own health
#     URL every few seconds, notes that it is still there, and writes a witness, tied to the start ($INVOCATION_ID), at
#     its first answer; the next start reads both. A start by hand, a Load or a boot (systemd's NRestarts back at 0)
#     starts from zero;
#   - when its port is already taken by another program, at an address its engine cannot share with it: it cannot bind it,
#     however often it tries;
#   - when the disk of its models is not mounted, once it has waited 10 minutes for it (v1.73.0): an external SSD whose
#     check is slow or was cut at boot, or one that is not plugged in. Without it the engine stopped within seconds, was
#     started again every 15 s, and the cockpit said that it kept crashing (the reference box, 2026-12-25);
#   - when its start guard (engine-preflight.sh, run before it as ExecStartPre) gave up at this same start: the GPU
#     driver that does not answer, or memory no process accounts for, at two starts in a row (the box needs a reboot,
#     which Alzeo never does by itself), or what is left of an engine still holding GPU memory.
# Its lines start with "preflight:", as the guard's, and the cockpit reads them to say why a lane is not up.
#
# usage: lane-head.sh <unit> <health url>                 (inside a bash -c ExecStart, "; [ $$? = 78 ] && exit 78;")
#        lane-head.sh <unit> <health url> -- <command...> (the head of an ExecStart that runs its engine directly: it
#                                                         then execs that command, its argv untouched)
#        lane-head.sh <unit> began                        (after this head, a wait for memory is over: the engine's life
#                                                         counts from now, not from the start of the unit)
set -u
export LC_ALL=C
UNIT="${1:-}"
URL="${2:-}"
shift 2 2>/dev/null || set --
CMD=0
if [ "${1:-}" = "--" ]; then
  shift; CMD=1
  [ $# -gt 0 ] || { echo "preflight: usage: lane-head.sh <unit> <health url> [-- <command...>]" >&2; exit 2; }
elif [ $# -gt 0 ]; then
  echo "preflight: usage: lane-head.sh <unit> <health url> [-- <command...>]" >&2; exit 2
fi
case "$UNIT" in qwen38-*.service) ;; *) echo "preflight: usage: lane-head.sh <unit> <health url> [-- <command...>]" >&2; exit 2 ;; esac
case "$URL" in http://*) ;; began) [ "$CMD" = 0 ] || exit 2 ;; *) echo "preflight: usage: lane-head.sh <unit> <health url> [-- <command...>]" >&2; exit 2 ;; esac

SYSTEMCTL="${QWEN38_HEAD_SYSTEMCTL:-systemctl}"
CURL="${QWEN38_HEAD_CURL:-curl}"
SS="${QWEN38_HEAD_SS:-ss}"
POLL_S="${QWEN38_HEAD_POLL_S:-5}"          # how often the watcher asks
WATCH_S="${QWEN38_HEAD_WATCH_S:-7200}"     # normal watch limit, except while guarding a live start
PORT_WAIT_S="${QWEN38_HEAD_PORT_WAIT_S:-20}"  # a program on its way out of the port, before it is taken for good
LONG_S="${QWEN38_HEAD_LONG_S:-120}"        # an engine that lived this long was loading
RETRY_S="${QWEN38_HEAD_RETRY_S:-600}"      # how long one that stops within seconds is tried again
UPTIME="${QWEN38_HEAD_UPTIME:-/proc/uptime}"
DISK_WAIT_S="${QWEN38_HEAD_DISK_WAIT_S:-600}"   # how long the disk of its models is waited for
DISK_SAY_S="${QWEN38_HEAD_DISK_SAY_S:-30}"      # how often that wait says so
FSTAB="${QWEN38_HEAD_FSTAB:-/etc/fstab}"
MOUNTS="${QWEN38_HEAD_MOUNTS:-/proc/self/mountinfo}"
# the state each lane keeps between its starts, outside the config folder (the image and video lanes see that one read
# only): the same folder as the guard's
STATE="${QWEN38_LANE_STATE:-${HOME:-/nonexistent}/.local/state/qwen38/lanes}/$UNIT"
INV="${INVOCATION_ID:-}"
case "$INV" in *[!0-9a-f]*) INV="" ;; esac

# the box's uptime in seconds: no clock set at boot (NTP) moves it, and NRestarts starts again at each boot
up() { local u="" _; read -r u _ < "$UPTIME" 2>/dev/null; number "${u%%.*}"; }
number() { case "$1" in ''|*[!0-9]*) printf 0 ;; *) printf '%s' "$1" ;; esac; }
noted() { local l=""; [ -f "$STATE/$1" ] && IFS= read -r l < "$STATE/$1"; printf '%s' "$l"; }   # a file's first line

# what waited for memory after this head (the guard's room check, DeepSeek V4.1's own gate) says when the wait is over: two
# engines that stopped at once after two minutes of it counted as two that stopped while they loaded (review of v1.70.2)
if [ "$URL" = began ]; then
  run="$(noted run)"
  [ -n "$INV" ] && [ "${run%% *}" = "$INV" ] && printf '%s %s\n' "$INV" "$(up)" > "$STATE/run"
  exit 0
fi

go() {  # the start goes on: the command after "--", or back to the unit's own script
  if [ "$CMD" = 1 ]; then exec "$@"; fi
  exit 0
}

# Share this lane's start lock with its health watcher, across the disk
# and port waits and until its engine answers. The cockpit takes it
# exclusively to apply a waiting pair. The proof outlives a killed
# writer. An ordinary wait still leaves the old pair usable.
start_fd=""
case "$UNIT" in
  qwen38-sglang.service|qwen38-flash.service)
    config="$(dirname -- "$0")"
    start_dir="$config/.start-$UNIT"
    if ! (umask 077; mkdir -p -- "$start_dir") || [ -L "$start_dir" ] ||
       ! exec {start_fd}<"$start_dir" || ! flock -sn "$start_fd"; then
      echo "preflight: $UNIT cannot lock its start. Let any active Load finish and retry." >&2
      exit 78
    fi
    proof="$config/pending/$UNIT.base"
    if [ -e "$start_dir/applying" ] || [ -L "$start_dir/applying" ] ||
       { [ -f "$proof" ] && [ ! -L "$proof" ] && IFS= read -r -n 9 first < "$proof" && [ "$first" = applying ]; }; then
      echo "preflight: $UNIT update in progress or interrupted. Let the Load finish. If interrupted, rerun ./install.sh before restarting." >&2
      exit 78
    fi ;;
esac

# 1. the guard gave up at this same start (its line is said again, so that it is the lane's last word): read first,
# before anything that would let the start go on without counting
if [ -n "$INV" ] && [ -f "$STATE/give-up" ] && IFS= read -r line < "$STATE/give-up" && [ "${line%% *}" = "$INV" ]; then
  echo "${line#* }" >&2
  exit 78
fi

# 2. the disk of its models. A folder of the box its engine reads (its Hugging Face cache, a copy of a table) that is not there,
# or is empty, on a disk /etc/fstab names and nothing mounted, or at the end of a link that leads nowhere, is waited for. One
# that has something in it is taken as it is, whatever /etc/fstab says of it: a disk that went, its models since on the box's own.
mounted() {  # a disk is on this folder, not only the wait for one (systemd's automount is a mount too, of type autofs)
  awk -v m="$1" '{ for (i = 7; i < NF && $i != "-"; i++); if ($5 == m && $(i + 1) != "autofs") f = 1 } END { exit !f }' "$MOUNTS" 2>/dev/null
}
folders() {  # what docker mounts for its engine, or what a lane that runs without docker names
  local said env f
  said="$(timeout -k 2 10 "$SYSTEMCTL" show -p ExecStart --value "$UNIT" 2>/dev/null)" || return 0
  env="$(timeout -k 2 10 "$SYSTEMCTL" show -p Environment --value "$UNIT" 2>/dev/null)" || env=""
  # the flash lane's command is in a file of its own
  f="$(grep -oE '/[^ ;"]*/launch-[a-z0-9-]+\.sh' <<< "$said" | head -1)"
  [ -n "$f" ] && [ -r "$f" ] && said+=" $(cat "$f")"
  {
    grep -oE '(^| )HF_(HOME|HUB_CACHE)=/[^ "]+' <<< "$env" | sed 's/^[^=]*=//'
    if grep -qE '(^|[ /])docker run ' <<< "$said"; then
      # never the other side of a mount, nor a variable given to the container (-e HF_HOME=/tmp/hf, the TensorFold lanes):
      # those folders are the container's
      grep -oE '(^| )(-v|--volume)[ =]/[^: ]+|[, ](source|src)=/[^, ]+' <<< "$said" | sed 's/^[^/]*//'
    else
      tr -s " ,=:;\"'\`{}()" '\n' <<< "$said" | grep '^/[^/]'
    fi
  } | sort -u
}
disk_of() {  # "<mount point> <what /etc/fstab calls the disk>" of the closest one this folder is on, but the system's own
  awk -v p="$1/" '$1 !~ /^#/ && $2 ~ /^\/./ && $2 !~ /^\/boot/ && $3 != "swap" && ($4 !~ /(^|,)noauto(,|$)/ || $4 ~ /x-systemd\.automount/) {
    m = $2; sub(/\/+$/, "", m); if (index(p, m "/") == 1 && length(m) > length(best)) { best = m; what = $1 }
  } END { if (best != "") print best, what }' "$FSTAB" 2>/dev/null
}
nowhere() {  # a link on the way to this folder leads to none. A folder that is only not made yet is not that: docker makes it
  local q="$1"
  while [ ! -e "$q" ] && [ ! -L "$q" ]; do q="$(dirname -- "$q")"; done
  [ ! -e "$q" ]
}
FOLDERS="$(folders)"
away() {  # what is not there yet, in lacks and todo; 1 when nothing is
  local p r mp what
  while IFS= read -r p; do
    [ -n "$p" ] || continue
    r="$(readlink -m -- "$p")"
    timeout -k 2 40 ls -A -- "$r" 2>/dev/null | grep -q . && continue      # an automount mounts its disk now
    mp=""; read -r mp what <<< "$(disk_of "$r")"
    if [ -n "$mp" ] && ! mounted "$mp"; then
      lacks="the disk of its models, $mp ($what in /etc/fstab), is not mounted"; todo="Plug it in, or run sudo mount $mp"; return 0
    elif [ -z "$mp" ] && nowhere "$p"; then
      lacks="the folder of its models, $r, is not there: the disk that holds it is not mounted"; todo="Plug in that disk, or mount it"; return 0
    fi
  done <<< "$FOLDERS"
  return 1
}
t0=$SECONDS; told=-1; lacks=""; todo=""
while away; do
  if [ $((SECONDS - t0)) -ge "$DISK_WAIT_S" ]; then
    echo "preflight: $UNIT gave up: $lacks. $todo, then Load the lane again" >&2
    exit 78
  fi
  if [ "$told" -lt 0 ] || [ $((SECONDS - told)) -ge "$DISK_SAY_S" ]; then
    echo "preflight: $UNIT waits for its disk: $lacks yet, waited $((SECONDS - t0)) s of $DISK_WAIT_S" >&2
    told=$SECONDS
  fi
  sleep "$POLL_S"
done
[ "$told" -lt 0 ] || echo "preflight: $UNIT starts: the disk of its models is there" >&2

# Without a watcher, keep the old fallback except for a managed command/template pair:
# do not let the cockpit replace it before the starting engine has read it.
if [ -z "$INV" ] || ! command -v "$CURL" >/dev/null 2>&1 || ! mkdir -p "$STATE" 2>/dev/null; then
  if [ -n "$INV" ] && [ -n "$start_fd" ]; then
    echo "preflight: $UNIT cannot protect its start. Check curl and write access to $STATE, then retry." >&2
    exit 78
  fi
  if [ -n "$start_fd" ]; then exec {start_fd}<&-; fi
  go "$@"
fi

# 3. its engine stopped before it answered: twice in a row while it loaded, or within seconds for RETRY_S
n="$(timeout -k 2 10 "$SYSTEMCTL" show -p NRestarts --value "$UNIT" 2>/dev/null)" || n=""
n="$(number "$n")"
now="$(up)"
fails=0; short=""; how=""
if [ "$n" -gt 0 ]; then
  run="$(noted run)"; said="$(noted answered)"; alive="$(noted alive)"
  fails="$(number "$(noted fails)")"; short="$(noted short)"
  case "$short" in *[!0-9]*) short="" ;; esac
  if [ -n "$run" ] && [ "${said%% *}" = "${run%% *}" ]; then
    fails=0; short=""
  elif [ -n "$run" ]; then
    began="$(number "${run#* }")"; last="$began"
    [ "${alive%% *}" = "${run%% *}" ] && last="$(number "${alive#* }")"
    if [ $((last - began)) -ge "$LONG_S" ]; then
      fails=$((fails + 1)); how=loading; short=""   # the quick stops before it are no longer in a row
    else
      how=seconds; [ -n "$short" ] || short="$began"
    fi
  fi
fi
printf '%s\n' "$fails" > "$STATE/fails"
printf '%s\n' "$short" > "$STATE/short"
if [ "$fails" -ge 2 ]; then
  echo "preflight: $UNIT gave up: its engine stopped twice in a row before it answered. Its journal in Logs says why; a Load starts it again" >&2
  exit 78
fi
if [ "$how" = seconds ] && [ $((now - short)) -ge "$RETRY_S" ]; then
  echo "preflight: $UNIT gave up: its engine kept stopping within seconds of its start for $((RETRY_S / 60)) minutes. Its journal in Logs says why; a Load starts it again" >&2
  exit 78
fi
case "$how" in
  loading) echo "preflight: $UNIT starts: again, its engine stopped once before it answered (a second time stops it)" >&2 ;;
  seconds) echo "preflight: $UNIT starts: again, its engine stopped within seconds of its start (tried again for $((RETRY_S / 60)) minutes at most)" >&2 ;;
esac

# 4. its port taken by another program, at an address its engine cannot share: its own, every address (0.0.0.0, or ss's
# "*", which takes IPv4 and IPv6), and any IPv4 one when it listens on all of them. Never another address's: a forwarder
# on the box's Tailscale or LAN address with the same port number keeps no engine out of 127.0.0.1 (measured, bind by bind)
port="${URL#http://}"; port="${port%%/*}"; host="${port%:*}"; port="${port##*:}"
[ "$host" != localhost ] || host=127.0.0.1   # ss says numbers, and this is the one DGX OS gives it
case "$port" in ''|*[!0-9]*) port="" ;; esac
port_holders() {
  timeout -k 2 10 "$SS" -Hltnp "sport = :$port" 2>/dev/null | awk -v host="$host" '{
    a = $4; sub(/:[0-9]+$/, "", a); sub(/%[^]]*/, "", a)
    if (sub(/^\[::ffff:/, "", a)) sub(/\]$/, "", a)     # an IPv4 address held by an IPv6 socket
    if (a == host || a == "0.0.0.0" || a == "*" || (host == "0.0.0.0" && a !~ /^\[/)) print }'
}
if [ -n "$port" ] && command -v "$SS" >/dev/null 2>&1; then
  t0=$SECONDS
  while held="$(port_holders)" && [ -n "$held" ]; do
    if [ $((SECONDS - t0)) -ge "$PORT_WAIT_S" ]; then
      who="$(grep -oE 'users:\(\("[^"]+",pid=[0-9]+' <<< "$held" | head -1 | sed -E 's/users:\(\("([^"]+)",pid=([0-9]+)/\1, pid \2/')"
      echo "preflight: $UNIT gave up: port $port is already taken by another program${who:+ ($who)}, which its engine cannot share. Stop that program, then Load the lane again" >&2
      exit 78
    fi
    sleep 2
  done
fi

# 5. this start, and the watcher that notes its engine's first answer (in the unit's cgroup: it ends with the unit), on
# its loopback when it listens on every address, as the cockpit asks it
case "$URL" in http://0.0.0.0:*) URL="http://127.0.0.1:${URL#http://0.0.0.0:}" ;; esac
printf '%s %s\n' "$INV" "$(up)" > "$STATE/run"   # now that its port is free: that wait is no part of its engine's life
# The 27B wrapper execs docker after this script returns. Flash execs
# its launcher in place. A timer alone cannot prove either has loaded.
main_pid=$PPID
if [ "$CMD" = 1 ]; then main_pid=$$; fi
( ( t0=$SECONDS
    while [ $((SECONDS - t0)) -lt "$WATCH_S" ] ||
          { [ -n "$start_fd" ] && kill -0 "$main_pid" 2>/dev/null; }; do
      # how long its engine lived is read from this at the next start (a .new, then mv: never read half written)
      printf '%s %s\n' "$INV" "$(up)" > "$STATE/alive.new" && mv -f "$STATE/alive.new" "$STATE/alive"
      if "$CURL" -fsS --noproxy '*' -o /dev/null -m 5 "$URL" 2>/dev/null; then
        if [ -n "$start_fd" ]; then exec {start_fd}<&-; fi
        printf '%s %s\n' "$INV" "$(date +%s)" > "$STATE/answered.new" && mv -f "$STATE/answered.new" "$STATE/answered"
        exit 0
      fi
      sleep "$POLL_S"
    done ) </dev/null >/dev/null 2>&1 & ) || exit 78
# Close only our copy. Unlocking here would also unlock the watcher's.
# In particular, do not pass it on to the long-lived Flash launcher.
if [ -n "$start_fd" ]; then exec {start_fd}<&-; fi
go "$@"
