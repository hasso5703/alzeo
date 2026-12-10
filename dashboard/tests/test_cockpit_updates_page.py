"""The Updates page (discussion #87): what /api/updates reads, and only that.

Each part of the box with the version it runs and the newest one known: DGX OS from /etc/dgx-release (the last OTA
version, never its serial number), the packages apt has waiting (apt-check's count, NVIDIA's packages from apt's list in
the C locale, held ones said), CUDA from nvidia-smi, the BIOS from DMI, each installed lane's engine images. Every reader
is read only, and a box without one of them says it did not read it instead of failing."""
import importlib.util
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve()
DASH = HERE.parents[1]

ENV_BEFORE = {}


def setUpModule():
    ENV_BEFORE.update(os.environ)


def tearDownModule():
    for name in set(os.environ) - set(ENV_BEFORE):
        del os.environ[name]
    os.environ.update(ENV_BEFORE)


# a DGX OS release file as the reference box's holds it (2026-12-10), two of its four OTA updates kept, the serial invented
DGX_RELEASE = '''DGX_NAME="DGX Spark"
DGX_PRETTY_NAME="NVIDIA DGX Spark"
DGX_SWBUILD_DATE="2025-09-10-13-50-03"
DGX_SWBUILD_VERSION="7.2.3"
DGX_COMMIT_ID="833b4a7"
DGX_PLATFORM="GX10"
DGX_SERIAL_NUMBER="SERIAL-NOT-REAL-0042"

DGX_OTA_VERSION="7.3.1"
DGX_OTA_DATE="Thu Jan 15 19:07:36 CET 2026"

DGX_OTA_VERSION="7.4.0"
'''

# `LC_ALL=C apt list --upgradable` as the reference box answered it (2026-12-10), trimmed
APT_LIST = '''Listing...
cloud-init/noble-security 26.2-0ubuntu1~24.04.3 all [upgradable from: 26.2-0ubuntu1~24.04.2]
cuda-toolkit-config-common/unknown 13.5.76-1 all [upgradable from: 13.5.37-1]
dgx-spark-ota-update-meta/noble-updates 26.09.3 all [upgradable from: 26.09.2]
linux-image-nvidia-hwe-24.04/noble-updates,noble-security 7.0.0-1027.28~24.04.1 arm64 [upgradable from: 7.0.0-1019.19~24.04.2]
nvidia-spark-mlnx-firmware-manager/noble-updates 6.0.1-1 arm64 [upgradable from: 5.0.8-1]
openssl/noble-updates 3.0.13-0ubuntu3.9 arm64 [upgradable from: 3.0.13-0ubuntu3.8]
'''


class Readers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="cockpit-updates-"))
        (cls.tmp / "api-key").write_text("k\n")
        cls.units = cls.tmp / "units"
        cls.units.mkdir()
        os.environ.update(COCKPIT_DRY_RUN="1", COCKPIT_CONFIG_DIR=str(cls.tmp), COCKPIT_REPO_DIR=str(DASH.parent),
                          COCKPIT_PORT="0", COCKPIT_AGENT_PORT="0", COCKPIT_AUTOHEAL="0",
                          COCKPIT_UPDATE_CHECK="0", COCKPIT_UNIT_DIR=str(cls.units))
        sys.path.insert(0, str(DASH))
        spec = importlib.util.spec_from_file_location("cockpit_updates_page", DASH / "cockpit.py")
        cls.cp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.cp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_dgx_os_is_the_last_ota_version_and_never_the_serial(self):
        got = self.cp.dgx_os(DGX_RELEASE)
        self.assertEqual(got, {"name": "NVIDIA DGX Spark", "version": "7.4.0"})
        self.assertNotIn("SERIAL-NOT-REAL-0042", repr(got))

    def test_dgx_os_without_an_ota_update_is_its_build(self):
        text = "\n".join(ln for ln in DGX_RELEASE.splitlines() if not ln.startswith("DGX_OTA_"))
        self.assertEqual(self.cp.dgx_os(text)["version"], "7.2.3")
        self.assertEqual(self.cp.dgx_os(""), {"name": None, "version": None})

    def test_the_system_name(self):
        self.assertEqual(self.cp.os_pretty('NAME="Ubuntu"\nPRETTY_NAME="Ubuntu 24.04.5 LTS"\nID=ubuntu\n'),
                         "Ubuntu 24.04.5 LTS")
        self.assertIsNone(self.cp.os_pretty("ID=ubuntu\n"))

    def test_apt_check_counts_in_every_language(self):
        self.assertEqual(self.cp.apt_waiting("97;75"), {"waiting": 97, "security": 75})
        self.assertEqual(self.cp.apt_waiting("0;0\n"), {"waiting": 0, "security": 0})
        for said in ("", "E: the lists are locked", "97 mises à jour peuvent être appliquées immédiatement."):
            self.assertIsNone(self.cp.apt_waiting(said), said)

    def test_nvidia_packages_waiting_and_the_held_ones(self):
        got = self.cp.apt_nvidia(APT_LIST, {"linux-image-nvidia-hwe-24.04", "nvidia-spark-mlnx-firmware-manager"})
        self.assertEqual([p["name"] for p in got], ["cuda-toolkit-config-common", "dgx-spark-ota-update-meta",
                                                    "linux-image-nvidia-hwe-24.04",
                                                    "nvidia-spark-mlnx-firmware-manager"])
        kernel = got[2]
        self.assertEqual(kernel, {"name": "linux-image-nvidia-hwe-24.04", "installed": "7.0.0-1019.19~24.04.2",
                                  "waiting": "7.0.0-1027.28~24.04.1", "held": True})
        self.assertFalse(got[1]["held"])

    def test_a_translated_listing_names_nothing(self):
        # apt's own words in French: run in the C locale, the reader takes nothing it was not meant to
        fr = "dgx-spark-ota-update-meta/noble-updates 26.09.3 all [pouvant être mis à jour depuis : 26.09.2]"
        self.assertEqual(self.cp.apt_nvidia(fr, set()), [])

    def test_cuda_from_nvidia_smi(self):
        head = "| NVIDIA-SMI 595.112.07             Driver Version: 595.112.07     CUDA Version: 13.2     |"
        self.assertEqual(self.cp.cuda_version(head), "13.2")
        self.assertIsNone(self.cp.cuda_version(""))

    def test_lane_images_skip_a_mount_flag_and_say_what_docker_has(self):
        (self.units / "qwen38-kolibri.service").write_text("[Service]\nExecStart=/bin/true\n")
        (self.units / "qwen38-keepalive.service").write_text("[Service]\nExecStart=/bin/true\n")
        pinned = "lmsysorg/sglang@sha256:" + "ab" * 32

        class EI:
            @staticmethod
            def inputs(unit, config_dir, hf_cache, ckpts, text=None):
                if unit.endswith("qwen38-keepalive.service"):
                    raise AssertionError("the proxy runs no engine image")
                return [unit], ["qwen38-auth:ro", pinned, "qwen38-kolibri:vllm-local"], []
        asked = []

        def run(argv, timeout=5.0, merge_err=False, errors="strict"):
            asked.append(argv)
            return "sha256:1\n" if argv[-1] == pinned else ""
        self.cp._ENGINE_INPUTS["mod"] = EI
        real_run = self.cp.run
        self.cp.run = run
        try:
            got = self.cp.lane_images()
        finally:
            self.cp.run = real_run
            self.cp._ENGINE_INPUTS.pop("mod", None)
            for u in ("qwen38-kolibri.service", "qwen38-keepalive.service"):
                (self.units / u).unlink()
        self.assertEqual(got, [{"unit": "qwen38-kolibri.service", "image": pinned, "here": True},
                               {"unit": "qwen38-kolibri.service", "image": "qwen38-kolibri:vllm-local", "here": False}])
        self.assertTrue(all(a[:3] == ["docker", "image", "inspect"] for a in asked), asked)

    def test_the_facts_are_kept_ten_minutes_unless_asked_again(self):
        calls = []

        def run(argv, timeout=5.0, merge_err=False, errors="strict"):
            calls.append(argv[0])
            return ""
        real_run, real_images = self.cp.run, self.cp.lane_images
        self.cp.run, self.cp.lane_images = run, lambda: []
        self.cp._UPDATES.update(ts=0.0, facts=None)
        try:
            first = self.cp.updates_facts()
            n = len(calls)
            self.assertIs(self.cp.updates_facts(), first)
            self.assertEqual(len(calls), n, "a second read within ten minutes asks nothing")
            self.assertIsNot(self.cp.updates_facts(fresh=True), first)
            self.assertGreater(len(calls), n)
        finally:
            self.cp.run, self.cp.lane_images = real_run, real_images
            self.cp._UPDATES.update(ts=0.0, facts=None)
        self.assertNotIn("fwupdmgr", calls)

    def test_apt_check_missing_and_apt_check_failing_are_two_answers(self):
        real_run, real_images, real_check = self.cp.run, self.cp.lane_images, self.cp.APT_CHECK
        self.cp.run, self.cp.lane_images = (lambda argv, timeout=5.0, merge_err=False, errors="strict":
                                            "E: the lists are locked" if argv[-1] == str(self.tmp / "apt-check") else ""), \
            (lambda: [])
        try:
            self.cp.APT_CHECK = self.tmp / "apt-check"
            self.cp._UPDATES.update(ts=0.0, facts=None)
            self.assertEqual(self.cp.updates_facts(fresh=True)["apt_check"], "absent")
            (self.tmp / "apt-check").write_text("#!/bin/sh\n")
            got = self.cp.updates_facts(fresh=True)
            self.assertEqual((got["apt_check"], got["packages"]), ("no answer", None))
        finally:
            self.cp.run, self.cp.lane_images, self.cp.APT_CHECK = real_run, real_images, real_check
            self.cp._UPDATES.update(ts=0.0, facts=None)
            (self.tmp / "apt-check").unlink(missing_ok=True)

    def test_apt_check_counts_no_phased_update(self):
        # inside the cockpit's service, its own mount namespace, apt did not phase updates as on the box: apt-check said
        # 100 where the box said 97 (2026-12-10); with phased updates never counted, both say the same
        asked = []
        real_run, real_images, real_check = self.cp.run, self.cp.lane_images, self.cp.APT_CHECK
        self.cp.run = lambda argv, timeout=5.0, merge_err=False, errors="strict": asked.append(argv) or ""
        self.cp.lane_images = lambda: []
        try:
            self.cp.APT_CHECK = self.tmp / "apt-check"
            (self.tmp / "apt-check").write_text("#!/bin/sh\n")
            self.cp._UPDATES.update(ts=0.0, facts=None)
            self.cp.updates_facts(fresh=True)
        finally:
            self.cp.run, self.cp.lane_images, self.cp.APT_CHECK = real_run, real_images, real_check
            self.cp._UPDATES.update(ts=0.0, facts=None)
            (self.tmp / "apt-check").unlink(missing_ok=True)
        call = next(a for a in asked if a[-1] == str(self.tmp / "apt-check"))
        self.assertEqual(call[:2], ["env", f"APT_CONFIG={DASH / 'apt-check.conf'}"])
        conf = [ln.strip() for ln in (DASH / "apt-check.conf").read_text().splitlines()
                if ln.strip() and not ln.lstrip().startswith("//")]
        self.assertEqual(conf, ['APT::Get::Never-Include-Phased-Updates "true";'])

    def test_nothing_here_runs_fwupdmgr_or_changes_the_box(self):
        src = (DASH / "cockpit.py").read_text()
        a = src.index("# ── The Updates page (discussion #87)")
        b = src.index("@guard\ndef collect_repo():")
        body = "\n".join(ln for ln in src[a:b].splitlines() if not ln.lstrip().startswith("#"))
        body = body.split('"""')
        code = "".join(body[0::2])  # the code, without the docstrings that name what it never does
        for word in ("fwupdmgr", "sudo", "apt-get", "\"install\"", "\"upgrade\"", "\"update\"", "rmi", "\"pull\""):
            self.assertNotIn(word, code, word)


if __name__ == "__main__":
    unittest.main()
