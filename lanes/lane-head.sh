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
WATCH_S="${QWEN38_HEAD_WATCH_S:-7200}"     # how long it asks at most: no lane loads for 2 h
PORT_WAIT_S="${QWEN38_HEAD_PORT_WAIT_S:-20}"  # a program on its way out of the port, before it is taken for good
LONG_S="${QWEN38_HEAD_LONG_S:-120}"        # an engine that lived this long was loading
RETRY_S="${QWEN38_HEAD_RETRY_S:-600}"      # how long one that stops within seconds is tried again
UPTIME="${QWEN38_HEAD_UPTIME:-/proc/uptime}"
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

# 1. the guard gave up at this same start (its line is said again, so that it is the lane's last word): read first,
# before anything that would let the start go on without counting
if [ -n "$INV" ] && [ -f "$STATE/give-up" ] && IFS= read -r line < "$STATE/give-up" && [ "${line%% *}" = "$INV" ]; then
  echo "${line#* }" >&2
  exit 78
fi

# without systemd's id for this start, a folder to keep it in, or the curl its watcher asks with, nothing can be told
# from one start to the next: the start goes on as before (never a give-up on what it cannot see)
if [ -z "$INV" ] || ! command -v "$CURL" >/dev/null 2>&1 || ! mkdir -p "$STATE" 2>/dev/null; then
  go "$@"
fi

# 2. its engine stopped before it answered: twice in a row while it loaded, or within seconds for RETRY_S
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

# 3. its port taken by another program, at an address its engine cannot share: its own, every address (0.0.0.0, or ss's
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

# 4. this start, and the watcher that notes its engine's first answer (in the unit's cgroup: it ends with the unit), on
# its loopback when it listens on every address, as the cockpit asks it
case "$URL" in http://0.0.0.0:*) URL="http://127.0.0.1:${URL#http://0.0.0.0:}" ;; esac
printf '%s %s\n' "$INV" "$(up)" > "$STATE/run"   # now that its port is free: that wait is no part of its engine's life
( ( t0=$SECONDS
    while [ $((SECONDS - t0)) -lt "$WATCH_S" ]; do
      # how long its engine lived is read from this at the next start (a .new, then mv: never read half written)
      printf '%s %s\n' "$INV" "$(up)" > "$STATE/alive.new" && mv -f "$STATE/alive.new" "$STATE/alive"
      if "$CURL" -fsS --noproxy '*' -o /dev/null -m 5 "$URL" 2>/dev/null; then
        printf '%s %s\n' "$INV" "$(date +%s)" > "$STATE/answered.new" && mv -f "$STATE/answered.new" "$STATE/answered"
        exit 0
      fi
      sleep "$POLL_S"
    done ) </dev/null >/dev/null 2>&1 & )
go "$@"
