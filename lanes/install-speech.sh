#!/usr/bin/env bash
# Install the speech lane: speech recognition (Qwen3-ASR in llama.cpp's llama-server) and
# speech synthesis (Kokoro-82M), behind OpenAI-compatible audio routes, on the CPU alone.
# Idempotent, and safe to run alone.
#
#   ./lanes/install-speech.sh                 first install, or update in place
#   ./lanes/install-speech.sh --no-smoke      skip the round trip at the end
#   ./lanes/install-speech.sh --resume-stopped   retry a pending update with speech stopped, without a round trip
#   ./lanes/install-speech.sh --uninstall     remove the unit and the runtime (models kept)
#
# Variables: SPEECH_ASR (0.6b, the default, or 1.7b: French WER 9.7% against 5.6% here,
# 2.7 GB against 4.2 GB, half of real time against real time; or cohere-nano, Cohere Transcribe
# 2.0 Nano, 14 languages, on a newer llama.cpp built beside the other), SPEECH_VOICE (af_heart; GET /v1/voices lists the 41, by language),
# SPEECH_PORT (30024), SPEECH_BIND (127.0.0.1), SPEECH_BOOT=1 (start it with the box),
# SPEECH_LANE_DIR (~/.local/share/qwen38-speech).
#
# WHY THE CPU. Measured on the reference box on 2026-10-05 (docs/speech-lane.md): on the
# GPU, a busy speech lane took 45% of the flash lane's decode, and beside flash after long
# agent prompts a new CUDA context failed to start with 17.6 GiB of MemAvailable. On the
# small cores, with each engine on cores of its own, the flash lane did not move. So this
# lane hides the GPU, takes the small cores only, and runs beside any other lane.
#
# IN THE ONE COMMAND since v1.58.0: ./install.sh runs this (its speech_step; --no-speech
# leaves it out of a run), whole on a box without the lane, with --no-smoke on one that has
# it. It is not started at boot unless SPEECH_BOOT=1: running, it holds 2.5 to 2.7 GB of
# host memory (4.2 with the 1.7B) that a flash lane's long prompts also want.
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
UNIT=qwen38-speech.service
INSTALLED="/etc/systemd/system/$UNIT"
die(){ printf '\n'"${C_ERR-}"'ERROR:'"${C_OFF-}"' %s\n' "$*" >&2; exit 1; }
step(){ printf '\n'"${C_STEP-}${C_MARK-}"'%s'"${C_OFF-}"'\n' "$*"; }
# what the lanes' installers share; this one takes host_packages from it
# shellcheck source=lanes/lanes.sh
. "$HERE/lanes/lanes.sh"

# Under sudo every path below moves to /root. install.sh refuses the same way.
if [ "$(id -u)" = "0" ] && [ "${ALLOW_ROOT:-0}" != "1" ]; then
  die "run this as the user who will use the box, not as root (everything it installs is addressed from \$HOME)."
fi

SMOKE=1; ACTION=install; RESUME_STOPPED=0
for a in "$@"; do case "$a" in
  --no-smoke) SMOKE=0 ;;
  --resume-stopped) RESUME_STOPPED=1; SMOKE=0 ;;
  --uninstall) ACTION=uninstall ;;
  -h|--help) awk 'NR == 1 { next } /^#/ { print; next } { exit }' "$0"; exit 0 ;;
  *) die "unknown option: $a" ;;
esac; done
if [ "$RESUME_STOPPED" -eq 1 ]; then
  [[ $ACTION == install && ${SPEECH_BOOT:-0} != 1 ]] || die "--resume-stopped cannot be used with --uninstall or SPEECH_BOOT=1"
fi

# What the installed unit and launcher say, so a re-run without variables changes nothing.
installed(){ { grep -m1 -E "^$1=" "$INSTALLED" 2>/dev/null || true; } | cut -d= -f2-; }
CONFIG_DIR="$HOME/.config/qwen38"
# Hold the same lock through install and uninstall, before reading the launcher.
# Keep the directory after unlocking so a second caller always sees the same inode.
lock_dir="$CONFIG_DIR/.speech-install"
mkdir -p -- "$lock_dir"
[[ -d $lock_dir && ! -L $lock_dir ]] || die "unexpected path: $lock_dir"
exec {speech_lock}<"$lock_dir"
flock -n "$speech_lock" || die "another speech update is running"
LAUNCHER="$CONFIG_DIR/launch-speech.sh"
# Every occurrence, last one kept: the recognizer's --host and --port come first in the
# launcher, the routes' own after them.
launcher_flag(){ { grep -oE -- "$1 [^ \\\\]+" "$LAUNCHER" 2>/dev/null || true; } | awk '{print $2}' | tail -1; }
# Read back one slash at a time, as unit_hf_cache reads the cache (lanes.sh): a unit rendered from a
# home with a trailing slash says "//", and its own spelling kept it as it was at every update.
LANE_DIR="${SPEECH_LANE_DIR:-$(installed WorkingDirectory | tr -s /)}"; LANE_DIR="${LANE_DIR:-$HOME/.local/share/qwen38-speech}"
VENV="$LANE_DIR/venv"
LLAMA_DIR="$LANE_DIR/llama.cpp"
MODELS="$LANE_DIR/models"
PORT="${SPEECH_PORT:-$(launcher_flag --port)}"; PORT="${PORT:-30024}"
ASR_PORT=$((PORT + 1))
VOICE="${SPEECH_VOICE:-$(launcher_flag --default-voice)}"; VOICE="${VOICE:-af_heart}"
ASR_SIZE="${SPEECH_ASR:-}"
if [ -z "$ASR_SIZE" ]; then
  case "$(launcher_flag --asr-name)" in qwen3-asr-1.7b) ASR_SIZE=1.7b ;; cohere-transcribe-2.0-nano) ASR_SIZE=cohere-nano ;; *) ASR_SIZE=0.6b ;; esac
fi

# The pins. llama.cpp is the commit the lane was measured with (master on 2026-10-05,
# which carries Qwen3-ASR since #19441 and /v1/audio/transcriptions since #21863). The
# recognizer's GGUF are ggml-org's, at the revision measured, each file checked by sha256.
LLAMA_CPP_PIN="${SPEECH_LLAMA_CPP_PIN:-6c59c40076c00eab49754dc955d7652d93f9e125}"
# Cohere Transcribe needs #34034 (2026-12-11); master on 2026-12-20 also has the short-clip fixes #34578 and #34993.
# Its own pin, so that the Qwen3-ASR recognizers keep the commit they were measured with.
COHERE_LLAMA_CPP_PIN="6a72ead8115d17ffe8d37bd32d49cd1135548f96"
# And its own build, beside the other in llama.cpp/ (build-cohere/, its stamp .qwen38-built-cohere): one source tree, checked
# out at the commit being built, and a build directory for each pin. Built over the other, a change of SPEECH_ASR replaced
# the llama-server the installed lane runs before its models were here, and a run that stopped there (a download that
# fails, a build that fails) left the installed recognizer on a llama.cpp it was not measured with: at Cohere's pin a
# Qwen3-ASR recognizer no longer gets its language hint, for one (its server-chat.cpp; review of PR #103).
# Nothing the installed lane runs is touched before the launcher of step 5 names this run's recognizer. The Qwen3-ASR
# recognizers keep build/ and .qwen38-built, where every installed lane has them: no update builds them again.
LLAMA_FLAVOR=""
case "$ASR_SIZE" in
  0.6b)
    ASR_REPO="ggml-org/Qwen3-ASR-0.6B-GGUF"; ASR_REV="928ab958557df9aa2ef1c93e0e83c7ad0933fae2"
    ASR_FILE="Qwen3-ASR-0.6B-Q8_0.gguf"; ASR_SHA="bca259818b50ca7c4c05e9bdb35a5dc04fa039653a6d6f3f0f331f96f6aa1971"
    MMPROJ_FILE="mmproj-Qwen3-ASR-0.6B-Q8_0.gguf"; MMPROJ_SHA="41a342b5e4c514e968cb756de6cd1b7be39eff43c44c57a2ef5fc6522e36603d"
    MEM_HIGH=4G; MEM_MAX=5G; MEM_NOTE="about 2.7 GB with the 0.6B"; MODELS_GB=2 ;;
  1.7b)
    ASR_REPO="ggml-org/Qwen3-ASR-1.7B-GGUF"; ASR_REV="36a678687ba7d07a74ca70ccb0e36902e005fb80"
    ASR_FILE="Qwen3-ASR-1.7B-Q8_0.gguf"; ASR_SHA="58e22d0532d4eacaf034cfac17a6fed159f37c41390c710186783be439d1fc57"
    MMPROJ_FILE="mmproj-Qwen3-ASR-1.7B-Q8_0.gguf"; MMPROJ_SHA="46c1d533af3f354ceb37ce855dbceff7da7fa7cf1e6a523df3b13440bd164c0d"
    MEM_HIGH=6G; MEM_MAX=7G; MEM_NOTE="about 4.2 GB with the 1.7B"; MODELS_GB=3 ;;
  cohere-nano)
    ASR_REPO="ggml-org/cohere-transcribe-2.0-nano-GGUF"; ASR_REV="b136349f147af4160b079e667e00601eda37a4a8"
    ASR_FILE="cohere-transcribe-2.0-nano-Q8_0.gguf"; ASR_SHA="f74c2d3aad7fd4d21a35d4f073c52f773174f23f08e45714310defbc5ca711b7"
    MMPROJ_FILE="mmproj-cohere-transcribe-2.0-nano-Q8_0.gguf"; MMPROJ_SHA="8d63b09ac86cea21f190e35a3e7dabd0a1357499590fa9c7984c6e72c51ef90c"
    LLAMA_CPP_PIN="${SPEECH_LLAMA_CPP_PIN:-$COHERE_LLAMA_CPP_PIN}"; LLAMA_FLAVOR="-cohere"
    # The 0.6B's caps, though the lane whole holds less, 1.5 GiB at its peak on the reference box (2026-12-25)
    MEM_HIGH=4G; MEM_MAX=5G; MEM_NOTE="about 1.6 GB with Cohere's"; MODELS_GB=1 ;;
  *) die "SPEECH_ASR takes 0.6b, 1.7b or cohere-nano, got: $ASR_SIZE" ;;
esac
case "$ASR_SIZE" in cohere-nano) ASR_NAME=cohere-transcribe-2.0-nano ;; *) ASR_NAME="qwen3-asr-$ASR_SIZE" ;; esac
ASR_CTX=8192   # tokens: about seven minutes of speech in one pass; the routes send pieces of 30 s
# Cohere's slot holds its training context, 4096 (its config's max_position_embeddings; 12.5 audio tokens a second,
# 100 frames taken one in eight): llama-server caps the slot there, and the routes' guard has to know where it ends
[ "$ASR_SIZE" = cohere-nano ] && ASR_CTX=4096
# Kokoro-82M (Apache-2.0) as kokoro-onnx publishes it, checked by sha256.
KOKORO_URL="https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
KOKORO_MODEL_FILE="kokoro-v1.0.onnx"; KOKORO_MODEL_SHA="7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5"
KOKORO_VOICES_FILE="voices-v1.0.bin";  KOKORO_VOICES_SHA="bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"
RUNTIME_GB=2   # llama.cpp's source and build, and the venv (168 MB)

# Loopback: the routes have no key, as for the image and video lanes, and neither the cockpit
# nor the proxy relays them: programs on the box reach them, another machine through an SSH
# tunnel. SPEECH_BIND overrides it for someone who means to, and is told what it costs.
BIND="${SPEECH_BIND:-$(launcher_flag --host)}"; BIND="${BIND:-127.0.0.1}"
case "$BIND" in
  127.0.0.1|localhost) ;;
  *) echo "WARNING: binding $BIND. These routes have no API key, so anyone who can reach that"
     echo "         address can transcribe and speak on this box. Loopback, and an SSH tunnel from"
     echo "         another machine, is the intended shape." ;;
esac
case "$BIND" in
  *[!0-9.]*|""|*..*) [ "$BIND" = localhost ] || die "SPEECH_BIND takes an IPv4 address, got: $BIND" ;;
esac

# The small cores, from the CPUs' own maximum frequencies: on the GB10 the ten Cortex-A725
# (2.8 GHz, CPUs 0-4 and 10-14) against the ten Cortex-X925 (3.9 GHz). The recognizer gets
# the first half and the voice the second, each with as many threads as cores. A CPU with
# one kind of core is split down the middle instead.
small_cores(){  # stdin: "CPU MAXMHZ" lines; stdout: the CPUs of the slowest kind, sorted
  awk 'NF==2 && $1 ~ /^[0-9]+$/ { mhz[$1]=int($2); if (min=="" || int($2)<min) min=int($2); n++ }
       END { k=0; for (c in mhz) if (mhz[c]==min) k++
             for (c in mhz) if (mhz[c]==min || k<4) print c }' | sort -n
}
CORES="$(lscpu -e=CPU,MAXMHZ 2>/dev/null | tail -n +2 | small_cores | paste -sd' ' -)"
read -r -a CORE_LIST <<< "$CORES"
[ "${#CORE_LIST[@]}" -ge 2 ] || die "could not read the CPUs' frequencies (lscpu -e=CPU,MAXMHZ); this lane splits them between its two engines."
HALF=$(( ${#CORE_LIST[@]} / 2 ))
ASR_CPUS="$(printf '%s\n' "${CORE_LIST[@]:0:$HALF}" | paste -sd, -)"
TTS_CPUS="$(printf '%s\n' "${CORE_LIST[@]:$HALF}" | paste -sd, -)"
ASR_THREADS=$HALF; TTS_THREADS=$(( ${#CORE_LIST[@]} - HALF ))
UNIT_CPUS="$(printf '%s\n' "${CORE_LIST[@]}" | paste -sd' ' -)"

if [ "$ACTION" = uninstall ]; then
  step "Removing the speech lane"
  remove_unit=0
  if [ -f "$INSTALLED" ]; then
    sudo systemctl disable --now "$UNIT" || die "could not disable and stop $UNIT. Keeping its files."
    remove_unit=1
  fi
  # A running service can outlive its unit file.
  state="$(systemctl show -p ActiveState --value "$UNIT")" || die "cannot confirm $UNIT stopped. Keeping its files."
  case "$state" in
    inactive|failed) ;;
    *) die "cannot confirm $UNIT stopped. Keeping its files." ;;
  esac
  if [ "$remove_unit" -eq 1 ]; then
    sudo rm -f "$INSTALLED"; sudo systemctl daemon-reload
    echo "unit removed"
  fi
  # and install.sh's marker of a lane that had not proved it serves, beside the launcher
  rm -f "$LAUNCHER" "${LAUNCHER%/*}/speech.unproved" "${LAUNCHER%/*}/speech.reload" "${LAUNCHER%/*}/speech.restore"
  # Only what this script put there: LANE_DIR can be shared with other work. The models
  # stay, as the image and video lanes keep their weights: the reclaim command is printed.
  if [ -d "$LANE_DIR" ]; then
    rm -rf "$VENV" "$LLAMA_DIR"
    rm -f "$LANE_DIR/speech-server.py"
    echo "runtime removed: $VENV, $LLAMA_DIR and the routes' script"
    if [ -d "$MODELS" ]; then
      echo "the models are left in $MODELS ($(du -sh "$MODELS" 2>/dev/null | cut -f1)); delete them yourself if you want the space:"
      echo "  rm -rf $MODELS && rmdir $LANE_DIR"
    else
      rmdir "$LANE_DIR" 2>/dev/null || echo "kept $LANE_DIR: it holds files the speech lane did not put there"
    fi
  fi
  exit 0
fi

step "1/6 Preflight"
case "$(uname -m)" in aarch64|arm64) : ;; *) die "this lane is verified on the DGX Spark's ARM64 GB10 only (this box is $(uname -m))." ;; esac
# Run from a terminal, this installs what the lane needs and the box lacks (lanes.sh
# host_packages), each tool by the package that has it. The checks below, as before, say what
# could not be put in.
HOST_PKGS=()
for t in git:git curl:curl cmake:cmake c++:build-essential sha256sum:coreutils taskset:util-linux; do
  command -v "${t%%:*}" >/dev/null || HOST_PKGS+=("${t#*:}")
done
command -v ffmpeg >/dev/null || HOST_PKGS+=(ffmpeg)
python3 -c 'import venv, ensurepip' 2>/dev/null || HOST_PKGS+=(python3-venv)
[ "${#HOST_PKGS[@]}" -eq 0 ] || host_packages "the speech lane" "${HOST_PKGS[@]}" || true
for t in git curl cmake c++ sha256sum taskset; do
  command -v "$t" >/dev/null || die "$t is missing. Fix: sudo apt-get install -y git curl cmake build-essential coreutils util-linux"
done
# ffmpeg reads what llama.cpp's decoder does not (a phone's m4a, a browser's webm or ogg) and
# lets the routes cut a long recording into pieces. The video lane needs it too.
command -v ffmpeg >/dev/null || die "ffmpeg is missing: the speech lane reads audio of any format with it, and cuts long recordings into pieces. Fix: sudo apt-get install -y ffmpeg"
# ensurepip, not just venv: a box without python3-venv makes a venv with no pip.
python3 -c 'import venv, ensurepip' 2>/dev/null || die "python3-venv is missing (a venv made without it has no pip). Fix: sudo apt-get install -y python3-venv"
existing(){ local p="$1"; while [ ! -e "$p" ]; do p="$(dirname "$p")"; done; printf '%s\n' "$p"; }
free_gb(){ { df -BG --output=avail "$(existing "$1")" 2>/dev/null || true; } | tail -1 | tr -dc '0-9'; }
FREE="$(free_gb "$LANE_DIR")"; WANT=$((MODELS_GB + RUNTIME_GB + 1))
[ "${FREE:-0}" -ge "$WANT" ] || die "${FREE:-?} GiB free under $LANE_DIR, this lane needs about $WANT GiB. Free some space, or point SPEECH_LANE_DIR at a bigger disk."
# The ports must be ours or free: another service on them would answer the proof.
for p in "$PORT" "$ASR_PORT"; do
  if ss -ltnH "sport = :$p" 2>/dev/null | grep -q . && ! systemctl is-active --quiet "$UNIT" 2>/dev/null; then
    die "port $p is taken by another program; set SPEECH_PORT (this lane uses it and the next one)."
  fi
done
echo "OK: $(uname -m), recognizer $ASR_NAME, default voice $VOICE, recognizer on CPUs $ASR_CPUS and voice on $TTS_CPUS"

# Whatever this run changes that the running lane reads (the build, the routes' script, a
# model, the launcher, the unit) restarts it at the end of step 5.
CHANGED=0
# A copy can succeed before a later step fails. A matching file on the
# next run does not mean the service or systemd has read it.
RELOAD="$CONFIG_DIR/speech.reload"
save_reload(){
  local tmp
  tmp="$(mktemp "$RELOAD.XXXXXXXX")" || return 1
  printf '%s\n' "$1" > "$tmp" && mv -fT -- "$tmp" "$RELOAD" || { rm -f "$tmp"; return 1; }
}
MUTATING=0
before_change(){
  # A failed check or download before touching any live file is no
  # reason to restart a working service on the next run.
  if [ "$MUTATING" -eq 0 ]; then
    save_reload reload || die "could not record the pending speech update"
    MUTATING=1
  fi
}
speech_boot_id(){
  [[ $1 =~ ^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$ && $1 != 00000000-0000-0000-0000-000000000000 ]]
}
speech_run(){
  local report boot id at
  report="$(systemctl show "$UNIT" -p ActiveState -p InvocationID -p StateChangeTimestampMonotonic)" || return 1
  grep -qx "ActiveState=$1" <<< "$report" || return 1
  boot="$(cat /proc/sys/kernel/random/boot_id)" || return 1
  id="$(sed -n 's/^InvocationID=//p' <<< "$report")"
  at="$(sed -n 's/^StateChangeTimestampMonotonic=//p' <<< "$report")"
  speech_boot_id "$boot" && [[ $id =~ ^[0-9a-f]{32}$ && $id != 00000000000000000000000000000000 && $at =~ ^[1-9][0-9]{0,17}$ ]] || return 1
  printf '%s %s %s %s\n' "$1" "$boot" "$id" "$at"
}
speech_advanced(){  # same boot, a different active invocation, strictly later
  local boot id at next_boot next_id next_at
  [[ $1 =~ ^active\ [0-9a-f-]{36}\ [0-9a-f]{32}\ [1-9][0-9]{0,17}$ ]] || return 1
  read -r _ boot id at <<< "$1"
  read -r _ next_boot next_id next_at <<< "$2"
  [[ $boot = "$next_boot" && $id != 00000000000000000000000000000000 && $id != "$next_id" && $next_at -gt $at ]]
}
speech_applied(){
  local previous id boot current
  [[ $1 =~ ^active\ [0-9a-f-]{36}\ [0-9a-f]{32}\ [1-9][0-9]{0,17}$ ]] || return 1
  read -r _ previous id _ <<< "$1"
  speech_boot_id "$previous" && [ "$id" != 00000000000000000000000000000000 ] || return 1
  boot="$(cat /proc/sys/kernel/random/boot_id)" && speech_boot_id "$boot" || return 1
  # Neither the old job nor the stale process can survive a reboot.
  [ "$previous" = "$boot" ] || return 0
  if current="$(speech_run active)"; then
    speech_advanced "$1" "$current"
  else
    # A deferred restart was never requested. An explicit stop settles it.
    [ "$2" = deferred ] && current="$(systemctl show -p ActiveState --value "$UNIT")" && [ "$current" = inactive ]
  fi
}
check_owed(){
  local state
  [ "$OWED" != reload ] || return 0
  state="${OWED%% *}"
  [[ $state = active ]] && [ "$(speech_run "$state")" = "$OWED" ] \
    || die "cannot confirm the previous speech restart. Check $UNIT and $RELOAD. If deliberately stopped, retry with --resume-stopped"
}
speech_stopped(){
  local report
  report="$(systemctl show "$UNIT" -p ActiveState -p MainPID -p Job)" \
    && grep -qx "ActiveState=${1:-inactive}" <<< "$report" \
    && grep -qx 'MainPID=0' <<< "$report" \
    && grep -qx 'Job=' <<< "$report"
}
require_stopped(){
  speech_stopped || die "cannot confirm $UNIT is inactive with no queued job. Keeping $RELOAD"
}
# If a temporary start outlived its caller, a retry must not mistake it
# for a service the operator wanted to leave running.
RESTORE="$CONFIG_DIR/speech.restore"
if [ -e "$RESTORE" ] || [ -L "$RESTORE" ]; then
  [[ -f $RESTORE && ! -L $RESTORE ]] || die "unexpected path: $RESTORE"
  # A failed start (including the launcher's exit 78) may stay failed.
  # It can be retried once the process and job are gone. It never counts
  # as a successful proof.
  speech_stopped || speech_stopped failed || die "a temporary speech start is unresolved. Check $UNIT and retry with speech stopped"
  rm -f "$RESTORE"
fi
OWED=reload
RECHECK=0
if [ "${RESUME_STOPPED:-0}" -eq 1 ]; then
  # Never tell the operator to discard an uncertain stamp. Even a matching
  # unit may still need daemon-reload. Keep the stamp on any failure.
  [[ -f $RELOAD && ! -L $RELOAD ]] || die "expected a pending update in $RELOAD"
  require_stopped
  CHANGED=1
  RECHECK=1
elif [ -e "$RELOAD" ] || [ -L "$RELOAD" ]; then
  [[ -f $RELOAD && ! -L $RELOAD ]] || die "unexpected path: $RELOAD"
  OWED="$(cat "$RELOAD")"
  # The active stamp was saved after the files and daemon-reload. A
  # completed restart may have outlived its caller. Do not replay it.
  kind="${OWED%% *}"
  if [[ $OWED == "deferred active "* ]]; then OWED="${OWED#deferred }"; fi
  if speech_applied "$OWED" "$kind"; then
    OWED=reload
  else
    check_owed
    CHANGED=1
    RECHECK=1
  fi
else
  # Updates from before speech.reload could fail after copying the server.
  if [ -e "$CONFIG_DIR/speech.unproved" ] && lane_serves_older "$UNIT" "$LANE_DIR/speech-server.py" "$LAUNCHER" "$INSTALLED"; then
    CHANGED=1
    RECHECK=1
  fi
fi

# Keep a failed or interrupted round trip visible to a later install.sh,
# including one requested directly through this installer.
if [ "$SMOKE" -eq 1 ]; then
  unproved="$CONFIG_DIR/speech.unproved"
  if [ ! -e "$unproved" ]; then (set -C; : > "$unproved") || die "cannot record the pending speech proof"; fi
  [[ -f $unproved && ! -L $unproved ]] || die "unexpected path: $unproved"
fi

step "2/6 llama.cpp at ${LLAMA_CPP_PIN:0:12}, the recognizer's server, built for the CPU"
mkdir -p "$LANE_DIR"
LLAMA_BUILD="$LLAMA_DIR/build$LLAMA_FLAVOR"
STAMP="$LLAMA_DIR/.qwen38-built$LLAMA_FLAVOR"; BUILD_LOG="$LLAMA_DIR/qwen38-build.log"
if [ "$(cat "$STAMP" 2>/dev/null || true)" = "$LLAMA_CPP_PIN" ] && [ -x "$LLAMA_BUILD/bin/llama-server" ]; then
  echo "already built at the pin"
else
  # One commit, not the history: a shallow fetch of the pin is a few tens of MB.
  [ -d "$LLAMA_DIR/.git" ] || git init -q "$LLAMA_DIR"
  git -C "$LLAMA_DIR" fetch -q --depth 1 https://github.com/ggml-org/llama.cpp.git "$LLAMA_CPP_PIN" \
    || die "could not fetch llama.cpp at $LLAMA_CPP_PIN (no internet, or the commit is gone upstream)."
  git -C "$LLAMA_DIR" -c advice.detachedHead=false checkout -q --force FETCH_HEAD
  # No CUDA (nothing here may touch the GPU), no HTTPS client (the installer downloads),
  # no tests or examples: only llama-server, tuned for this CPU by the native build.
  # On the small cores, as the lane will run: the box keeps serving while it compiles. And
  # no more jobs than a third of the free memory in GB: the box may be serving, and its
  # memory edge is the one place a compile could hurt it.
  JOBS=$(( $(awk '/^MemAvailable:/ { print int($2 / 1048576) }' /proc/meminfo) / 3 ))
  [ "$JOBS" -ge 1 ] || JOBS=1; [ "$JOBS" -le "${#CORE_LIST[@]}" ] || JOBS=${#CORE_LIST[@]}
  # And no web UI: llama.cpp's build downloads a prebuilt one from a Hugging Face bucket by build number,
  # and a shallow fetch has build number 1, which is not there, so it took "latest". The day upstream's
  # UI changed its files, this commit's own check refused them ("UI: missing required asset(s)") and
  # every new install failed (issue #75, 2026-11-22). The lane serves an API, never that page. A build
  # directory that failed that way keeps the downloaded files and would embed them again: they go first.
  before_change
  rm -rf "$LLAMA_BUILD/tools/ui"
  cmake -S "$LLAMA_DIR" -B "$LLAMA_BUILD" -DCMAKE_BUILD_TYPE=Release -DGGML_CUDA=OFF \
    -DLLAMA_OPENSSL=OFF -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF \
    -DLLAMA_USE_PREBUILT_UI=OFF -DLLAMA_BUILD_UI=OFF > "$BUILD_LOG" 2>&1 \
    && taskset -c "$ASR_CPUS,$TTS_CPUS" cmake --build "$LLAMA_BUILD" -j "$JOBS" --target llama-server \
       >> "$BUILD_LOG" 2>&1 \
    || { tail -20 "$BUILD_LOG"; die "the llama.cpp build failed; the lines above and $BUILD_LOG say why."; }
  printf '%s\n' "$LLAMA_CPP_PIN" > "$STAMP"; CHANGED=1
  echo "built: $LLAMA_BUILD/bin/llama-server"
fi
LLAMA_SERVER="$LLAMA_BUILD/bin/llama-server"

step "3/6 Python runtime ($VENV)"
NEW_VENV=0
if [ ! -x "$VENV/bin/python" ] || ! "$VENV/bin/python" -m pip --version >/dev/null 2>&1; then
  before_change
  python3 -m venv --clear "$VENV" || die "could not make the venv at $VENV"
  NEW_VENV=1
fi
# The pins this venv was filled from, by the sha256 of the requirements file: a venv already at them asks PyPI
# nothing. install.sh runs this at every update since v1.58.0, and "pip install --upgrade pip" asked the index each
# time, with nothing to say its failure: an update made while PyPI did not answer ended this installer on a lane
# that was installed and serving (review of v1.58.0, 2026-11-23).
REQ_SHA="$(sha256sum "$HERE/servers/speech-requirements.txt" | cut -d' ' -f1)"; REQ_STAMP="$VENV/.qwen38-requirements"
if [ "$NEW_VENV" -eq 0 ] && [ "$(cat "$REQ_STAMP" 2>/dev/null || true)" = "$REQ_SHA" ]; then
  echo "packages already at this release's pins"
else
  # (a freeze that fails is an empty list, not the end of this script under pipefail)
  pkgs(){ { "$VENV/bin/python" -m pip freeze 2>/dev/null || true; } | sha256sum; }
  PKGS_BEFORE="$(pkgs)"
  before_change
  # pip's own upgrade is a convenience on a new venv, never a reason to stop
  [ "$NEW_VENV" -eq 0 ] || "$VENV/bin/python" -m pip install --quiet --upgrade pip >/dev/null 2>&1 || true
  # Wheels only: every pin has an aarch64 wheel, so nothing is compiled and no header or
  # compiler is needed (the image and video lanes learned that the hard way with python3-dev).
  "$VENV/bin/pip" install --quiet --only-binary :all: -r "$HERE/servers/speech-requirements.txt" \
    || die "the venv's packages did not install. Causes: no internet, or PyPI without a wheel for this Python (python3 --version should say 3.12)."
  printf '%s\n' "$REQ_SHA" > "$REQ_STAMP"
  # a running lane serves the packages it loaded: restarted only when one moved
  [ "$PKGS_BEFORE" = "$(pkgs)" ] || CHANGED=1
fi
cmp -s "$HERE/servers/speech-server.py" "$LANE_DIR/speech-server.py" \
  || { before_change; install -m 644 "$HERE/servers/speech-server.py" "$LANE_DIR/speech-server.py"; CHANGED=1; }
echo "venv ready: kokoro-onnx $("$VENV/bin/python" -c 'import importlib.metadata as m; print(m.version("kokoro-onnx"))')"

step "4/6 Models ($MODELS)"
mkdir -p "$MODELS"
fetch(){  # $1 url, $2 file, $3 sha256: download once, check, keep only a file that matches
  local url="$1" out="$MODELS/$2" sha="$3"
  if [ -f "$out" ] && [ "$(sha256sum "$out" | cut -d' ' -f1)" = "$sha" ]; then
    echo "   $2: present"; return 0
  fi
  # The token goes to Hugging Face only, and on curl's standard input: a process's arguments
  # are any local user's to read (ps).
  local auth=() header=""
  if [ -n "${HF_TOKEN:-}" ]; then
    case "$url" in https://huggingface.co/*) auth=(-H @-); header="Authorization: Bearer $HF_TOKEN" ;; esac
  fi
  curl -fL --retry 3 --retry-delay 5 -C - "${auth[@]}" -o "$out.part" "$url" <<< "$header" \
    || die "could not download $2 from $url (no internet, or HuggingFace throttling: set HF_TOKEN). Re-running resumes."
  [ "$(sha256sum "$out.part" | cut -d' ' -f1)" = "$sha" ] \
    || { rm -f "$out.part"; die "$2 does not match its pinned sha256: not keeping it."; }
  before_change
  mv "$out.part" "$out"; CHANGED=1; echo "   $2: downloaded and checked"
}
fetch "https://huggingface.co/$ASR_REPO/resolve/$ASR_REV/$ASR_FILE" "$ASR_FILE" "$ASR_SHA"
fetch "https://huggingface.co/$ASR_REPO/resolve/$ASR_REV/$MMPROJ_FILE" "$MMPROJ_FILE" "$MMPROJ_SHA"
fetch "$KOKORO_URL/$KOKORO_MODEL_FILE" "$KOKORO_MODEL_FILE" "$KOKORO_MODEL_SHA"
fetch "$KOKORO_URL/$KOKORO_VOICES_FILE" "$KOKORO_VOICES_FILE" "$KOKORO_VOICES_SHA"
"$VENV/bin/python" - "$MODELS/$KOKORO_MODEL_FILE" "$MODELS/$KOKORO_VOICES_FILE" "$VOICE" <<'PY' || die "SPEECH_VOICE=$VOICE is not one of the voices this lane speaks with (listed above)."
import sys
from kokoro_onnx import Kokoro
# The languages speech-server.py speaks (its LANG_OF_PREFIX): not Japanese, not Mandarin.
voices = [v for v in sorted(Kokoro(sys.argv[1], sys.argv[2]).get_voices()) if v[:1] in "abefhip"]
if sys.argv[3] not in voices:
    print("the voices this lane speaks with: " + " ".join(voices)); sys.exit(1)
PY

step "5/6 Service"
mkdir -p "$CONFIG_DIR"
render(){  # $1 template: every placeholder this lane fills
  sed -e "s|__USER__|$(id -un)|g" -e "s|__GROUP__|$(id -gn "$(id -un)")|g" -e "s|__HOME__|$HOME|g" \
      -e "s|__SPEECH_LANE_DIR__|$LANE_DIR|g" -e "s|__SPEECH_VENV__|$VENV|g" \
      -e "s|__SPEECH_PORT__|$PORT|g" -e "s|__SPEECH_BIND__|$BIND|g" -e "s|__ASR_PORT__|$ASR_PORT|g" \
      -e "s|__SPEECH_VOICE__|$VOICE|g" -e "s|__SPEECH_CPUS__|$UNIT_CPUS|g" \
      -e "s|__ASR_CPUS__|$ASR_CPUS|g" -e "s|__TTS_CPUS__|$TTS_CPUS|g" \
      -e "s|__ASR_THREADS__|$ASR_THREADS|g" -e "s|__TTS_THREADS__|$TTS_THREADS|g" \
      -e "s|__LLAMA_SERVER__|$LLAMA_SERVER|g" -e "s|__ASR_NAME__|$ASR_NAME|g" -e "s|__ASR_CTX__|$ASR_CTX|g" \
      -e "s|__ASR_MODEL__|$MODELS/$ASR_FILE|g" -e "s|__ASR_MMPROJ__|$MODELS/$MMPROJ_FILE|g" \
      -e "s|__KOKORO_MODEL__|$MODELS/$KOKORO_MODEL_FILE|g" -e "s|__KOKORO_VOICES__|$MODELS/$KOKORO_VOICES_FILE|g" \
      -e "s|__SPEECH_MEM_HIGH__|$MEM_HIGH|g" -e "s|__SPEECH_MEM_MAX__|$MEM_MAX|g" -e "s|__SPEECH_MEM_NOTE__|$MEM_NOTE|g" \
      "$1"
}
RENDER_UNIT="$(mktemp)"; RENDER_LAUNCH="$(mktemp)"; trap 'rm -f "$RENDER_UNIT" "$RENDER_LAUNCH"' EXIT
render "$HERE/systemd/qwen38-speech.service.template" > "$RENDER_UNIT"
render "$HERE/systemd/qwen38-speech-launch.sh.template" > "$RENDER_LAUNCH"
for f in "$RENDER_UNIT" "$RENDER_LAUNCH"; do
  grep -q '__[A-Z][A-Z0-9_]*__' "$f" && die "a template still holds an unsubstituted placeholder: $(grep -o '__[A-Z][A-Z0-9_]*__' "$f" | sort -u | tr '\n' ' ')"
done
if ! cmp -s "$RENDER_LAUNCH" "$LAUNCHER"; then
  before_change
  install -m 755 "$RENDER_LAUNCH" "$LAUNCHER"; CHANGED=1
fi
# The other recognizer's files, after a SPEECH_ASR change: only the files this lane names, by the two names each recognizer
# has, and only now that the launcher names this run's. They went in step 4, before the voice was checked and the launcher
# written: a run that stopped between the two left a launcher that names files that were gone (review of PR #103).
for f in "$MODELS"/Qwen3-ASR-*.gguf "$MODELS"/mmproj-Qwen3-ASR-*.gguf \
         "$MODELS"/cohere-transcribe-*.gguf "$MODELS"/mmproj-cohere-transcribe-*.gguf; do
  [ -e "$f" ] || continue
  case "$(basename "$f")" in "$ASR_FILE"|"$MMPROJ_FILE") ;; *) rm -f "$f"; echo "   removed $(basename "$f"), not the recognizer this run installs" ;; esac
done
if [ -f "$INSTALLED" ] && sudo cmp -s "$RENDER_UNIT" "$INSTALLED"; then
  echo "unit unchanged"
  [ "$RECHECK" -eq 0 ] || sudo systemctl daemon-reload
else
  before_change
  sudo install -m 644 "$RENDER_UNIT" "$INSTALLED"; sudo systemctl daemon-reload; CHANGED=1
  echo "unit installed at $INSTALLED"
fi
# A running lane serves what it read when it started: anything this run changed needs a restart.
DEFERRED=0
if [ "${RESUME_STOPPED:-0}" -eq 1 ]; then
  require_stopped
elif [ "$CHANGED" -eq 1 ]; then
  if [ "$OWED" = reload ]; then
    state="$(systemctl show -p ActiveState --value "$UNIT")"
  else
    check_owed
    state="${OWED%% *}"
  fi
  case "$state" in
    active)
      before="$(speech_run active)" || die "cannot identify the running speech lane"
      [ "$OWED" = reload ] || [ "$before" = "$OWED" ] || die "speech changed before restart"
      if systemctl -q is-active qwen38-deepseek-v41.service || systemctl -q is-enabled qwen38-deepseek-v41.service; then
        save_reload "deferred $before"
        [ "$SMOKE" -eq 0 ] || die "speech restart deferred while DeepSeek V4.1 is running or enabled at boot"
        DEFERRED=1
        echo "Speech files installed. Restart pending while DeepSeek V4.1 is running or enabled at boot."
      else
        save_reload "$before"
        if ! sudo systemctl try-restart "$UNIT"; then
          after="$(speech_run active || true)"
          [ "$after" = "$before" ] || speech_advanced "$before" "$after" || save_reload uncertain
          die "speech restart failed. Check $UNIT before retrying"
        fi
        after="$(speech_run active)" || die "speech is not active after restart"
        speech_advanced "$before" "$after" || die "no new speech invocation confirmed"
        echo "restarted, to serve what this run installed"
      fi ;;
    failed) : ;;
    inactive) : ;;
    *) die "speech is $state. Retry when its state is stable" ;;
  esac
fi
[ "$DEFERRED" -eq 1 ] || rm -f "$RELOAD"
# Asked to run with the box: from now on, not only from the next boot. Beside the DeepSeek V4.1 Flash 1214 lane, serving
# or the boot lane, its launcher refuses to start (exit 78): said so, where it said running (found in review, 2026-12-17)
if [ "${SPEECH_BOOT:-0}" = "1" ]; then
  enable=(--now)
  if systemctl -q is-active qwen38-deepseek-v41.service 2>/dev/null || systemctl -q is-enabled qwen38-deepseek-v41.service 2>/dev/null; then
    enable=()
  fi
  sudo systemctl enable "${enable[@]}" "$UNIT" || die "could not enable $UNIT. Check its status before retrying."
  enabled="$(systemctl show -p UnitFileState --value "$UNIT")" && [ "$enabled" = enabled ] \
    || die "cannot confirm $UNIT is enabled at boot. Check its status before retrying."
  if [ "${#enable[@]}" -eq 0 ]; then
    echo "enabled at boot, start deferred while DeepSeek V4.1 is running or enabled at boot (SPEECH_BOOT=1)"
  else
    systemctl is-active --quiet "$UNIT" || die "enabled $UNIT but it is not active. Check its journal."
    echo "enabled at boot and running (SPEECH_BOOT=1)"
  fi
fi

if [ "$SMOKE" -eq 0 ]; then step "Done (round trip skipped)"; exit 0; fi
# The DeepSeek V4.1 Flash 1214 lane takes the box alone: this lane's launcher refuses to start beside it, or while it is the
# boot lane, and its round trip waited 3 min for an answer that could not come. Refused at once, the lane installed.
DS4_UNIT=qwen38-deepseek-v41.service
if systemctl -q is-active "$DS4_UNIT" 2>/dev/null || systemctl -q is-enabled "$DS4_UNIT" 2>/dev/null; then
  die "the round trip is not run: $DS4_UNIT takes the box alone, and this lane does not start beside it, nor while it is the boot lane. The lane is installed: load another lane, then run this again, or pass --no-smoke."
fi

step "6/6 Proving it serves (one sentence spoken, then heard back)"
state="$(systemctl show -p ActiveState --value "$UNIT")" || die "cannot confirm $UNIT state before the round trip"
case "$state" in
  active) KEEP=1 ;;
  inactive|failed) KEEP=0 ;;
  *) die "speech is $state. Retry when its state is stable" ;;
esac
if [ "${SPEECH_BOOT:-0}" = "1" ] && [ "$KEEP" = 0 ]; then die "$UNIT is no longer active"; fi
SMOKE_DIR="$(mktemp -d)"
PROVING=""
TEMPORARY=0
START_ID=""
start_records_available(){
  # With no usable start records we could neither identify a temporary
  # invocation nor clean it up safely. Only request the ID field.
  sudo journalctl -b --quiet -n 20 -o cat --output-fields=INVOCATION_ID _PID=1 JOB_TYPE=start JOB_RESULT=done \
    | grep -Ex '[0-9a-f]{32}' | grep -vx '00000000000000000000000000000000' >/dev/null
}
start_receipt(){
  # A failed start command can still have enqueued a job. Only PID 1's
  # record of that very job can tie a lost reply to a running service.
  local job id delay
  job="$(awk -v unit="$UNIT/start." '$NF == unit && NF > 1 {print $(NF-1)}' "$SMOKE_DIR/start")" || return 1
  [[ $job =~ ^[1-9][0-9]{0,9}$ ]] || return 1
  # journald may still be catching up when systemctl returns.
  for delay in 0 0.1 0.3 1; do
    [ "$delay" = 0 ] || sleep "$delay"
    id="$(sudo journalctl -b --quiet -o cat --output-fields=INVOCATION_ID _PID=1 "UNIT=$UNIT" \
        "JOB_ID=$job" JOB_TYPE=start JOB_RESULT=done)" || return 1
    [ -z "$id" ] || break
  done
  [[ $id =~ ^[0-9a-f]{32}$ && $id != 00000000000000000000000000000000 ]] || return 1
  printf '%s\n' "$id"
}
finish_proof(){
  local expected="$PROVING" current temporary="$TEMPORARY" report ok=1
  if [ "${1:-}" = cleanup ]; then ok=0; fi # the proof already failed
  PROVING=""  # only one stop, even if it fails
  TEMPORARY=0
  if [ "$temporary" = 0 ]; then
    [ -n "$expected" ] || return 0
    current="$(speech_run active)" && [ "$current" = "$expected" ]
    return
  fi
  if speech_stopped; then
    rm -f "$RESTORE" || return 1
    return "$ok"  # already gone before we could verify the round trip
  fi
  [ -n "$START_ID" ] || return 1
  report="$(systemctl show "$UNIT" -p ActiveState -p SubState -p InvocationID -p StateChangeTimestampMonotonic -p Job)" || return 1
  grep -qx "InvocationID=$START_ID" <<< "$report" && grep -qx 'Job=' <<< "$report" || return 1
  if grep -qx 'ActiveState=active' <<< "$report"; then
    if [ -n "$expected" ]; then
      grep -qx "StateChangeTimestampMonotonic=${expected##* }" <<< "$report" || return 1
      ok=0
    fi
  else
    # A crash can leave this same invocation waiting for RestartSec.
    # Cancel its retry, but never count the failed check as a success.
    grep -qx 'ActiveState=activating' <<< "$report" && grep -qx 'SubState=auto-restart' <<< "$report" || return 1
  fi
  sudo systemctl stop "$UNIT" --job-mode=fail || return 1
  speech_stopped && rm -f "$RESTORE" || return 1
  return "$ok"
}
cleanup(){
  local status=$?
  if ! finish_proof cleanup; then
    echo "could not confirm the original speech state. Check $UNIT before retrying." >&2
    status=1
  fi
  rm -f "$RENDER_UNIT" "$RENDER_LAUNCH"; rm -rf "$SMOKE_DIR"
  exit "$status"
}
trap cleanup EXIT
if [ "$KEEP" = 0 ]; then
  start_records_available || die "cannot verify systemd start records. Start $UNIT yourself and retry to test a running service"
  speech_stopped "$state" || die "speech changed before the temporary start"
  (set -C; : > "$RESTORE") || die "cannot record the temporary speech start"
  TEMPORARY=1
  started=1
  { sudo systemctl start "$UNIT" --job-mode=fail --show-transaction; } >"$SMOKE_DIR/start" 2>&1 || started=0
  START_ID="$(start_receipt || true)"
  if [ "$started" = 0 ]; then
    cat "$SMOKE_DIR/start" >&2
    die "could not start $UNIT. Check its status before retrying."
  fi
  [ -n "$START_ID" ] || die "cannot identify the temporary start job. Check $UNIT before retrying."
fi
PROVING="$(speech_run active)" || die "cannot identify the active speech service. Check $UNIT before retrying."
if [[ -n $START_ID && $PROVING != *" $START_ID "* ]]; then
  PROVING=""
  die "speech changed during start. Check $UNIT before retrying."
fi
proof_live(){
  local current
  current="$(speech_run active)" && [ "$current" = "$PROVING" ] \
    || die "speech changed during the audio check. Check $UNIT before retrying."
}
# The unit retries after ten seconds. Check between probes while the
# original invocation can still be identified and its retry cancelled.
READY=0
checking_since=$SECONDS
for i in $(seq 1 60); do
  if curl -fsS -m 5 "http://$BIND:$PORT/health" >/dev/null 2>&1; then READY=1; fi
  proof_live
  [ "$READY" = 0 ] || break
  if [ "$i" -lt 60 ]; then sleep 3; fi
done
[ "$READY" -eq 1 ] || { sudo journalctl -u "$UNIT" -n 40 --no-pager || true; die "the lane did not answer /health after 60 checks. Check the service journal."; }
echo "   up after ~$(( SECONDS - checking_since )) s"
SAY="The speech lane on this box can hear what it says."
CODE=$(curl -sS -o "$SMOKE_DIR/say.wav" -w '%{http_code}' -m 120 "http://$BIND:$PORT/v1/audio/speech" \
  -H 'Content-Type: application/json' -d "{\"input\":\"$SAY\",\"voice\":\"af_heart\"}" || true)
[ "$CODE" = 200 ] || { head -c 300 "$SMOKE_DIR/say.wav" 2>/dev/null; echo; sudo journalctl -u "$UNIT" -n 30 --no-pager || true; die "the voice did not answer (HTTP ${CODE:-000})."; }
proof_live
CODE=$(curl -sS -o "$SMOKE_DIR/heard.json" -w '%{http_code}' -m 300 "http://$BIND:$PORT/v1/audio/transcriptions" \
  -F "file=@$SMOKE_DIR/say.wav" -F language=en || true)
[ "$CODE" = 200 ] || { head -c 300 "$SMOKE_DIR/heard.json" 2>/dev/null; echo; sudo journalctl -u "$UNIT" -n 30 --no-pager || true; die "the recognizer did not answer (HTTP ${CODE:-000})."; }
python3 - "$SMOKE_DIR/say.wav" "$SMOKE_DIR/heard.json" "$SAY" <<'PY' || die "the round trip came back wrong: the voice or the recognizer does not work as measured."
import json, re, sys, wave
with wave.open(sys.argv[1]) as w:
    seconds = w.getnframes() / w.getframerate()
heard = json.load(open(sys.argv[2]))["text"]
words = lambda s: re.sub(r"[^\w\s]", " ", s.lower()).split()
said, got = words(sys.argv[3]), words(heard)
missing = [w for w in said if w not in got]
print(f"   spoken: {seconds:.1f} s of audio; heard back: \"{heard}\"")
sys.exit(0 if seconds > 1 and len(missing) <= 1 and "<asr_text>" not in heard else 1)
PY
proof_live
group="$(systemctl show -p ControlGroup --value "$UNIT" 2>/dev/null)"
CG="/sys/fs/cgroup$group"
if [[ $group == /?* && -r $CG/cpu.stat ]]; then
  sleep 3
  proof_live
  read -r t0 _ < /proc/uptime
  U0=$(awk '/^usage_usec/{print $2}' "$CG/cpu.stat")
  sleep 5
  proof_live
  sleep 5
  U1=$(awk '/^usage_usec/{print $2}' "$CG/cpu.stat")
  read -r t1 _ < /proc/uptime
  echo "   at rest: $(LC_ALL=C awk -v a="$U0" -v b="$U1" -v t="$t0" -v u="$t1" 'BEGIN{printf "%.2f", (b-a)/1e6/(u-t)}') CPU cores"
  # What the processes hold, not the cgroup's count: that one leaves out the model's pages
  # when something else read them into the page cache first (the download, on a first run).
  RSS_KB=$(for p in $(cat "$CG/cgroup.procs" 2>/dev/null); do awk '/^VmRSS:/ { print $2 }' "/proc/$p/status" 2>/dev/null; done | awk '{ s += $1 } END { print s + 0 }')
  echo "   memory : $(awk -v k="$RSS_KB" 'BEGIN { printf "%.1f GiB", k / 1048576 }') resident"
fi

# Do not count another invocation's reply or leave a temporary service running silently.
finish_proof || die "could not confirm the original speech state. Check $UNIT before retrying."
rm -f "$CONFIG_DIR/speech.unproved"
step "Done: the speech lane is installed and proved it hears what it says, on $BIND:$PORT"
echo "  transcribe : curl http://$BIND:$PORT/v1/audio/transcriptions -F file=@audio.wav -F language=en"
echo "  speak      : curl http://$BIND:$PORT/v1/audio/speech -H 'Content-Type: application/json' \\"
echo "                 -d '{\"input\":\"Hello\",\"voice\":\"$VOICE\"}' -o hello.wav"
echo "  voices     : curl http://$BIND:$PORT/v1/voices"
if [ "$KEEP" -eq 1 ]; then
  echo "  it is running, and stays running"
else
  echo "  start/stop : sudo systemctl start $UNIT   (and stop; SPEECH_BOOT=1 ./lanes/install-speech.sh starts it with the box)"
fi
