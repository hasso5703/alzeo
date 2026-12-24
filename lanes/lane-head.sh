#!/usr/bin/env bash
# The head of a main lane's start (v1.70.2): it runs first in the unit's ExecStart, so that a start which cannot succeed
# stops with exit 78, which the units do not start again (RestartPreventExitStatus=78 holds for the main process alone:
# an ExecStartPre that exits 78 is started again all the same, systemd.service(5)). Before it, each unit started again
# every 15 s, for good: 26 times between 2026-11-30 and 2026-12-24 on the reference box, and 18 times for a user whose
# box held its memory elsewhere.
#
# It stops a start:
#   - when its engine stopped twice in a row before it answered: each try reloads tens of GB for nothing. The lane notes
#     itself that it answered: a watcher this head leaves in the unit's cgroup asks the engine's own health URL every
#     few seconds and writes a witness, tied to the start ($INVOCATION_ID), at its first answer; the next start reads
#     it. A start by hand, a Load or a boot (systemd's NRestarts back at 0) starts from zero;
#   - when its port is already taken by another program: the engine cannot bind it, however often it tries;
#   - when its start guard (engine-preflight.sh, run before it as ExecStartPre) gave up at this same start: the GPU
#     driver that does not answer, or memory no process accounts for, at two starts in a row (the box needs a reboot,
#     which Alzeo never does by itself), or what is left of an engine still holding GPU memory.
# Its lines start with "preflight:", as the guard's, and the cockpit reads them to say why a lane is not up.
#
# usage: lane-head.sh <unit> <health url>                 (inside a bash -c ExecStart, "; [ $$? = 78 ] && exit 78;")
#        lane-head.sh <unit> <health url> -- <command...> (the head of an ExecStart that runs its engine directly: it
#                                                         then execs that command, its argv untouched)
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
case "$URL" in http://*) ;; *) echo "preflight: usage: lane-head.sh <unit> <health url> [-- <command...>]" >&2; exit 2 ;; esac

SYSTEMCTL="${QWEN38_HEAD_SYSTEMCTL:-systemctl}"
CURL="${QWEN38_HEAD_CURL:-curl}"
SS="${QWEN38_HEAD_SS:-ss}"
POLL_S="${QWEN38_HEAD_POLL_S:-5}"          # how often the watcher asks
WATCH_S="${QWEN38_HEAD_WATCH_S:-7200}"     # how long it asks at most: no lane loads for 2 h
PORT_WAIT_S="${QWEN38_HEAD_PORT_WAIT_S:-20}"  # a program on its way out of the port, before it is taken for good
# the state each lane keeps between its starts, outside the config folder (the image and video lanes see that one read
# only): the same folder as the guard's
STATE="${QWEN38_LANE_STATE:-${HOME:-/nonexistent}/.local/state/qwen38/lanes}/$UNIT"
INV="${INVOCATION_ID:-}"
case "$INV" in *[!0-9a-f]*) INV="" ;; esac

go() {  # the start goes on: the command after "--", or back to the unit's own script
  if [ "$CMD" = 1 ]; then exec "$@"; fi
  exit 0
}

# without systemd's id for this start, a folder to keep it in, or the curl its watcher asks with, nothing can be told
# from one start to the next: the start goes on as before (never a give-up on what it cannot see)
if [ -z "$INV" ] || ! command -v "$CURL" >/dev/null 2>&1 || ! mkdir -p "$STATE" 2>/dev/null; then
  go "$@"
fi

# 1. the guard gave up at this same start (its line is said again, so that it is the lane's last word)
if [ -f "$STATE/give-up" ] && IFS= read -r line < "$STATE/give-up" && [ "${line%% *}" = "$INV" ]; then
  echo "${line#* }" >&2
  exit 78
fi

# 2. its engine stopped twice in a row before it answered
n="$(timeout -k 2 10 "$SYSTEMCTL" show -p NRestarts --value "$UNIT" 2>/dev/null)" || n=""
case "$n" in ''|*[!0-9]*) n=0 ;; esac
fails=0
if [ "$n" -gt 0 ]; then
  run=""; said=""
  [ -f "$STATE/run" ] && IFS= read -r run < "$STATE/run"
  [ -f "$STATE/answered" ] && IFS= read -r said < "$STATE/answered"
  [ -f "$STATE/fails" ] && IFS= read -r fails < "$STATE/fails"
  case "$fails" in ''|*[!0-9]*) fails=0 ;; esac
  if [ -n "$run" ]; then
    if [ "${said%% *}" = "${run%% *}" ]; then fails=0; else fails=$((fails + 1)); fi
  fi
fi
printf '%s\n' "$fails" > "$STATE/fails"
if [ "$fails" -ge 2 ]; then
  echo "preflight: $UNIT gave up: its engine stopped twice in a row before it answered. Its journal in Logs says why; a Load starts it again" >&2
  exit 78
fi
[ "$fails" = 1 ] && echo "preflight: $UNIT starts: again, its engine stopped once before it answered (a second time stops it)" >&2

# 3. its port taken by another program
port="${URL#http://}"; port="${port%%/*}"; port="${port##*:}"
case "$port" in ''|*[!0-9]*) port="" ;; esac
if [ -n "$port" ] && command -v "$SS" >/dev/null 2>&1; then
  t0=$SECONDS
  while held="$(timeout -k 2 10 "$SS" -Hltnp "sport = :$port" 2>/dev/null)" && [ -n "$held" ]; do
    if [ $((SECONDS - t0)) -ge "$PORT_WAIT_S" ]; then
      who="$(grep -oE 'users:\(\("[^"]+",pid=[0-9]+' <<< "$held" | head -1 | sed -E 's/users:\(\("([^"]+)",pid=([0-9]+)/\1, pid \2/')"
      echo "preflight: $UNIT gave up: port $port is already taken by another program${who:+ ($who)}, which its engine cannot share. Stop that program, then Load the lane again" >&2
      exit 78
    fi
    sleep 2
  done
fi

# 4. this start, and the watcher that notes its engine's first answer (in the unit's cgroup: it ends with the unit), on
# its loopback when it listens on every address, as the cockpit asks it
case "$URL" in http://0.0.0.0:*) URL="http://127.0.0.1:${URL#http://0.0.0.0:}" ;; esac
printf '%s %s\n' "$INV" "$(date +%s)" > "$STATE/run"
( ( t0=$SECONDS
    while [ $((SECONDS - t0)) -lt "$WATCH_S" ]; do
      if "$CURL" -fsS --noproxy '*' -o /dev/null -m 5 "$URL" 2>/dev/null; then
        printf '%s %s\n' "$INV" "$(date +%s)" > "$STATE/answered.new" && mv -f "$STATE/answered.new" "$STATE/answered"
        exit 0
      fi
      sleep "$POLL_S"
    done ) </dev/null >/dev/null 2>&1 & )
go "$@"
