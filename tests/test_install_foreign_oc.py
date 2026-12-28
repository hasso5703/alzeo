#!/usr/bin/env python3
"""install.sh leaves an oc it did not write where it is.

The launcher goes to ~/.local/bin/oc, and install.sh meant to leave any unrelated `oc`
alone (OpenShift's CLI is called oc too). It only looked at the first oc on the PATH, and
only when that one was elsewhere: an oc at ~/.local/bin/oc itself was overwritten, and so
was one in a ~/.local/bin the running shell's PATH lacked (found in review, 2026-09-24).
The installer's own lines run here with HOME in a temporary directory.
"""
import pathlib
import subprocess
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]
TEXT = (REPO / "install.sh").read_text()
START = TEXT.index('OC_BIN="$HOME/.local/bin/oc"')
A = TEXT.index('echo "installed the oc launcher at', START)
END = TEXT.index("\nfi\n", A) + len("\nfi\n")
BLOCK = f'. "{REPO}/lanes/lanes.sh"\n' + TEXT[START:END]
FOREIGN = b"\x7fELF\x02\x01 openshift client, not ours\n"
OLD = b'#!/bin/bash\n# oc launcher installed by dgx-spark-qwen38: old\nexec "$OPENCODE_BIN" "$@" --yolo\n'


def run(existing=None, on_path=True):
    home = pathlib.Path(tempfile.mkdtemp(prefix="foreign-oc-"))
    bindir = home / ".local/bin"
    bindir.mkdir(parents=True)
    if existing is not None:
        (bindir / "oc").write_bytes(existing)
        (bindir / "oc").chmod(0o755)
    path = (f"{bindir}:" if on_path else "") + "/usr/bin:/bin"
    script = ("set -euo pipefail\n"
              f'HOME="{home}"; CONFIG_DIR="{home}/.config/qwen38"; REPO_DIR=/repo; OC_OUT_CAP=200000; OC_OUT=200000\n'
              "OPENCODE_VERSION=1.18.32\n" + BLOCK)
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30,
                       env={"PATH": path, "HOME": str(home)})
    return r.returncode, r.stdout + r.stderr, (bindir / "oc").read_bytes() if (bindir / "oc").exists() else None


class AForeignOcIsLeftAlone(unittest.TestCase):
    def test_only_interactive_use_and_run_get_automatic_approval(self):
        for major, flag in (("1", "--yolo"), ("2", "--auto")):
            with self.subTest(major=major), tempfile.TemporaryDirectory(prefix="my home ") as d:
                root = pathlib.Path(d)
                oc = root / ".local/bin/oc"
                binary = root / ".opencode/bin/opencode"
                binary.parent.mkdir(parents=True)
                # The launcher's version probe runs first. Record the final argv even when
                # that invocation also asks for --version and prints no arguments.
                forwarded = root / "forwarded"
                binary.write_text('#!/bin/sh\n'
                                  'printf "%s\\0" "$OPENCODE_CONFIG" "$@" > "$HOME/forwarded"\n'
                                  'if [ "$1" = --version ]; then echo "$OC_SERVE_MAJOR.0.0"; fi\n')
                binary.chmod(0o700)
                config = root / ".config/qwen38/opencode.json"
                config.parent.mkdir(parents=True)
                config.write_text("{}")
                env = {"HOME": d, "PATH": "/usr/bin:/bin", "CONFIG_DIR": str(config.parent), "REPO_DIR": "/repo",
                       "OC_OUT_CAP": "200000", "OC_OUT": "200000", "OC_SERVE_MAJOR": major,
                       "OPENCODE_VERSION": "1.19.6", "OPENCODE2_VERSION": "2.5.1"}
                subprocess.run(["bash", "-c", "set -euo pipefail\n" + BLOCK], check=True, timeout=10,
                               capture_output=True, env=env)
                utilities = (["--help"], ["--version", "--help"], ["run", "--auto=false", "ask each time"],
                             ["run", "--", "a message"], ["run", "text", flag], ["--", "models"],
                             ["run", "--no-auto", "query"], ["run", "--no-yolo", "query"])
                specific = ([["agent", "list"], ["--pure", "models"], ["providers", "list"],
                             ["--logLevel=INFO", "stats"], ["--logLevel", "INFO", "models"],
                             ["--no-pure", "models"], ["--pure", "true", "models"], ["--pure=false", "stats"],
                             ["--no-printLogs", "models"], ["--printLogs=false", "models"],
                             ["--printLogs", "models"], ["--help=false", "models"], ["--no-version", "models"]]
                            if major == "1"
                            else [["--standalone", "models"], ["--server", "http://local", "stats"],
                                  ["--standalone", "true", "models"], ["--standalone=true", "stats"],
                                  ["--standalone", "on", "models"], ["--standalone", "1", "models"],
                                  ["--standalone=1", "--print-logs=false", "models"],
                                  ["models", "--standalone"], ["service", "status"]])
                interactive = ([], ["."], ["./models"], ["--prompt", "models"], ["run", "session"],
                               ["--print-logs", "false", "run", "stats"], ["--print-logs=true", "./stats"],
                               ["--print-logs=false", "run", "models"], ["--print-logs", "./false"],
                               ["run", "two words", ""], ["--log-level", "INFO", "run", "models"])
                reads = (["models"], ["models", "my provider"], ["stats"], ["debug", "config"],
                         ["session", "list"], ["--print-logs", "models"], ["--log-level", "INFO", "stats"],
                         ["--log-level=DEBUG", "session", "list"], ["--print-logs=false", "models"],
                         ["--no-print-logs", "stats"], ["--print-logs", "false", "models"],
                         ["--print-logs", "true", "--log-level", "INFO", "session", "list"])
                extra_reads = (["debug", "agents"], ["auth", "list"], ["mcp", "list"],
                               ["session", "--print-logs", "list"], ["stats", "--models"],
                               ["models", "--"], ["session", "list", "-n", "5"])
                explicit = (["--standalone=false", "models"], ["models", "--standalone", "false"],
                            ["models", "--auto=false"], ["--no-auto", "stats"],
                            ["session", "list", "--no-yolo"], ["auth", "list", "--yolo=false"],
                            ["--server", "http://local", "session", "list"], ["stats", "--server=http://local"],
                            ["mcp", "list", "--standalone"], ["auth", "list", "--server", "http://local"],
                            ["debug", "config", "--server", "http://local"], ["--server=local", "models"],
                            ["session", "delete", "list"], ["auth", "login"], ["debug", "paths"])
                reads += extra_reads
                if major == "2":
                    reads += (["--print-logs", "off", "stats"], ["--print-logs", "no", "stats"])
                for args in (*utilities, *specific, *interactive, *reads, *explicit):
                    with self.subTest(argv=args):
                        forwarded.unlink(missing_ok=True)
                        out = subprocess.check_output([str(oc), *args], env=env, timeout=5).decode()
                        self.assertEqual(out, major + ".0.0\n" if args[:1] == ["--version"] else "")
                        private = major == "2" and args in reads
                        prefix = ["--standalone"] if private else []
                        expected = [str(config), *prefix, *args] + ([flag] if args in interactive else [])
                        self.assertEqual(forwarded.read_bytes().decode().split("\0"), [*expected, ""])

    def test_a_managed_launcher_follows_the_major_even_when_another_oc_comes_first(self):
        start = TEXT.index('      OC_START="oc"')
        summary = TEXT[start:TEXT.index('      OC_READS=', start)]
        script = 'set -euo pipefail\n' + BLOCK + summary + 'printf "START=%s\\n" "$OC_START"\n'
        for kind in ("foreign", "link"):
            for major in (1, 2):
                with self.subTest(kind=kind, major=major), tempfile.TemporaryDirectory() as d:
                    home = pathlib.Path(d)
                    local = home / ".local/bin/oc"
                    first = home / "other/oc"
                    first.parent.mkdir()
                    env = {"HOME": d, "PATH": f"{first.parent}:{local.parent}:/usr/bin:/bin",
                           "CONFIG_DIR": d + "/.config/qwen38", "REPO_DIR": "/repo", "OC_OUT_CAP": "200000",
                           "OC_OUT": "200000", "OPENCODE_VERSION": "1.19.6", "OPENCODE2_VERSION": "2.5.1"}

                    def install(version):
                        return subprocess.run(["bash", "-c", script], text=True, capture_output=True, timeout=30,
                                              env=dict(env, OC_SERVE_MAJOR=str(version)), check=True).stdout

                    if kind == "foreign":
                        first.write_bytes(FOREIGN)
                        first.chmod(0o755)
                        self.assertIn("an unrelated 'oc' command exists", install(major))
                        self.assertFalse(local.exists())
                        first.unlink()
                    self.assertIn("START=oc\n", install(major))
                    if kind == "link":
                        first.symlink_to(local)
                    else:
                        first.write_bytes(FOREIGN)
                        first.chmod(0o755)
                    out = install(3 - major)
                    self.assertIn(f"START={local}\n", out)
                    self.assertNotIn("Launch opencode with", out)
                    self.assertTrue(local.read_text().endswith(" --auto\n" if major == 1 else " --yolo\n"))
                    if kind == "link":
                        self.assertEqual(first.readlink(), local)
                    else:
                        self.assertEqual(first.read_bytes(), FOREIGN)

    def test_failed_write_preserves_the_installed_command(self):
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "oc"
            original = OLD
            path.write_bytes(original)
            path.chmod(0o751)
            script = (f'. "{REPO}/lanes/lanes.sh"\n' + 'cat(){ printf partial; return 1; }\n'
                      + 'write_launcher "$HOME/oc" <<< new')
            p = subprocess.run(["bash", "-c", script], capture_output=True, timeout=30,
                               env={"PATH": "/usr/bin:/bin", "HOME": d})
            self.assertEqual(p.returncode, 1, p.stderr)
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(path.stat().st_mode & 0o777, 0o751)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_no_opencode_keeps_an_unrelated_command(self):
        start = TEXT.index('  if our_launcher "$HOME/.local/bin/oc"; then')
        block = TEXT[start:TEXT.index("\n  fi\n", start) + len("\n  fi\n")]
        for kind in ("ours", "foreign", "link", "edited"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as d:
                oc = pathlib.Path(d) / ".local/bin/oc"
                oc.parent.mkdir(parents=True)
                if kind == "link":
                    oc.symlink_to(oc.parent / "personal")
                data = OLD.decode() if kind != "foreign" else '#!/bin/sh\ncd "$HOME/dgx-spark-qwen38"\n'
                if kind == "edited":
                    data = data.replace(" --yolo", "")
                oc.write_text(data)
                script = f'set -euo pipefail\n. "{REPO}/lanes/lanes.sh"\n' + block
                p = subprocess.run(["bash", "-c", script], capture_output=True, timeout=30,
                                   env={"PATH": "/usr/bin:/bin", "HOME": d})
                self.assertEqual(p.returncode, 0, p.stderr)
                if kind == "ours":
                    self.assertFalse(oc.exists())
                else:
                    self.assertEqual(oc.is_symlink(), kind == "link")
                    self.assertEqual(oc.read_text(), data)

    def test_the_clone_name_in_a_personal_launcher_does_not_make_it_ours(self):
        personal = b'#!/bin/bash\ncd "$HOME/dgx-spark-qwen38"\nexec opencode "$@"\n'
        rc, out, after = run(existing=personal)
        self.assertEqual(rc, 0, out)
        self.assertIn("an unrelated 'oc' command exists", out)
        self.assertEqual(after, personal)

    def test_install_does_not_write_through_a_user_link(self):
        marked = OLD
        for major in ("1", "2"):
            for existing in (marked, None):
                with self.subTest(major=major, existing=existing), tempfile.TemporaryDirectory() as d:
                    home = pathlib.Path(d)
                    oc = home / ".local/bin/oc"
                    oc.parent.mkdir(parents=True)
                    target = home / "my-script"
                    if existing:
                        target.write_bytes(existing)
                    oc.symlink_to(target)
                    env = {"HOME": d, "PATH": "/usr/bin:/bin", "CONFIG_DIR": d + "/.config/qwen38",
                           "REPO_DIR": "/repo", "OC_OUT_CAP": "200000", "OC_OUT": "200000",
                           "OPENCODE_VERSION": "1.18.32", "OC_SERVE_MAJOR": major}
                    p = subprocess.run(["bash", "-c", "set -euo pipefail\n" + BLOCK], env=env,
                                       capture_output=True, text=True, timeout=30)
                    self.assertEqual(p.returncode, 0, p.stderr)
                    self.assertIn("an unrelated 'oc' command exists", p.stdout)
                    self.assertTrue(oc.is_symlink())
                    self.assertEqual(target.read_bytes() if target.exists() else None, existing)

    def test_an_oc_at_the_launchers_own_path_is_kept(self):
        rc, out, after = run(existing=FOREIGN)
        self.assertEqual(after, FOREIGN, "the foreign oc was overwritten")
        self.assertIn("an unrelated 'oc' command exists", out)
        self.assertIn("OPENCODE_CONFIG=", out, "the command offered instead sends prompts to the cloud")

    def test_it_is_kept_when_this_shells_path_lacks_the_folder(self):
        rc, out, after = run(existing=FOREIGN, on_path=False)
        self.assertEqual(after, FOREIGN)

    def test_removing_auto_approval_survives_an_update(self):
        rc, out, generated = run()
        self.assertEqual(rc, 0, out)
        custom = generated.replace(b'"$@" --yolo', b'"$@"')
        self.assertNotEqual(custom, generated)
        rc, out, after = run(existing=custom)
        self.assertEqual(rc, 0, out)
        self.assertEqual(after, custom)
        self.assertIn("OPENCODE_CONFIG=", out)
        self.assertNotIn("opencode --yolo", out)

    def test_our_own_launcher_is_rewritten(self):
        rc, out, after = run(existing=OLD)
        self.assertEqual(rc, 0, out)
        self.assertIn(b"OPENCODE_EXPERIMENTAL_OUTPUT_TOKEN_MAX", after)

    def test_a_box_without_oc_gets_the_launcher(self):
        rc, out, after = run()
        self.assertEqual(rc, 0, out)
        self.assertIn(b"dgx-spark-qwen38", after)


if __name__ == "__main__":
    unittest.main(verbosity=2)
