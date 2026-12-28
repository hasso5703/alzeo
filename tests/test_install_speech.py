#!/usr/bin/env python3
"""install-speech.sh: its pins, its core split, its renders and its guards, run as written.

The speech lane runs on the CPU alone, on the small cores, beside whichever lane serves
(docs/speech-lane.md). These read the installer's own lines and run its functions in bash
against fake lscpu output and fake paths: nothing is installed, nothing is downloaded.
"""
import hashlib
import pathlib
import re
import subprocess
import tempfile
import unittest
__import__('sys').path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent))
from layout import where  # noqa: E402  (v1.64.2: each file in its role's folder)

REPO = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = (REPO / "lanes/install-speech.sh").read_text()
UNIT_T = (REPO / "systemd/qwen38-speech.service.template").read_text()
LAUNCH_T = (REPO / "systemd/qwen38-speech-launch.sh.template").read_text()
REQS = (REPO / "servers/speech-requirements.txt").read_text()


def function(name):
    """The text of a bash function of the installer, from `name(){` to its closing brace:
    the one line of a function written on one line, or down to the first `}` alone."""
    start = SCRIPT.index(f"{name}(){{")
    line = SCRIPT[start:SCRIPT.index("\n", start)]
    if line.rstrip().endswith("}"):
        return line + "\n"
    return SCRIPT[start:SCRIPT.index("\n}\n", start) + 3]


def bash(script, stdin=""):
    r = subprocess.run(["bash", "-c", "set -euo pipefail\n" + script], input=stdin,
                       capture_output=True, text=True, timeout=30)
    return r.returncode, r.stdout, r.stderr


GB10 = "CPU MAXMHZ\n" + "".join(f"{c} {3900.0 if c in range(5, 10) or c in range(15, 20) else 2808.0:.4f}\n"
                                for c in range(20))


class Pins(unittest.TestCase):
    def test_every_download_is_pinned_and_checked(self):
        self.assertRegex(SCRIPT, r'LLAMA_CPP_PIN="\$\{SPEECH_LLAMA_CPP_PIN:-[0-9a-f]{40}\}"')
        revs = re.findall(r'ASR_REV="([0-9a-f]+)"', SCRIPT)
        shas = re.findall(r'_SHA="([0-9a-f]+)"', SCRIPT)
        self.assertEqual(len(revs), 3)
        self.assertTrue(all(len(r) == 40 for r in revs), revs)
        self.assertEqual(len(shas), 8)                 # three recognizers x (model, mmproj), Kokoro x 2
        self.assertTrue(all(len(s) == 64 for s in shas), shas)
        fetches = re.findall(r'^fetch "([^"]+)" "([^"]+)" "([^"]+)"$', SCRIPT, re.M)
        self.assertEqual(len(fetches), 4)
        for url, _, sha in fetches:
            self.assertTrue(sha.startswith("$") and sha.endswith("_SHA"), sha)
            if "huggingface.co" in url:
                self.assertIn("/resolve/$ASR_REV/", url)

    def test_the_token_never_reaches_curls_arguments(self):
        # Any user of the box reads a process's arguments (ps), and the token was one of
        # curl's (found in review, 2026-10-14): it goes on curl's standard input, and only to
        # Hugging Face.
        d = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(subprocess.run, ["rm", "-rf", str(d)])
        (d / "bin").mkdir()
        (d / "models").mkdir()
        stub = d / "bin" / "curl"
        stub.write_text('#!/bin/bash\nprintf "%s\\n" "$@" > "$SEEN/argv"; cat > "$SEEN/stdin"\n'
                        'while [ $# -gt 0 ]; do [ "$1" = -o ] && { printf weights > "$2"; break; }; shift; done\n')
        stub.chmod(0o755)
        sha = hashlib.sha256(b"weights").hexdigest()
        token = "hf_" + "Q" * 34
        for url, to_hf in (("https://huggingface.co/ggml-org/Qwen3-ASR-0.6B-GGUF/resolve/" + "0" * 40 + "/a.gguf", True),
                           ("https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/a.gguf", False)):
            with self.subTest(url=url):
                for f in ("argv", "stdin", "models/a.gguf"):
                    (d / f).unlink(missing_ok=True)
                code, _, err = bash(f'export PATH="{d}/bin:$PATH" SEEN="{d}" HF_TOKEN="{token}"\n'
                                    f'MODELS="{d}/models"; CHANGED=0\ndie(){{ echo "$*" >&2; exit 1; }}\n'
                                    f'MUTATING=0; RELOAD="{d}/reload"\n' + function("save_reload") + function("before_change")
                                    + function("fetch") + f'fetch "{url}" a.gguf {sha}\n')
                self.assertEqual(code, 0, err)
                argv = (d / "argv").read_text()
                self.assertNotIn(token, argv)
                self.assertEqual("@-" in argv.split(), to_hf)
                self.assertEqual(f"Authorization: Bearer {token}" in (d / "stdin").read_text(), to_hf)
                self.assertEqual((d / "models" / "a.gguf").read_text(), "weights")
                self.assertEqual((d / "reload").read_text(), "reload\n")
                (d / "reload").unlink()

    def test_a_file_that_does_not_match_is_not_kept(self):
        fetch = function("fetch")
        self.assertIn('rm -f "$out.part"; die', fetch)
        self.assertLess(fetch.index("sha256sum \"$out.part\""), fetch.index('mv "$out.part" "$out"'))

    def test_the_python_runtime_is_exact_and_wheels_only(self):
        lines = [ln for ln in REQS.splitlines() if ln and not ln.startswith("#")]
        self.assertTrue(lines)
        for ln in lines:
            self.assertRegex(ln, r"^[A-Za-z0-9_.\-]+==[0-9][0-9A-Za-z.]*$")
        self.assertIn('pip" install --quiet --only-binary :all: -r "$HERE/servers/speech-requirements.txt"', SCRIPT)


class TheSmallCores(unittest.TestCase):
    def cores(self, lscpu):
        code, out, err = bash(function("small_cores") + "\nsmall_cores | paste -sd' ' -", lscpu.split("\n", 1)[1])
        self.assertEqual(code, 0, err)
        return out.strip()

    def test_the_gb10s_small_cores_are_its_ten_a725(self):
        self.assertEqual(self.cores(GB10), "0 1 2 3 4 10 11 12 13 14")

    def test_one_kind_of_core_is_used_whole(self):
        self.assertEqual(self.cores("CPU MAXMHZ\n" + "".join(f"{c} 3000.0\n" for c in range(8))), "0 1 2 3 4 5 6 7")

    def test_too_few_slow_cores_means_all_of_them(self):
        lscpu = "CPU MAXMHZ\n0 1000.0\n1 1000.0\n" + "".join(f"{c} 3000.0\n" for c in range(2, 8))
        self.assertEqual(self.cores(lscpu), "0 1 2 3 4 5 6 7")

    def test_the_build_takes_no_more_jobs_than_the_free_memory_allows(self):
        start = SCRIPT.index("  JOBS=$((")
        end = SCRIPT.index("\n", SCRIPT.index('[ "$JOBS" -ge 1 ]', start)) + 1
        block = SCRIPT[start:end]
        for avail_gb, want in ((17, 5), (60, 10), (2, 1), (0, 1)):
            with self.subTest(avail_gb=avail_gb), tempfile.NamedTemporaryFile("w") as meminfo:
                meminfo.write(f"MemTotal: 130000000 kB\nMemAvailable: {avail_gb * 1048576 + 1000} kB\n")
                meminfo.flush()
                code, out, err = bash("CORE_LIST=(0 1 2 3 4 10 11 12 13 14)\n" +
                                      block.replace("/proc/meminfo", meminfo.name) + 'echo "$JOBS"')
                self.assertEqual(code, 0, err)
                self.assertEqual(out.strip(), str(want))

    def test_the_split_gives_each_engine_its_own_cores(self):
        start = SCRIPT.index('CORES="$(lscpu')
        end = SCRIPT.index("UNIT_CPUS=", start)
        end = SCRIPT.index("\n", end) + 1
        block = SCRIPT[start:end].replace("lscpu -e=CPU,MAXMHZ 2>/dev/null", "cat")
        code, out, err = bash("die(){ echo \"$*\" >&2; exit 1; }\n" + function("small_cores") + block +
                              'echo "$ASR_CPUS|$TTS_CPUS|$ASR_THREADS|$TTS_THREADS|$UNIT_CPUS"', GB10)
        self.assertEqual(code, 0, err)
        self.assertEqual(out.strip(), "0,1,2,3,4|10,11,12,13,14|5|5|0 1 2 3 4 10 11 12 13 14")


QWEN_PIN = re.search(r'^LLAMA_CPP_PIN="\$\{SPEECH_LLAMA_CPP_PIN:-([0-9a-f]{40})\}"', SCRIPT, re.M).group(1)
COHERE_PIN = re.search(r'^COHERE_LLAMA_CPP_PIN="([0-9a-f]{40})"', SCRIPT, re.M).group(1)
# the recognizer's settings (the pins and the case on SPEECH_ASR), and the step that builds llama.cpp, as written
SETTINGS = SCRIPT[SCRIPT.index("# The pins. llama.cpp is the commit"):SCRIPT.index("# Kokoro-82M (Apache-2.0)")]
BUILD_STEP = SCRIPT[SCRIPT.index('step "2/6 llama.cpp at'):SCRIPT.index('step "3/6 Python runtime')]
# git fetches nothing, and cmake's build writes a llama-server that says which commit it was built at, where a
# real build writes its own: in the directory it is given
BUILD_STUBS = """
CHANGED=0; ASR_CPUS=0; TTS_CPUS=1; CORE_LIST=(0 1)
step(){ :; }; die(){ echo "DIE: $*" >&2; exit 1; }
git(){ echo "git $*" >> "$CALLS"; }
taskset(){ shift 2; "$@"; }
cmake(){
  echo "cmake $*" >> "$CALLS"
  if [ "$1" = --build ]; then
    [ "${BUILD_FAILS:-0}" = 0 ] || return 1
    mkdir -p "$2/bin"; echo "built at $LLAMA_CPP_PIN" > "$2/bin/llama-server"; chmod +x "$2/bin/llama-server"
  fi
}
"""


class TheRecognizers(unittest.TestCase):
    """SPEECH_ASR changes the recognizer of an installed lane, and Cohere's needs a llama.cpp of another commit than
    the Qwen3-ASR ones. That change built the new commit over the llama-server the lane runs, in step 2, and removed
    the lane's models in step 4, before the launcher named anything else: a run that stopped after either (a model
    that does not download, a voice the lane lacks) left the installed recognizer on a llama.cpp it was not measured
    with, or a launcher that names files that are gone (review of PR #103)."""

    def lane(self, built_at=QWEN_PIN):
        d = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(subprocess.run, ["rm", "-rf", str(d)])
        bin_ = d / "lane/llama.cpp/build/bin"
        bin_.mkdir(parents=True)
        (bin_ / "llama-server").write_text(f"built at {built_at}\n")
        (bin_ / "llama-server").chmod(0o755)
        (d / "lane/llama.cpp/.qwen38-built").write_text(built_at + "\n")
        return d

    def build(self, d, size, fails=0):
        (d / "calls").write_text("")
        code, out, err = bash(f'CALLS="{d}/calls"; BUILD_FAILS={fails}; LANE_DIR="{d}/lane"; LLAMA_DIR="$LANE_DIR/llama.cpp"\n'
                              f'ASR_SIZE={size}; MUTATING=0; RELOAD="{d}/reload"\n' + function("save_reload")
                              + function("before_change") + BUILD_STUBS + SETTINGS + BUILD_STEP + 'echo "SERVER=$LLAMA_SERVER"\n')
        return code, out, err, (d / "calls").read_text()

    def test_cohere_is_built_beside_the_llama_server_the_installed_lane_runs(self):
        d = self.lane()
        installed = d / "lane/llama.cpp/build/bin/llama-server"
        code, out, err, calls = self.build(d, "cohere-nano")
        self.assertEqual(code, 0, err)
        server = pathlib.Path(re.search(r"^SERVER=(.+)$", out, re.M).group(1))
        self.assertEqual(server.read_text(), f"built at {COHERE_PIN}\n")
        # the lane's own, which its launcher names until step 5 writes another: as it was, and so is its stamp
        self.assertEqual(installed.read_text(), f"built at {QWEN_PIN}\n")
        self.assertEqual((d / "lane/llama.cpp/.qwen38-built").read_text(), QWEN_PIN + "\n")
        self.assertNotEqual(server, installed)
        # inside llama.cpp/ all the same: both uninstalls remove that folder whole, and upstream's .gitignore has /build*
        self.assertEqual(server.parent.parent.parent, d / "lane/llama.cpp")
        self.assertTrue(server.parent.parent.name.startswith("build"), server)
        self.assertIn(f"fetch -q --depth 1 https://github.com/ggml-org/llama.cpp.git {COHERE_PIN}", calls)

    def test_a_build_that_fails_leaves_the_installed_recognizer_its_llama_server(self):
        d = self.lane()
        code, out, err, _ = self.build(d, "cohere-nano", fails=1)
        self.assertEqual(code, 1, out)
        self.assertIn("DIE: the llama.cpp build failed", err)
        self.assertEqual((d / "lane/llama.cpp/build/bin/llama-server").read_text(), f"built at {QWEN_PIN}\n")
        self.assertEqual((d / "lane/llama.cpp/.qwen38-built").read_text(), QWEN_PIN + "\n")
        # and the installed recognizer is not built again by the next run without SPEECH_ASR
        code, out, err, calls = self.build(d, "0.6b")
        self.assertEqual((code, calls), (0, ""), err)
        self.assertIn("already built at the pin", out)

    def test_each_one_built_once_going_back_builds_nothing(self):
        d = self.lane()
        self.assertEqual(self.build(d, "cohere-nano")[0], 0)
        for size in ("0.6b", "cohere-nano", "1.7b"):
            with self.subTest(size=size):
                code, out, err, calls = self.build(d, size)
                self.assertEqual((code, calls), (0, ""), err)
                self.assertIn("already built at the pin", out)

    def test_an_installed_qwen3_asr_lane_keeps_its_build_and_its_stamp_where_they_are(self):
        # every box that has the lane: an update that moved either would build llama.cpp again, 2 min 20 s of ten cores
        for size in ("0.6b", "1.7b"):
            with self.subTest(size=size):
                d = self.lane()
                code, out, err, calls = self.build(d, size)
                self.assertEqual((code, calls), (0, ""), err)
                self.assertIn(f"SERVER={d}/lane/llama.cpp/build/bin/llama-server", out)

    def test_coheres_settings(self):
        code, out, err = bash('LANE_DIR=/l; LLAMA_DIR=/l/llama.cpp; ASR_SIZE=cohere-nano\ndie(){ exit 1; }\n' + SETTINGS +
                              'echo "$ASR_NAME|$ASR_CTX|$LLAMA_CPP_PIN|$ASR_REPO|$MEM_HIGH|$MEM_MAX"')
        self.assertEqual(code, 0, err)
        name, ctx, pin, repo, high, top = out.strip().split("|")
        # the model's training context (its config's max_position_embeddings): llama-server caps the slot there, and
        # the routes' "context filled" guard has to know where it ends
        self.assertEqual((ctx, pin, repo, high, top), ("4096", COHERE_PIN, "ggml-org/cohere-transcribe-2.0-nano-GGUF", "4G", "5G"))
        # the routes know the recognizer by this name: its languages, and its silent pieces (speech-server.py)
        self.assertTrue(name.startswith("cohere-transcribe"), name)
        self.assertIn('asr_name.startswith("cohere-transcribe")', (REPO / "servers/speech-server.py").read_text())
        # and a run without SPEECH_ASR reads it back from the launcher
        self.assertIn(f"{name}) ASR_SIZE=cohere-nano ;;", SCRIPT)

    REMOVAL = "# The other recognizer's files, after a SPEECH_ASR change"

    def removal(self):
        start = SCRIPT.index(self.REMOVAL)
        return SCRIPT[start:SCRIPT.index("\ndone\n", start) + 6]

    def test_the_other_recognizers_files_go_and_no_others(self):
        qwen = ["Qwen3-ASR-0.6B-Q8_0.gguf", "mmproj-Qwen3-ASR-0.6B-Q8_0.gguf"]
        cohere = ["cohere-transcribe-2.0-nano-Q8_0.gguf", "mmproj-cohere-transcribe-2.0-nano-Q8_0.gguf"]
        others = ["kokoro-v1.0.onnx", "voices-v1.0.bin", "my-cohere-transcribe-notes.gguf", "Qwen3-ASR-0.6B-Q8_0.gguf.part"]
        for kept, gone in ((cohere, qwen), (qwen, cohere)):
            with self.subTest(kept=kept[0]):
                d = pathlib.Path(tempfile.mkdtemp())
                self.addCleanup(subprocess.run, ["rm", "-rf", str(d)])
                for f in qwen + cohere + others:
                    (d / f).write_text("x")
                code, out, err = bash(f'MODELS="{d}"; ASR_FILE={kept[0]}; MMPROJ_FILE={kept[1]}\n' + self.removal())
                self.assertEqual(code, 0, err)
                self.assertEqual(sorted(f.name for f in d.iterdir()), sorted(kept + others))
                for f in gone:
                    self.assertIn(f"removed {f}, not the recognizer this run installs", out)

    def test_they_go_once_the_launcher_names_this_runs_recognizer(self):
        removal = SCRIPT.index(self.REMOVAL)
        self.assertEqual(SCRIPT.count(self.REMOVAL), 1)
        # after everything that can stop a run before the launcher is written: the downloads, the voice check, the renders
        for before in ('fetch "$KOKORO_URL/$KOKORO_VOICES_FILE"', 'die "SPEECH_VOICE=$VOICE is not one of the voices',
                       'die "a template still holds an unsubstituted placeholder',
                       'install -m 755 "$RENDER_LAUNCH" "$LAUNCHER"'):
            with self.subTest(before=before):
                self.assertLess(SCRIPT.index(before), removal)
        # and before the restart that makes a running lane read the launcher again
        self.assertLess(removal, SCRIPT.index('sudo systemctl try-restart "$UNIT"'))


RENDER_ENV = """
HOME=/home/u; LANE_DIR=/home/u/.local/share/qwen38-speech; VENV=$LANE_DIR/venv; MODELS=$LANE_DIR/models
PORT=31000; ASR_PORT=31001; BIND=127.0.0.1; VOICE=af_heart; UNIT_CPUS="0 1 2 3 4 10 11 12 13 14"
ASR_CPUS=0,1,2,3,4; TTS_CPUS=10,11,12,13,14; ASR_THREADS=5; TTS_THREADS=5
LLAMA_SERVER=$LANE_DIR/llama.cpp/build/bin/llama-server; ASR_NAME=qwen3-asr-0.6b; ASR_CTX=8192
ASR_FILE=Qwen3-ASR-0.6B-Q8_0.gguf; MMPROJ_FILE=mmproj-Qwen3-ASR-0.6B-Q8_0.gguf
KOKORO_MODEL_FILE=kokoro-v1.0.onnx; KOKORO_VOICES_FILE=voices-v1.0.bin
MEM_HIGH=4G; MEM_MAX=5G; MEM_NOTE="about 2.7 GB with the 0.6B"
"""


class TheRenders(unittest.TestCase):
    def render(self, template):
        code, out, err = bash(RENDER_ENV + function("render") + f'\nrender "{REPO}/{where(template)}"')
        self.assertEqual(code, 0, err)
        return out

    def test_no_placeholder_is_left(self):
        for t in ("qwen38-speech.service.template", "qwen38-speech-launch.sh.template"):
            with self.subTest(t):
                self.assertEqual(re.findall(r"__[A-Z][A-Z0-9_]*__", self.render(t)), [])

    def test_every_placeholder_of_the_templates_is_one_render_fills(self):
        filled = set(re.findall(r'-e "s\|(__[A-Z0-9_]+__)\|', function("render")))
        used = set(re.findall(r"__[A-Z][A-Z0-9_]*__", UNIT_T + LAUNCH_T))
        self.assertEqual(used - filled, set())

    def test_the_unit_keeps_off_the_gpu_and_the_big_cores(self):
        unit = self.render("qwen38-speech.service.template")
        self.assertIn("Environment=CUDA_VISIBLE_DEVICES=\n", unit)
        self.assertIn("CPUAffinity=0 1 2 3 4 10 11 12 13 14\n", unit)
        self.assertIn("MemoryMax=5G\n", unit)
        self.assertIn("PrivateTmp=yes\n", unit)                # uploads and espeak copies go with it
        self.assertNotRegex(unit, r"(?m)^Conflicts=")   # it runs beside any lane
        self.assertIn("RestartPreventExitStatus=78\n", unit)  # but its launcher's refusal (below), which a restart repeats
        self.assertIn("ExecStart=/bin/bash /home/u/.config/qwen38/launch-speech.sh\n", unit)

    def test_the_launcher_hides_the_gpu_and_splits_the_cores(self):
        launch = self.render("qwen38-speech-launch.sh.template")
        self.assertIn("export CUDA_VISIBLE_DEVICES=\n", launch)
        self.assertLess(launch.index("export CUDA_VISIBLE_DEVICES="), launch.index("taskset"))
        self.assertIn("taskset -c 0,1,2,3,4 /home/u/.local/share/qwen38-speech/llama.cpp/build/bin/llama-server", launch)
        self.assertIn("taskset -c 10,11,12,13,14 /home/u/.local/share/qwen38-speech/venv/bin/python", launch)
        self.assertIn("--host 127.0.0.1 --port 31001", launch)          # the recognizer: loopback only
        self.assertIn("-ngl 0 -t 5 -np 1 -c 8192", launch)
        self.assertIn("--asr-ctx 8192", launch)                         # the routes know where it ends
        self.assertIn("--no-webui", launch)
        self.assertIn("--cache-ram 0", launch)                          # no prompt cache of up to 8 GiB
        self.assertIn('wait -n "$ASR" "$FRONT"', launch)

    def test_the_launcher_refuses_to_start_beside_the_deepseek_lane(self):
        """The DeepSeek V4.1 Flash 1214 lane takes the box alone (about 4 GiB left at its lowest, 2026-12-17): the lanes beside
        every lane refuse to start beside it or while it is the boot lane, and this one started there (found in review,
        2026-12-17). Its exit 78 is one its unit does not restart."""
        launch = self.render("qwen38-speech-launch.sh.template")
        head = launch[:launch.index("export CUDA_VISIBLE_DEVICES=")]
        for active, enabled, refused in ((True, False, True), (False, True, True), (True, True, True), (False, False, False)):
            with self.subTest(active=active, enabled=enabled):
                stub = ('systemctl(){ case "$2 $3" in '
                        f'"is-active qwen38-deepseek-v41.service") return {0 if active else 3} ;; '
                        f'"is-enabled qwen38-deepseek-v41.service") return {0 if enabled else 1} ;; esac; return 1; }}\n'
                        'sleep(){ :; }\n')
                code, out, err = bash(stub + head + "echo PASSED\n")
                if refused:
                    self.assertEqual((code, out), (78, ""), err)
                    self.assertIn("preflight: qwen38-speech.service lacks room: qwen38-deepseek-v41.service takes the box alone, "
                                  "about 4 GiB left at its lowest: load another lane, then start this one again", err)
                else:
                    self.assertEqual((code, out.strip()), (0, "PASSED"), err)
        # before either engine starts
        self.assertLess(launch.index("exit 78"), launch.index("taskset"))

    def test_an_update_reads_the_routes_port_and_bind_back_not_the_recognizers(self):
        launch = self.render("qwen38-speech-launch.sh.template").replace("--host 127.0.0.1 --port 31000",
                                                                          "--host 10.0.0.5 --port 31000")
        fd, name = tempfile.mkstemp(suffix=".sh")
        tmp = pathlib.Path(name)
        self.addCleanup(tmp.unlink)
        with open(fd, "w") as f:
            f.write(launch)
        code, out, err = bash(f'LAUNCHER="{tmp}"\n' + function("launcher_flag") +
                              '\necho "$(launcher_flag --port) $(launcher_flag --host) $(launcher_flag --asr-name) $(launcher_flag --default-voice)"')
        self.assertEqual(code, 0, err)
        self.assertEqual(out.split(), ["31000", "10.0.0.5", "qwen3-asr-0.6b", "af_heart"])


class TheGuards(unittest.TestCase):
    def test_root_is_refused_and_tools_are_checked_first(self):
        self.assertIn('if [ "$(id -u)" = "0" ] && [ "${ALLOW_ROOT:-0}" != "1" ]', SCRIPT)
        self.assertIn("for t in git curl cmake c++ sha256sum taskset; do", SCRIPT)
        self.assertIn("python3 -c 'import venv, ensurepip'", SCRIPT)
        self.assertIn('command -v ffmpeg >/dev/null || die', SCRIPT)

    def test_the_build_never_asks_for_cuda(self):
        self.assertIn("-DGGML_CUDA=OFF", SCRIPT)
        self.assertNotRegex(SCRIPT, r"GGML_CUDA=ON")

    def test_the_build_downloads_no_web_ui(self):
        # issue #75 (2026-11-22): llama.cpp's build fetches a prebuilt web UI from a Hugging Face bucket, by
        # build number, and a shallow fetch of the pin has build number 1, which is not there, so it took
        # "latest": the day upstream's UI changed its files, the pinned commit's own check refused them
        # ("UI: missing required asset(s)") and every new install of the lane failed. The lane serves an API,
        # never that page: the build asks for no prebuilt UI, and none is built with npm either.
        build = SCRIPT[SCRIPT.index('cmake -S "$LLAMA_DIR" -B "$LLAMA_BUILD"'):SCRIPT.index("--target llama-server")]
        self.assertIn("-DLLAMA_USE_PREBUILT_UI=OFF", build)
        self.assertIn("-DLLAMA_BUILD_UI=OFF", build)
        # a build directory that failed on those files keeps them, and the build embeds what it finds
        # there even with the download off (measured 2026-11-23: "embedding stale assets", same error):
        # they are removed before the configure step
        self.assertLess(SCRIPT.index('rm -rf "$LLAMA_BUILD/tools/ui"'), SCRIPT.index('cmake -S "$LLAMA_DIR" -B "$LLAMA_BUILD"'))

    def test_it_is_not_started_at_boot_unless_asked(self):
        self.assertEqual(len(re.findall(r"systemctl enable", SCRIPT)), 1)
        i = SCRIPT.index("# Asked to run with the box:")
        block = SCRIPT[i:SCRIPT.index('if [ "$SMOKE" -eq 0 ]; then step "Done (round trip skipped)"', i)]
        for value in ("unset SPEECH_BOOT", "SPEECH_BOOT=0", "SPEECH_BOOT=other"):
            code, out, err = bash(f"{value}\nsudo(){{ exit 98; }}\nsystemctl(){{ exit 99; }}\n" + block)
            self.assertEqual((code, out, err), (0, "", ""))

    def test_the_proof_checks_the_transcript(self):
        self.assertIn('"<asr_text>" not in heard', SCRIPT)

    def test_its_round_trip_is_refused_at_once_beside_the_deepseek_lane(self):
        """Its launcher refuses to start beside the DeepSeek lane or while it is the boot lane: the round trip waited 3 min
        for /health there (found in review, 2026-12-17). It stops at once, before it starts the unit, and says why."""
        i = SCRIPT.index('if [ "$SMOKE" -eq 0 ]; then step "Done (round trip skipped)"; exit 0; fi')
        block = SCRIPT[i:SCRIPT.index('step "6/6 Proving it serves', i)]
        for active, enabled, refused in ((True, False, True), (False, True, True), (False, False, False)):
            with self.subTest(active=active, enabled=enabled):
                env = ("SMOKE=1\nstep(){ :; }\ndie(){ echo \"DIE: $*\" >&2; exit 1; }\n"
                       'systemctl(){ case "$2 $3" in '
                       f'"is-active qwen38-deepseek-v41.service") return {0 if active else 3} ;; '
                       f'"is-enabled qwen38-deepseek-v41.service") return {0 if enabled else 1} ;; esac; return 1; }}\n')
                code, out, err = bash(env + block + "echo PROOF-STARTS\n")
                if refused:
                    self.assertEqual((code, out), (1, ""), err)
                    self.assertIn("DIE: the round trip is not run: qwen38-deepseek-v41.service takes the box alone", err)
                else:
                    self.assertEqual((code, out.strip()), (0, "PROOF-STARTS"), err)

    def test_asked_to_start_with_the_box_beside_the_deepseek_lane_it_says_it_does_not_run(self):
        """SPEECH_BOOT=1 beside the DeepSeek V4.1 Flash 1214 lane, serving or the boot lane: its launcher refuses to start
        (exit 78) a second after systemd started it, and the installer said "enabled at boot and running" (found in
        review, 2026-12-17)."""
        i = SCRIPT.index("# Asked to run with the box: from now on, not only from the next boot.")
        block = SCRIPT[i:SCRIPT.index('if [ "$SMOKE" -eq 0 ]; then step "Done (round trip skipped)"; exit 0; fi', i)]
        for active, enabled, alone in ((True, False, True), (False, True, True), (False, False, False)):
            with self.subTest(active=active, enabled=enabled):
                env = ('SPEECH_BOOT=1; UNIT=qwen38-speech.service; called=""\nsudo(){ called+="$*"; }\n'
                       'systemctl(){ case "$2 $3" in '
                       '"-p UnitFileState") echo enabled; return 0 ;; '
                       '"--quiet qwen38-speech.service") return 0 ;; '
                       f'"is-active qwen38-deepseek-v41.service") return {0 if active else 3} ;; '
                       f'"is-enabled qwen38-deepseek-v41.service") return {0 if enabled else 1} ;; esac; return 1; }}\n')
                code, out, err = bash(env + block + '\necho "$called" >&2')
                self.assertEqual(code, 0, err)
                if alone:
                    self.assertEqual(err.strip(), "systemctl enable qwen38-speech.service")
                    self.assertIn("start deferred", out)
                    self.assertIn("DeepSeek V4.1", out)
                else:
                    self.assertEqual(err.strip(), "systemctl enable --now qwen38-speech.service")
                    self.assertEqual(out.strip(), "enabled at boot and running (SPEECH_BOOT=1)")

    def test_enable_failure_cannot_report_success(self):
        i = SCRIPT.index("# Asked to run with the box:")
        block = SCRIPT[i:SCRIPT.index('if [ "$SMOKE" -eq 0 ]; then step "Done (round trip skipped)"', i)]
        env = ('SPEECH_BOOT=1; UNIT=qwen38-speech.service\nsudo(){ return 1; }\nsystemctl(){ return 1; }\n'
               'die(){ echo "$*" >&2; exit 1; }\n')
        code, out, err = bash(env + block)
        self.assertNotEqual(code, 0)
        self.assertNotIn("enabled at boot", out)
        self.assertIn("could not enable", err)

    def test_enable_must_be_confirmed_at_boot_even_if_the_service_is_running(self):
        i = SCRIPT.index("# Asked to run with the box:")
        block = SCRIPT[i:SCRIPT.index('if [ "$SMOKE" -eq 0 ]; then step "Done (round trip skipped)"', i)]
        for ds in (0, 1):
            for enabled in ("disabled", "enabled-runtime", "static", ""):
                with self.subTest(deepseek=ds, state=enabled):
                    env = ('SPEECH_BOOT=1; UNIT=qwen38-speech.service\nsudo(){ :; }\n'
                           'die(){ echo "$*" >&2; exit 1; }\n'
                           'systemctl(){ case "$1" in is-active) return 0 ;; '
                           f'-q) return {ds} ;; show) echo "{enabled}" ;; *) exit 91 ;; esac; }}\n')
                    code, out, err = bash(env + block)
                    self.assertEqual(code, 1, (out, err))
                    self.assertNotIn("enabled at boot", out)
                    self.assertIn("confirm", err)

    def uninstall(self, with_models):
        """The --uninstall branch as written, against a lane folder of the test's own, with
        no unit installed (so no sudo is asked for)."""
        block = SCRIPT[SCRIPT.index('if [ "$ACTION" = uninstall ]; then'):SCRIPT.index('step "1/6 Preflight"')]
        d = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(subprocess.run, ["rm", "-rf", str(d)])
        lane = d / "lane"
        for sub in ("venv/bin", "llama.cpp/build/bin", "models"):
            (lane / sub).mkdir(parents=True)
        (lane / "llama.cpp" / "qwen38-build.log").write_text("log")
        (lane / "speech-server.py").write_text("routes")
        if with_models:
            (lane / "models" / "Qwen3-ASR-0.6B-Q8_0.gguf").write_text("weights")
        else:
            (lane / "models").rmdir()
        launcher = d / "launch-speech.sh"
        launcher.write_text("launcher")
        env = (f"ACTION=uninstall; UNIT=qwen38-speech.service; INSTALLED={d}/no-unit; LAUNCHER={launcher}\n"
               f"LANE_DIR={lane}; VENV={lane}/venv; LLAMA_DIR={lane}/llama.cpp; MODELS={lane}/models\n"
               'systemctl(){ [[ $* == "show -p ActiveState --value $UNIT" ]] || exit 90; echo inactive; }\n'
               "step(){ :; }\nsudo(){ echo \"sudo $*\" >&2; return 1; }\n")
        code, out, err = bash(env + block)
        self.assertEqual(code, 0, err)
        self.assertNotIn("sudo", err)
        self.assertFalse(launcher.exists())
        return lane, out

    def test_the_uninstall_keeps_the_models_and_says_how_to_reclaim_them(self):
        lane, out = self.uninstall(with_models=True)
        self.assertEqual(sorted(p.name for p in lane.iterdir()), ["models"])
        self.assertTrue((lane / "models" / "Qwen3-ASR-0.6B-Q8_0.gguf").exists())
        self.assertIn(f"rm -rf {lane}/models", out)

    def test_the_uninstall_without_models_leaves_nothing(self):
        lane, out = self.uninstall(with_models=False)
        self.assertFalse(lane.exists(), out)

    def test_the_voice_check_speaks_the_languages_the_routes_speak(self):
        # the installer refuses a SPEECH_VOICE the routes would refuse at every request
        import importlib.util
        spec = importlib.util.spec_from_file_location("speech_server", REPO / "servers/speech-server.py")
        ss = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ss)
        served = re.search(r'if v\[:1\] in "([a-z]+)"\]', SCRIPT).group(1)
        self.assertEqual(sorted(served), sorted(ss.LANG_OF_PREFIX))

    def test_the_script_parses(self):
        r = subprocess.run(["bash", "-n", str(REPO / "lanes/install-speech.sh")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
