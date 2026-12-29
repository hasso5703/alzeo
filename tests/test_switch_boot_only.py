#!/usr/bin/env python3
"""switch-model.sh <target> --boot-only: the lane of that target starts at boot, and nothing else changes.

The cockpit's "Start at boot" (a lane's card in Lanes, the "At boot" panel in Now) ran the whole switch: it verified the
checkpoint, put the unit in and moved the boot, and then pointed opencode's default model, its limits and its compaction
at the boot lane while another lane served, and restarted opencode-web when they changed, which cut a reply of the
Agent's; its sheet said "It never restarts anything" (code review, 2026-12-23). --boot-only does the switch up to the
boot, as it is, and stops there: no client is pointed anywhere, no service restarts, the lane that serves goes on
serving. Every target takes it (Nano's is its --nano-boot-only).

Two halves: every branch of the switch, read as written, reaches its end of the boot before any client or restart; and
the 27B lane's switch, run as written on a copy whose units are this test's files, with a fake docker, sudo and
systemctl, and the real client tools: its plain switch is the control that points opencode and restarts opencode-web.
"""
import hashlib
import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest
__import__('sys').path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent))
from layout import mkfile, where  # noqa: E402  (v1.64.2: each file in its role's folder)

REPO = pathlib.Path(__file__).resolve().parents[1]
TEXT = (REPO / "switch-model.sh").read_text()
TARGETS = re.search(r'^case "\$CHOICE" in ([a-z0-9|-]+)\) ;;', TEXT, re.M).group(1).split("|")
# the SGLang text targets, switched by the script's last part (its case of TARGET_REPO=)
SGLANG = re.findall(r"^  ([a-z0-9-]+)\)\s+TARGET_REPO=", TEXT, re.M)
# what the end of the boot comes after, and what a client or a service is
BOOT_OPS = ("sudo systemctl enable ", "sudo systemctl daemon-reload", "text_lane_note ", 'conformity.py" choose', "unit_pending_clear ")
CLIENT_OPS = ("oc-point-default.py", "oc-merge-limits.py", "pi-gen.py", "opencode-web", "opencode.off", "oc-limits.sh", "OC_USER_CFG", "muse_glimmer_clients")


def branches():
    """{target: the text of its branch}: each `if [ "$CHOICE" = ... ]; then` at the left margin to its `  exit 0` and `fi`,
    and the SGLang targets' part from its first line to the end."""
    out = {}
    for m in re.finditer(r'^if (?:\[ "\$CHOICE" = "[a-z0-9-]+" \](?: \|\| )?)+; then\n', TEXT, re.M):
        end = TEXT.index("\n  exit 0\nfi\n", m.end())
        for t in re.findall(r'"\$CHOICE" = "([a-z0-9-]+)"', m.group(0)):
            out[t] = TEXT[m.start():end]
    start = TEXT.index('SGL_UNIT="/etc/systemd/system/qwen38-sglang.service"')
    for t in SGLANG:
        out[t] = TEXT[start:]
    return out


class EveryBranchStopsAtItsBoot(unittest.TestCase):
    def test_every_target_has_a_branch_read_here(self):
        self.assertEqual(sorted(branches()), sorted(TARGETS))
        self.assertEqual(len(SGLANG), 9, SGLANG)

    def test_the_option_is_every_targets(self):
        parse = TEXT[TEXT.index('case "${2:-}" in'):TEXT.index("\nesac\n", TEXT.index('case "${2:-}" in'))]
        opt = parse[parse.index("  --boot-only)"):]
        opt = opt[:opt.index(";;")]
        self.assertNotIn("$CHOICE\" =", opt.replace('[ "$CHOICE" != mistral-5-nano ]', ""), "no target is left out of it")
        self.assertIn('[ "$#" -eq 2 ]', opt, "it takes no other argument")
        # Nano's is the one it had, which also leaves its clients until its next start (oc-on-start.py)
        self.assertIn("NANO_BOOT_ONLY=1", opt)
        self.assertIn("--boot-only", TEXT[TEXT.index("printf 'usage:"):TEXT.index("\n", TEXT.index("printf 'usage:"))])

    def test_each_branch_ends_its_boot_before_any_client_or_restart(self):
        for target, text in sorted(branches().items()):
            if target == "mistral-5-nano":
                continue
            with self.subTest(target=target):
                # the --clients mode of a lane, which goes to its clients alone, never with --boot-only (one option)
                text = re.sub(r'\n  if \[ "\$CLIENTS_ONLY" -eq 1 \]; then\n.*?\n    exit 0\n  fi\n', "\n", text, flags=re.S)
                ends = list(re.finditer(r'^ {0,2}boot_only_end "', text, re.M))
                self.assertEqual(len(ends), 1, "one end of the boot, at the branch's own level")
                cut = ends[0].start()
                before, after = text[:cut], text[cut:]
                for op in BOOT_OPS:
                    self.assertFalse(op in after, f"{op.strip()} after the end of the boot: --boot-only would skip it")
                self.assertTrue("sudo systemctl enable " in before, "the boot moves before its end")
                for op in CLIENT_OPS:
                    self.assertFalse(op in before, f"{op} before the end of the boot: --boot-only would run it")
                runs = [ln.strip() for ln in before.splitlines()
                        if re.search(r"sudo systemctl (?:restart|start|stop) ", ln) and "echo" not in ln]
                for ln in runs:
                    self.assertIn("BOOT_ONLY", ln, "a service restarted on the way to the boot, unless --boot-only")

    def test_nano_stops_before_its_clients(self):
        text = branches()["mistral-5-nano"]
        stop = text.index('if [ "$NANO_BOOT_ONLY" -eq 1 ]; then exit 0; fi')
        self.assertLess(text.rindex('sudo systemctl enable "$MISTRAL_5_NANO_UNIT_NAME"', 0, stop), stop)
        self.assertNotIn("opencode-web", text[:stop])


FAKE_DOCKER = r'''echo "docker $*" >> "$LOG"
if [ "$1 $2 $3" = "inspect --type container" ]; then
  [ -e "$ST/active/${!#}.service" ] || exit 1
  printf "%064d true host\n" 1
fi
exit 0'''
# systemd as files: a unit is enabled while $ST/enabled/<unit> is there, active while $ST/active/<unit> is
FAKE_SYSTEMCTL = r'''echo "systemctl $*" >> "$LOG"
[ "$1" = -q ] && shift
case "$1" in
  is-enabled)
    u="${!#}"
    if [ "$LOSS" = unreadable ] && [ -f "$ST/changed" ] && [ "$u" = "$DEST_UNIT" ]; then exit 6; fi
    if [ "$UNKNOWN" = "$u" ] && [ "$2" != --quiet ] && [ ! -e "$ST/missed" ]; then
      touch "$ST/missed"
      exit 1
    fi
    if [ -e "$ST/enabled/$u" ]; then
      [ "$2" = --quiet ] || echo enabled
      exit 0
    fi
    [ "$2" = --quiet ] || echo disabled
    exit 1 ;;
  is-active) u="$2"; [ "$u" = --quiet ] && u="$3"; [ -e "$ST/active/$u" ] ;;
  is-failed) exit 1 ;;
  list-unit-files) exit 0 ;;
  show)
    unit="${!#}"
    file="$LANES_UNIT_DIR/$unit"
    state=inactive
    [ ! -e "$ST/active/$unit" ] || state=active
    case "$3" in
      LoadState,ActiveState)
        if [ -f "$file" ]; then echo LoadState=loaded; else echo LoadState=not-found; fi
        echo "ActiveState=$state" ;;
      ActiveState,SubState,InvocationID)
        echo "ActiveState=$state"; echo SubState=running; echo "InvocationID=fixture-$unit" ;;
      ExecStartPre)
        pre="/bin/bash $HOME/.config/qwen38/engine-preflight.sh $unit"
        grep -Fqx "ExecStartPre=$pre" "$file" &&
          echo "{ path=/bin/bash ; argv[]=$pre ; ignore_errors=no ; }" ;;
      ExecStart) grep -A8 '^ExecStart=' "$file" ;;
    esac ;;
  *) exit 0 ;;
esac'''
FAKE_SUDO = r'''echo "sudo $*" >> "$LOG"
if [ "$1:$2:$3" = "systemctl:disable:$DEST_UNIT" ] && [ "$LOSS" = stuck ]; then exit 86; fi
if [ "$1:$2:$3" = "systemctl:enable:$RESTORE" ]; then
  case "$LOSS" in
    before) exit 85 ;;
    silent) exit 0 ;;
    after) touch "$ST/enabled/$3"; exit 85 ;;
    once) if [ ! -e "$ST/tried" ]; then touch "$ST/tried"; exit 85; fi ;;
  esac
fi
# Inject once after the target rewrite. A failed enable can be retried.
if [ -n "$FAULT" ]; then
  action=""
  case "$1:$2" in
    install:-m) [[ "${!#}" == */ceiling.conf ]] && action=drop ;;
    systemctl:enable) [ "$3" = "$DEST_UNIT" ] && action=enable ;;
    systemctl:daemon-reload)
      if [ -e "$ST/enabled/$DEST_UNIT" ]; then action=final-reload; else action=reload; fi ;;
  esac
  if [[ -n "$action" && "$action" == "${FAULT#silent-}" && ( $action == enable || ! -e "$ST/changed" ) ]]; then
    cp "$INVOCATION_PATH" "$ST/changed" || exit 81
    case "$FAULT" in
      drop) "$@" || exit 82 ;;
      enable) touch "$ST/enabled/$3" || exit 82 ;;
    esac
    echo "injected $FAULT" >> "$LOG"
    [[ $FAULT == silent-* ]] && exit 0
    exit 83
  fi
fi
case "$1" in
  systemctl)
    case "$2" in
      enable) touch "$ST/enabled/$3" ;;
      disable) rm -f "$ST/enabled/$3" ;;
    esac ;;
  install) exec "$@" ;;
esac
exit 0'''


class SwitchBox(unittest.TestCase):
    """./switch-model.sh stock with the flash lane serving and at boot, opencode pointed at it and its web server up."""

    def new_box(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="switch-boot-only-"))
        self.addCleanup(shutil.rmtree, self.t, True)
        self.home = self.t / "home"
        self.cfg = self.home / ".config/qwen38"
        self.cfg.mkdir(parents=True)
        (self.cfg / "api-key").write_text("test-key\n")
        (self.cfg / "pi").mkdir()
        self.units = self.t / "units"
        self.units.mkdir()
        self.st = self.t / "systemd"
        for d in ("enabled", "active"):
            (self.st / d).mkdir(parents=True)
        repo = self.t / "repo"
        repo.mkdir()
        (repo / "switch-model.sh").write_text(TEXT.replace("/etc/systemd/system", str(self.units)))
        (repo / "switch-model.sh").chmod(0o755)
        for f in ("install.sh", "lanes.sh", "boxmem.py", "ckpt-fetch.py", "conformity.py", "oc-limits.sh", "oc-merge-limits.py",
                  "oc-permissions.py", "oc-point-default.py", "pi-gen.py"):
            shutil.copy(REPO / where(f), mkfile(repo / where(f)))
        for hook in ("lane-head.sh", "engine-preflight.sh"):
            shutil.copy(REPO / "lanes" / hook, repo / "lanes" / hook)
            shutil.copy(REPO / "lanes" / hook, self.cfg / hook)
        # the checkpoint's own files are patched by tools tested on their own (test_patch_template.py, patch-yarn's)
        mkfile(repo / where("patch-yarn.py")).write_text("import sys\nsys.exit(0)\n")
        mkfile(repo / where("patch-template.py")).write_text(
            "import pathlib, sys\n"
            "pathlib.Path(sys.argv[2]).write_text('template for ' + sys.argv[3])\n")
        pins = dict(re.findall(r'^(STOCK_REPO|STOCK_REV)="([^"]+)"$', (REPO / "install.sh").read_text(), re.M))
        self.hf = self.t / "hf"
        self.sgl = self.units / "qwen38-sglang.service"
        self.sgl.write_text(
            f"[Service]\nExecStartPre=/bin/bash {self.cfg}/engine-preflight.sh qwen38-sglang.service\n"
            "ExecStart=/bin/bash -c 'exec docker run --rm --name qwen38-sglang \\\n"
            f"  -v {self.hf}:/root/.cache/huggingface \\\n"
            "  lmsysorg/sglang@sha256:" + "a" * 64 + " \\\n"
            f"  python3 -m sglang.launch_server --model-path {pins['STOCK_REPO']} --revision {pins['STOCK_REV']} \\\n"
            "  --mem-fraction-static 0.76 \\\n"
            "  --host 127.0.0.1 --port 30000'\n")
        self.flash_service = (f"[Service]\nExecStartPre=/bin/bash {self.cfg}/engine-preflight.sh qwen38-flash.service\n"
                              f"ExecStart=/bin/bash {self.cfg}/launch-flash.sh\n")
        (self.units / "qwen38-flash.service").write_text(self.flash_service)
        for d in ("enabled", "active"):
            (self.st / d / "qwen38-flash.service").touch()
        (self.st / "active" / "opencode-web.service").touch()
        self.ka = self.units / "qwen38-keepalive.service"
        self.ka.write_text("[Service]\nEnvironment=PROMPT_CEILING_TOKENS=0\nEnvironment=FLASH_PROMPT_CEILING_TOKENS=250000\n")
        doc = {"model": "flashnext/qwen3.8-flash-next", "provider": {
            "qwen38": {"options": {"baseURL": "http://127.0.0.1:30001/v1"},
                       "models": {"qwen3.8-27b": {"limit": {"context": 700000, "output": 200000}}}},
            "flashnext": {"options": {"baseURL": "http://127.0.0.1:30001/v1"},
                          "models": {"qwen3.8-flash-next": {"limit": {"context": 205000, "output": 32000}}}}},
            "compaction": {"preserve_recent_tokens": 40000}}
        self.ocs = [self.cfg / "opencode.json", mkfile(self.home / ".config/opencode/opencode.json")]
        for p in self.ocs:
            p.write_text(json.dumps(doc, indent=2) + "\n")
        self.bin = self.t / "bin"
        self.bin.mkdir()
        self.log = self.t / "calls.log"
        for name, body in {"docker": FAKE_DOCKER, "systemctl": FAKE_SYSTEMCTL, "sudo": FAKE_SUDO,
                           "ss": 'if [ "$*" = "-H -O -ltne sport = :30000" ]; then '
                                 'printf "LISTEN 0 128 127.0.0.1:30000 *:* cgroup:/docker/%064d\\n" 1; fi',
                           "curl": 'case "$*" in "-q --noproxy * -fsS -m 2 -o /dev/null -w %{http_code} '
                                   'http://127.0.0.1:30000/health") echo 200 ;; *) exit 97 ;; esac',
                           "df": "echo Avail; echo 500G"}.items():
            (self.bin / name).write_text("#!/bin/bash\n" + body + "\n")
            (self.bin / name).chmod(0o755)
        self.script = repo / "switch-model.sh"

    def switch(self, *args, **env):
        self.log.write_text("")
        e = {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.home), "QWEN38_MEMORY_CLASS": "128",
             "LANES_UNIT_DIR": str(self.units), "LOG": str(self.log), "ST": str(self.st), **env}
        r = subprocess.run([str(self.script), *args], capture_output=True, text=True, env=e, timeout=120)
        self.assertNotIn("test-key", r.stdout + r.stderr)
        return r.returncode, r.stdout + r.stderr, self.log.read_text()

    def clients(self):
        """What the clients read, whole: opencode's two files and pi's folder."""
        files = self.ocs + sorted(p for p in (self.cfg / "pi").rglob("*") if p.is_file())
        return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}


class LateSwitchFailures(SwitchBox):
    def old_flash_launcher(self):
        launcher = self.cfg / "launch-flash.sh"
        launcher.write_text(
            "#!/bin/bash\nexec docker run \\\n"
            f"  -v {self.hf}:/root/.cache/huggingface \\\n"
            "  lmsysorg/sglang@sha256:" + "a" * 64 + " \\\n"
            "  python3 -m sglang.launch_server --model-path old --revision b \\\n"
            "  --quantization old --fp4-gemm-backend flashinfer_cutlass \\\n"
            "  --port 30000\n")
        launcher.chmod(0o755)
        (self.units / "qwen38-flash.service").write_text(self.flash_service)
        return launcher

    def test_interrupted_wait_survives_fetch_and_blocks_an_explicit_rewrite(self):
        for choice in ("stock", "flash"):
            with self.subTest(choice=choice):
                self.new_box()
                pending = self.cfg / "pending"
                pending.mkdir()
                if choice == "stock":
                    dest = self.sgl
                    invocation = dest
                    dest.write_text(re.sub(r"--revision \w+", "--revision b", dest.read_text()))
                else:
                    dest = self.units / "qwen38-flash.service"
                    invocation = self.old_flash_launcher()
                    (pending / invocation.name).write_bytes(invocation.read_bytes() + b"# waiting\n")
                (pending / (dest.name + ".needs")).write_text("checkpoint\n")
                # The writer died without publishing the unit or proof.
                def snapshot():
                    return invocation.read_bytes(), {p.name: p.read_bytes() for p in pending.iterdir()}

                before = snapshot()
                rc, out, _ = self.switch(choice, "--fetch")
                self.assertEqual(rc, 0, out)
                self.assertEqual(before, snapshot())
                rc, out, calls = self.switch(choice, "--boot-only")
                self.assertNotEqual(rc, 0, out)
                self.assertIn("incomplete update", out)
                self.assertNotIn("systemctl enable ", calls)
                self.assertEqual(before, snapshot())

    def test_slow_flash_download_cannot_undo_a_later_stock_selection(self):
        self.new_box()
        launcher = self.old_flash_launcher()
        old = launcher.read_bytes()
        # A second, real switch finishes inside the outer download. The
        # invocation and all pending files for Flash remain unchanged.
        (self.bin / "docker").write_text(
            '#!/bin/bash\nif [ "$1" = run ] && [ -n "$RIVAL" ]; then\n'
            '  rival=$RIVAL; unset RIVAL; "$rival" stock --boot-only || exit 1\n'
            '  echo selected-stock >> "$LOG"\nfi\n' + FAKE_DOCKER + '\n')
        rc, out, calls = self.switch("flash", "--boot-only", RIVAL=str(self.script))
        self.assertIn("selected-stock", calls, out)
        self.assertNotEqual(rc, 0, out)
        self.assertIn("switch-generation", out)
        self.assertNotIn("systemctl enable qwen38-flash.service", calls)
        self.assertEqual(launcher.read_bytes(), old)
        self.assertEqual([p.name for p in (self.st / "enabled").iterdir()], [self.sgl.name])

    def test_discovery_errors_never_change_boot_links(self):
        self.new_box()
        old = "qwen38-flash.service"
        rc, output, calls = self.switch("stock", "--boot-only", UNKNOWN=old)
        self.assertNotEqual(rc, 0, output)
        self.assertIn("cannot confirm the boot state", output)
        self.assertNotRegex(calls, r"sudo systemctl (?:enable|disable) ")
        self.assertEqual([p.name for p in (self.st / "enabled").iterdir()], [old])

    def test_restore_when_nothing_or_more_than_one_engine_had_the_boot(self):
        for choices in ((), ("flash", "image")):
            with self.subTest(choices=choices):
                self.new_box()
                old = "qwen38-flash.service"
                (self.st / "enabled" / old).unlink()
                for lane in choices:
                    name = f"qwen38-{lane}.service"
                    (self.units / name).touch()
                    (self.st / "enabled" / name).touch()
                rc, out, calls = self.switch("stock", "--boot-only", FAULT="final-reload", DEST_UNIT=self.sgl.name,
                                              RESTORE=old, LOSS="before", INVOCATION_PATH=str(self.sgl))
                self.assertNotEqual(rc, 0, out)
                self.assertIn("injected final-reload", calls)
                self.assertNotIn("remains enabled", out)
                self.assertEqual(sorted(p.name for p in (self.st / "enabled").iterdir()),
                                 ["qwen38-image.service"] if choices else [])

    def test_a_transient_read_failure_during_recovery_restores_the_original(self):
        self.new_box()
        old = "qwen38-flash.service"
        ctl = self.bin / "systemctl"
        ctl.write_text(ctl.read_text().replace('u="${!#}"', '''u="${!#}"
    if [ "$u" = "$RESTORE" ] && [ -f "$ST/changed" ] && [ ! -e "$ST/transient" ]; then
      touch "$ST/transient"
      exit 1
    fi'''))
        rc, out, calls = self.switch("stock", "--boot-only", FAULT="final-reload", DEST_UNIT=self.sgl.name,
                                      INVOCATION_PATH=str(self.sgl), RESTORE=old)
        self.assertNotEqual(rc, 0, out)
        self.assertTrue((self.st / "transient").exists())
        self.assertIn("cannot confirm the boot state", out)
        self.assertEqual([p.name for p in (self.st / "enabled").iterdir()], [old])

    def test_an_ambiguous_boot_probe_never_disables_the_current_target(self):
        self.new_box()
        (self.st / "enabled/qwen38-flash.service").rename(self.st / "enabled" / self.sgl.name)
        rc, output, calls = self.switch("stock", "--boot-only", UNKNOWN=self.sgl.name,
                                        FAULT="final-reload", DEST_UNIT=self.sgl.name,
                                        INVOCATION_PATH=str(self.sgl))
        self.assertNotEqual(rc, 0, output)
        self.assertTrue((self.st / "missed").is_file())
        self.assertEqual(list((self.st / "enabled").iterdir()), [self.st / "enabled" / self.sgl.name])
        self.assertNotRegex(calls, r"sudo systemctl (?:enable|disable) ")

    def test_late_failures_restore_the_previous_selection(self):
        for target in ("stock", "flash"):
            for fault in ("drop", "silent-drop", "reload", "enable", "silent-enable", "final-reload"):
                with self.subTest(target=target, fault=fault):
                    self.new_box()
                    self.check_failure(target, fault)

    def test_second_signal_during_rollback_cannot_split_settings_and_templates(self):
        for signal in ("TERM", "PIPE"):
            with self.subTest(signal=signal):
                self.new_box()
                script = self.script.read_text()
                hook = '    unit_boot_undo "$TARGET_UNIT_NAME"'
                self.assertEqual(script.count(hook), 1)
                self.script.write_text(script.replace(hook, f'    kill -{signal} "$BASHPID"\n' + hook))
                self.check_failure("stock", "final-reload")

    def test_a_failed_reload_and_a_second_failure_on_undo_leave_a_boot_lane(self):
        for target in ("stock", "flash"):
            for loss in ("before", "after", "once", "silent", "stuck", "unreadable"):
                with self.subTest(target=target, loss=loss):
                    self.new_box()
                    self.check_failure(target, "final-reload", loss)

    def check_failure(self, target, fault, loss=""):
        flash = self.units / "qwen38-flash.service"
        dest, old = (self.sgl, flash) if target == "stock" else (flash, self.sgl)
        self.sgl.chmod(0o644)
        flash.write_text(self.flash_service)
        invocation = dest
        if target == "flash":
            for folder in ("active", "enabled"):
                (self.st / folder / flash.name).rename(self.st / folder / old.name)
            invocation = self.old_flash_launcher()
            # A local executable can be less widely readable than a fresh install.
            invocation.chmod(0o750 if fault == "final-reload" else 0o755)
        else:
            self.sgl.write_text(re.sub(r"--revision \w+", "--revision b", self.sgl.read_text()))
        pending = self.cfg / "pending"
        pending.mkdir()
        (pending / dest.name).write_bytes(dest.read_bytes())
        (pending / invocation.name).write_bytes(invocation.read_bytes() + b"# waiting\n")
        if target == "flash":
            (pending / invocation.name).chmod(0o755)
        (pending / (dest.name + ".base")).write_text(hashlib.sha256(invocation.read_bytes()).hexdigest() + "\n")
        (pending / (dest.name + ".needs")).write_text("checkpoint\n")
        self.ka.write_text(f"[Service]\nEnvironment=PROMPT_CEILING_TOKENS={250000 if target == 'stock' else 0}\n")
        drop = self.units / (self.ka.name + ".d") / "ceiling.conf"
        original = b"[Service]\nEnvironment=PROMPT_CEILING_TOKENS=123456\n# prior\n"
        existing = fault in ("drop", "silent-enable", "final-reload")
        if existing:
            drop.parent.mkdir()
            drop.write_bytes(original)

        (self.cfg / "text-lane").write_text(old.name + "\n")

        template = self.cfg / ("chat-template-sglang.jinja" if target == "stock" else "chat-template-flashnext.jinja")
        template.write_text("original template")
        template.chmod(0o640)
        stamp = template.stat().st_mtime_ns

        def snapshot():
            files = [self.sgl, flash, self.ka, invocation, *pending.iterdir(), *self.cfg.glob("text-lane*")]
            state = {p: (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mode) for p in files}
            return self.clients(), state, sorted((self.st / "enabled").iterdir()), sorted((self.st / "active").iterdir())

        before = snapshot()
        rc, out, calls = self.switch(target, "--boot-only", FAULT=fault, DEST_UNIT=dest.name, INVOCATION_PATH=str(invocation),
                                     RESTORE=old.name, LOSS=loss)
        self.assertIn("injected " + fault, calls, out)
        pin = "FLASH_REV" if target == "flash" else "STOCK_REV"
        revision = re.search(rf'^{pin}="([^"]+)"$', (REPO / "install.sh").read_text(), re.M)[1]
        backups = list(self.cfg.glob(".switch-template.*/previous"))
        if loss in ("before", "silent", "stuck", "unreadable"):
            self.assertEqual(template.read_text(), "template for " + revision)
            self.assertEqual([p.read_text() for p in backups], ["original template"])
            self.assertIn(str(backups[0]), out)
        else:
            self.assertEqual(template.read_text(), "original template")
            self.assertEqual(template.stat().st_mtime_ns, stamp)
            self.assertFalse(list(self.cfg.glob(".switch-template.*")))
        self.assertEqual(template.stat().st_mode & 0o777, 0o640)
        self.assertIn("--revision " + revision, (self.st / "changed").read_text())
        if fault in ("enable", "silent-enable"):
            self.assertNotIn("sudo systemctl disable " + old.name, calls)
        if fault == "final-reload":
            self.assertLess(calls.index("sudo systemctl enable " + dest.name), calls.index("sudo systemctl disable " + old.name))
            self.assertLess(calls.index("sudo systemctl disable " + old.name), calls.index("injected " + fault))
        self.assertNotEqual(rc, 0, out)
        self.assertNotRegex(calls, r"sudo systemctl (?:restart|start|stop) ")
        if loss in ("before", "silent", "stuck", "unreadable"):
            self.assertNotEqual(drop.read_bytes(), original)
            self.assertEqual([p.read_bytes() for p in self.cfg.glob(".proxy-ceiling.*")], [original])
            self.assertEqual([hashlib.sha256(p.read_bytes()).hexdigest() for p in self.cfg.glob(".switch-backup.*")],
                             [before[1][invocation][0]])
        elif existing:
            self.assertEqual(drop.read_bytes(), original)
        elif drop.exists():
            self.assertIn(drop.read_bytes().strip(), (b"", b"[Service]"))
        if loss:
            self.assertEqual(calls.count("sudo systemctl enable " + old.name),
                             1 if loss in ("after", "stuck", "unreadable") else 2)
        if loss in ("before", "silent", "stuck", "unreadable"):
            if loss == "unreadable":
                self.assertIn("boot selection uncertain", out)
                self.assertNotIn("remains enabled", out)
            else:
                self.assertIn("remains enabled", out)
                self.assertIn(dest.name, out)
            self.assertEqual(calls.count("sudo systemctl disable " + dest.name), 2 if loss == "stuck" else 0)
            self.assertEqual(invocation.read_bytes(), (self.st / "changed").read_bytes())
            expected = before[1].copy()
            expected[invocation] = hashlib.sha256(invocation.read_bytes()).hexdigest(), before[1][invocation][1]
            links = [self.st / "enabled" / dest.name]
            if loss == "unreadable":
                links.append(self.st / "enabled" / old.name)
            before = (before[0], expected, sorted(links), before[3])
        self.assertEqual(snapshot(), before, out)


class The27bLane(SwitchBox):
    setUp = SwitchBox.new_box

    def test_partial_template_on_patch_failure_never_reaches_the_installed_file(self):
        template = self.cfg / "chat-template-sglang.jinja"
        template.write_text("previous")
        (self.script.parent / where("patch-template.py")).write_text(
            "from pathlib import Path\nimport sys\nPath(sys.argv[2]).write_text('torn')\nsys.exit(1)\n")
        rc, out, calls = self.switch("stock", "--boot-only")
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(template.read_text(), "previous")
        self.assertNotIn("systemctl enable ", calls)
        self.assertFalse(list(self.cfg.glob(".switch-template.*")))

    def test_a_failed_boot_restores_the_absence_of_a_template(self):
        rc, out, calls = self.switch("stock", "--boot-only", FAULT="final-reload", DEST_UNIT=self.sgl.name,
                                 INVOCATION_PATH=str(self.sgl), RESTORE="qwen38-flash.service")
        self.assertNotEqual(rc, 0, out)
        self.assertIn("injected final-reload", calls, out)
        self.assertFalse((self.cfg / "chat-template-sglang.jinja").exists())
        self.assertFalse(list(self.cfg.glob(".switch-template.*")))

    def test_a_template_link_cannot_overwrite_an_unrelated_file(self):
        template = self.cfg / "chat-template-sglang.jinja"
        other = self.cfg / "other"
        other.write_text("independent")
        template.symlink_to(other)
        rc, out, calls = self.switch("stock", "--boot-only")
        self.assertNotEqual(rc, 0, out)
        self.assertTrue(template.is_symlink())
        self.assertEqual(other.read_text(), "independent")
        self.assertNotIn("systemctl enable ", calls)

    def at_final_reload(self, action):
        sudo = self.bin / "sudo"
        hook = '    echo "injected $FAULT" >> "$LOG"'
        self.assertEqual(sudo.read_text().count(hook), 1)
        sudo.write_text(sudo.read_text().replace(hook, f'    {action}\n' + hook))

    def test_a_late_edit_of_an_unchanged_unit_cannot_commit_the_switch(self):
        self.at_final_reload('echo "# edited" >> "$INVOCATION_PATH"')
        rc, out, calls = self.switch("stock", "--boot-only", FAULT="silent-final-reload", DEST_UNIT=self.sgl.name,
                                     INVOCATION_PATH=str(self.sgl), RESTORE="qwen38-flash.service")
        self.assertIn("injected silent-final-reload", calls, out)
        self.assertIn("unit unchanged", out)
        self.assertNotEqual(rc, 0)
        self.assertTrue(self.sgl.read_text().endswith("# edited\n"))
        self.assertEqual([x.name for x in (self.st / "enabled").iterdir()], ["qwen38-flash.service"])
        self.assertFalse((self.cfg / "chat-template-sglang.jinja").exists())

    def test_concurrent_template_edit_is_kept_with_the_original_backup(self):
        template = self.cfg / "chat-template-sglang.jinja"
        template.write_text("previous")
        old = re.sub(r"--revision \w+", "--revision b", self.sgl.read_text())
        self.sgl.write_text(old)
        # Edit the published template between enabling the new lane and
        # the final verification. No rollback may erase this edit.
        self.at_final_reload(f'printf edited > "{template}"')
        rc, out, calls = self.switch("stock", "--boot-only", FAULT="final-reload", DEST_UNIT=self.sgl.name,
                                     INVOCATION_PATH=str(self.sgl), RESTORE="qwen38-flash.service")
        self.assertIn("injected final-reload", calls, out)
        self.assertNotEqual(rc, 0)
        self.assertEqual(template.read_text(), "edited")
        previous, = self.cfg.glob(".switch-template.*/previous")
        self.assertEqual(previous.read_text(), "previous")
        self.assertIn(str(previous.parent), out)
        original, = self.cfg.glob(".switch-backup.*")
        self.assertEqual(original.read_text(), old)
        self.assertIn(str(original), out)
        self.assertEqual(self.sgl.read_bytes(), (self.st / "changed").read_bytes())

    def test_concurrent_edit_of_a_rewritten_unit_is_not_erased_on_failure(self):
        old = re.sub(r"--revision \w+", "--revision b", self.sgl.read_text())
        self.sgl.write_text(old)
        self.at_final_reload('echo "# edited" >> "$INVOCATION_PATH"')
        rc, out, calls = self.switch("stock", "--boot-only", FAULT="final-reload", DEST_UNIT=self.sgl.name,
                                     INVOCATION_PATH=str(self.sgl), RESTORE="qwen38-flash.service")
        self.assertIn("injected final-reload", calls, out)
        self.assertNotEqual(rc, 0)
        self.assertTrue(self.sgl.read_text().endswith("# edited\n"))
        original, = self.cfg.glob(".switch-backup.*")
        self.assertEqual(original.read_text(), old)
        self.assertIn(str(original), out)
        self.assertTrue((self.cfg / "chat-template-sglang.jinja").exists())
        self.assertIn("absent", out)

    def test_existing_template_supplies_the_effort_to_the_renderer(self):
        template = self.cfg / "chat-template-sglang.jinja"
        template.write_text("lean")
        (self.script.parent / where("patch-template.py")).write_text(
            "from pathlib import Path\nimport sys\np = Path(sys.argv[2])\n"
            "p.write_text('new ' + p.read_text())\n")
        rc, out, _ = self.switch("stock", "--boot-only")
        self.assertEqual(rc, 0, out)
        self.assertEqual(template.read_text(), "new lean")

    def test_switch_publishes_the_template_once_and_keeps_its_mode(self):
        template = self.cfg / "chat-template-sglang.jinja"
        template.write_text("previous")
        template.chmod(0o640)
        rc, out, _ = self.switch("stock", "--boot-only")
        self.assertEqual(rc, 0, out)
        revision = re.search(r" --revision (\w+)", self.sgl.read_text())[1]
        self.assertEqual(template.read_text(), "template for " + revision)
        self.assertEqual(template.stat().st_mode & 0o777, 0o640)
        stamp = template.stat().st_mtime_ns
        rc, out, _ = self.switch("stock", "--boot-only")
        self.assertEqual(rc, 0, out)
        self.assertEqual(template.stat().st_mtime_ns, stamp)
        self.assertFalse(list(self.cfg.glob(".switch-template.*")))

    def test_selecting_text_after_video_only_replaces_the_boot_choice(self):
        video = "qwen38-video.service"
        (self.units / video).write_text("[Service]\n")
        for state in ("enabled", "active"):
            (self.st / state / "qwen38-flash.service").rename(self.st / state / video)
        rc, out, calls = self.switch("stock", "--boot-only")
        self.assertEqual(rc, 0, out)
        self.assertEqual(sorted(p.name for p in (self.st / "enabled").iterdir()), ["qwen38-sglang.service"])
        enable = "sudo systemctl enable qwen38-sglang.service"
        disable = "sudo systemctl disable " + video
        self.assertIn(enable, calls)
        self.assertIn(disable, calls)
        self.assertLess(calls.index(enable), calls.index(disable))
        self.assertTrue((self.st / "active" / video).exists())
        self.assertFalse(re.search(r"sudo systemctl (?:restart|start|stop) ", calls), calls)

    def test_the_plain_switch_points_opencode_at_the_boot_lane_and_restarts_its_web_server(self):
        # the control: what "Start at boot" ran until now, with another lane serving
        rc, out, calls = self.switch("stock")
        self.assertEqual(rc, 0, out)
        self.assertIn("sudo systemctl enable qwen38-sglang.service", calls)
        self.assertEqual(json.loads(self.ocs[1].read_text())["model"], "qwen38/qwen3.8-27b")
        self.assertIn("sudo systemctl restart opencode-web.service", calls)

    def test_boot_only_moves_the_boot_and_nothing_else(self):
        before = self.clients()
        unit = self.sgl.read_bytes()
        rc, out, calls = self.switch("stock", "--boot-only")
        self.assertEqual(rc, 0, out)
        self.assertIn("sudo systemctl disable qwen38-flash.service", calls)
        self.assertIn("sudo systemctl enable qwen38-sglang.service", calls)
        self.assertEqual(sorted(p.name for p in (self.st / "enabled").iterdir()), ["qwen38-sglang.service"])
        self.assertIn("docker run", calls, "the checkpoint is verified as a switch verifies it")
        self.assertEqual(self.sgl.read_bytes(), unit, "a unit that already names the target is left as it is")
        self.assertEqual(self.clients(), before, "no client file changed")
        self.assertFalse(re.search(r"sudo systemctl (?:restart|start|stop) ", calls), calls)
        self.assertEqual((self.cfg / "text-lane").read_text().strip(), "qwen38-sglang.service")
        self.assertIn("Effective after:  sudo systemctl stop qwen38-flash.service && sudo systemctl start qwen38-sglang.service", out)
        self.assertIn("--boot-only: qwen38-sglang.service starts at boot; the clients and every service were left as they are", out)
        self.assertNotIn("Then fit them", out, "there is nothing of the clients' to fit")

    def test_a_bad_legacy_ceiling_stage_cannot_disable_the_boot_lane(self):
        self.ka.write_text("[Service]\nEnvironment=PROMPT_CEILING_TOKENS=250000\n")
        # Force a real rewrite. An already-current unit won't exercise wait removal.
        self.sgl.write_text(re.sub(r"--revision [A-Za-z0-9]+", "--revision b", self.sgl.read_text()))
        pending = self.cfg / "pending"
        pending.mkdir(exist_ok=True)
        wait = pending / self.sgl.name
        wait.write_bytes(self.sgl.read_bytes() + b"# waiting\n")
        proof = pending / (self.sgl.name + ".base")
        proof.write_text(hashlib.sha256(self.sgl.read_bytes()).hexdigest() + "\n")
        saved = wait.read_bytes(), proof.read_bytes()
        stage = self.cfg / "keepalive-ceiling.conf.switch-stage"
        stage.symlink_to(self.ka)
        enabled = sorted(p.name for p in (self.st / "enabled").iterdir())
        before = self.clients(), self.ka.read_bytes(), self.sgl.read_bytes()
        rc, out, calls = self.switch("stock", "--boot-only")
        self.assertNotEqual(rc, 0)
        self.assertIn("unexpected staging path", out)
        self.assertTrue(stage.is_symlink())
        self.assertEqual((wait.read_bytes(), proof.read_bytes()), saved)
        self.assertEqual((self.clients(), self.ka.read_bytes(), self.sgl.read_bytes()), before)
        self.assertEqual(sorted(p.name for p in (self.st / "enabled").iterdir()), enabled)
        self.assertNotRegex(calls, r"sudo systemctl (?:enable|disable|restart|start|stop) ")

    def test_legacy_ceiling_copy_must_land_before_boot_changes(self):
        self.ka.write_text("[Service]\nEnvironment=PROMPT_CEILING_TOKENS=250000\n")
        # A wrapper returning success without installing the drop-in.
        sudo = self.bin / "sudo"
        sudo.write_text(sudo.read_text().replace('install) exec "$@"', 'install) exit 0'))
        enabled = sorted(p.name for p in (self.st / "enabled").iterdir())
        rc, out, calls = self.switch("stock", "--boot-only")
        self.assertNotEqual(rc, 0)
        self.assertIn("ceiling", out)
        self.assertIn("sudo install -m 644 -D", calls)
        self.assertEqual(sorted(p.name for p in (self.st / "enabled").iterdir()), enabled)
        self.assertNotRegex(calls, r"sudo systemctl (?:enable|disable|restart|start|stop) ")

    def test_an_older_proxy_takes_its_ceiling_at_its_next_start_and_is_not_restarted(self):
        # a proxy unit from before v1.18.7 knows one ceiling, moved by a drop-in and a restart: --boot-only puts the
        # drop-in, which the proxy reads at its next start, the next boot
        self.ka.write_text("[Service]\nEnvironment=PROMPT_CEILING_TOKENS=250000\n")
        rc, out, calls = self.switch("stock")
        self.assertEqual(rc, 0, out)
        self.assertIn("sudo systemctl restart qwen38-keepalive.service", calls, "the control")
        rc, out, calls = self.switch("stock", "--boot-only")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("systemctl restart", calls)
        self.assertIn("qwen38-keepalive.service.d/ceiling.conf", calls)
        self.assertEqual((self.units / "qwen38-keepalive.service.d/ceiling.conf").read_text(),
                         "[Service]\nEnvironment=PROMPT_CEILING_TOKENS=0\n")

    def test_it_takes_no_other_argument(self):
        rc, out, calls = self.switch("stock", "--boot-only", "extra")
        self.assertNotEqual(rc, 0, out)
        self.assertIn("--boot-only takes no other argument", out)
        self.assertNotIn("sudo", calls)
        self.assertNotIn("docker run", calls)


if __name__ == "__main__":
    unittest.main(verbosity=2)
