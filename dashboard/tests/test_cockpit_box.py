#!/usr/bin/env python3
"""The machine panel says which box this is: its memory class and the name its maker sells it
under (boxmem.py), and the lanes' units that fit it, which the page reads to say a lane a 64 GB
DGX Spark cannot hold needs a 128 GB one (2026-10-23). The cockpit runs dry here, on a DMI of the
test's own."""
import importlib.util
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

HERE = Path(__file__).resolve()
DASH = HERE.parents[1]
REPO = HERE.parents[2]
sys.path.insert(0, str(DASH))
ENV_BEFORE = dict(os.environ)


def tearDownModule():
    os.environ.clear()
    os.environ.update(ENV_BEFORE)


class TheBox(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="cockpit-box-"))
        (cls.tmp / "config").mkdir()
        (cls.tmp / "config" / "api-key").write_text("k\n")
        dmi = cls.tmp / "dmi"
        dmi.mkdir()
        for k, v in (("sys_vendor", "ASUSTeK COMPUTER INC."), ("product_name", "GX10"), ("product_family", "DGX Spark")):
            (dmi / k).write_text(v + "\n")
        closed = "http://127.0.0.1:1"
        os.environ.update(HOME=str(cls.tmp), COCKPIT_DRY_RUN="1", COCKPIT_CONFIG_DIR=str(cls.tmp / "config"),
                          COCKPIT_REPO_DIR=str(REPO), COCKPIT_PORT="0", COCKPIT_AGENT_PORT="0",
                          COCKPIT_AUTOHEAL="0", COCKPIT_ENGINE=closed, COCKPIT_PROXY=closed,
                          COCKPIT_IMAGE=closed, COCKPIT_IMAGE_H3=closed, COCKPIT_VIDEO=closed, COCKPIT_TRANSCRIBE=closed,
                          QWEN38_DMI_DIR=str(dmi))
        spec = importlib.util.spec_from_file_location("cockpit_box_under_test", DASH / "cockpit.py")
        cls.cp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.cp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def box(self, cls):
        patch = mock.patch.dict(os.environ, {"QWEN38_MEMORY_CLASS": cls})
        patch.start()
        self.addCleanup(patch.stop)
        self.cp._BOX.clear()
        self.addCleanup(self.cp._BOX.clear)
        return self.cp.box_info()

    def test_a_64_gb_box_and_the_two_lanes_that_fit_it(self):
        self.assertEqual(self.box("64"), {"cls": "64", "name": "ASUS Ascent GX10",
                                          "fits": ["qwen38-nemotron.service", "qwen38-sglang.service"],
                                          "targets": ["arete", "daisyrose", "nemotron", "stock", "uncensored"]})

    def test_a_128_gb_box_and_every_lane(self):
        got = self.box("128")
        self.assertEqual((got["cls"], got["name"]), ("128", "ASUS Ascent GX10"))
        self.assertEqual(set(got["fits"]), set(self.cp.UNIT_OF_LANE.values()))
        self.assertIn("fp8", got["targets"])

    def test_the_machine_panel_carries_it(self):
        self.box("64")
        self.assertEqual(self.cp.collect_machine()["box"]["cls"], "64")

    def test_a_box_that_cannot_be_read_is_unknown_not_a_failed_panel(self):
        patch = mock.patch.dict(os.environ, {"QWEN38_MEMORY_CLASS": "96"})      # boxmem.py refuses it
        patch.start()
        self.addCleanup(patch.stop)
        self.cp._BOX.clear()
        self.addCleanup(self.cp._BOX.clear)
        self.assertEqual(self.cp.box_info(), {"cls": None, "name": None, "fits": None, "targets": None})
        self.assertIn("mem", self.cp.collect_machine())

    def test_the_disk_of_the_models_is_the_tightest_of_the_caches_and_read_once_a_minute(self):
        # Now knew the home's disk and Docker's, and not the models': 2 GiB left of 1,877 read "128 GiB" (audit of 2026-11-30)
        class Vfs:
            f_frsize = 1
        room = {str(Path.home()): (100, 60), "/var/lib/docker": (100, 60), "/a": (900, 500), "/b": (900, 2)}

        def statvfs(path):
            if path == "/gone":
                raise OSError(path)
            v = Vfs()
            v.f_blocks, v.f_bavail = room[path]
            return v
        self.cp._MODEL_CACHES.update(at=0.0, paths=[])
        self.addCleanup(self.cp._MODEL_CACHES.update, at=0.0, paths=[])
        with mock.patch.object(self.cp, "lane_caches", return_value=["/a", "/gone", "/b"]) as caches, mock.patch.object(self.cp.os, "statvfs", statvfs):
            disks = [self.cp.collect_machine()["disks"] for _ in range(3)][-1]
        self.assertEqual(disks["models"], {"total": 900, "free": 2})
        self.assertEqual(disks["home"], {"total": 100, "free": 60})
        self.assertEqual(caches.call_count, 1, "the units are read once a minute, not at every second")
        # a unit that cannot be read costs the models' row and nothing else
        self.cp._MODEL_CACHES.update(at=0.0, paths=[])
        with mock.patch.object(self.cp, "lane_caches", side_effect=OSError("x")):
            self.assertNotIn("models", self.cp.collect_machine()["disks"])

    def spark_net(self):
        net = Path(tempfile.mkdtemp(dir=self.tmp))
        self.addCleanup(shutil.rmtree, net, True)
        patch = mock.patch.object(self.cp, "SPARK_NET", net)
        patch.start()
        self.addCleanup(patch.stop)
        return net

    @staticmethod
    def spark_path(net, name, pci, state="up", speed="100000", vendor="0x15b3", driver="mlx5_core"):
        # Like sysfs, a netdev points to its PCI function and that function to its driver.
        dev = net / name
        dev.mkdir()
        slot = net.parent / (net.name + "-pci") / pci
        slot.mkdir(parents=True, exist_ok=True)
        (dev / "device").symlink_to(slot)
        if not (slot / "driver").is_symlink():
            (slot.parent / driver).mkdir(exist_ok=True)
            (slot / "driver").symlink_to(slot.parent / driver)
        (slot / "vendor").write_text(vendor + "\n")
        (dev / "operstate").write_text(state + "\n")
        (dev / "speed").write_text(speed + "\n")
        return dev

    def test_spark_links_no_card_visible_is_a_successful_read(self):
        net = self.spark_net()
        (net / "lo").mkdir()
        (net / "bonding_masters").write_text("bond0\n")
        self.assertEqual(self.cp.collect_spark_links(), {
            "node_id": "local", "status": "ok",
            "ports": [{"port": port, "paths": [
                {"domain": d, "observed": False, "state": "unknown", "speed_mbps": None}
                for d in (0, 2)]} for port in (0, 1)]})

    def test_spark_links_unavailable_is_distinct_from_no_card_visible(self):
        net = self.spark_net()
        empty = self.cp.collect_spark_links()
        net.rmdir()
        expected = dict(empty, status="unavailable")
        self.assertEqual(self.cp.collect_spark_links(), expected)
        with mock.patch.object(Path, "iterdir", side_effect=PermissionError("private detail")):
            self.assertEqual(self.cp.collect_spark_links(), expected)

    def test_spark_links_both_paths_per_port_keep_their_own_state_and_speed(self):
        net = self.spark_net()
        self.spark_path(net, "renamed", "0002:01:00.0", speed="50000")
        self.spark_path(net, "enp1s0f1np1", "0000:01:00.1", state="down", speed="-1")
        self.spark_path(net, "enP2p1s0f1np1", "0002:01:00.1", speed="200000")
        self.spark_path(net, "enp1s0f0np0", "0000:01:00.0")
        self.assertEqual(self.cp.collect_spark_links(), {"node_id": "local", "status": "ok", "ports": [
            {"port": 0, "paths": [
                {"domain": 0, "observed": True, "state": "up", "speed_mbps": 100000},
                {"domain": 2, "observed": True, "state": "up", "speed_mbps": 50000}]},
            {"port": 1, "paths": [
                {"domain": 0, "observed": True, "state": "down", "speed_mbps": None},
                {"domain": 2, "observed": True, "state": "up", "speed_mbps": 200000}]}]})

    def test_spark_links_one_visible_path_does_not_imply_a_second(self):
        net = self.spark_net()
        self.spark_path(net, "local-only", "0002:01:00.1")
        data = self.cp.collect_spark_links()
        self.assertEqual(data["status"], "ok")
        self.assertEqual([p["observed"] for row in data["ports"] for p in row["paths"]],
                         [False, False, False, True])

    def test_spark_links_a_matching_interface_name_alone_is_no_evidence(self):
        net = self.spark_net()
        empty = self.cp.collect_spark_links()
        self.spark_path(net, "enp1s0f0np0", "0000:01:00.0", vendor="0x1234")
        self.spark_path(net, "enP2p1s0f0np0", "0002:01:00.0", driver="other")
        self.spark_path(net, "enP2p1s0f1np1", "0003:01:00.1")
        self.spark_path(net, "enp1s0f1np1", "0000:02:00.1")
        self.assertEqual(self.cp.collect_spark_links(), empty)

    def test_spark_links_unreadable_or_ambiguous_evidence_is_local_to_one_path(self):
        net = self.spark_net()
        a = self.spark_path(net, "a", "0000:01:00.0")
        self.spark_path(net, "b", "0002:01:00.0")
        expected = self.cp.collect_spark_links()
        expected["status"] = "partial"
        expected["ports"][0]["paths"][0] = dict(domain=0, observed=False, state="unknown", speed_mbps=None)
        vendor = a / "device" / "vendor"
        vendor.write_text("unreadable")
        self.assertEqual(self.cp.collect_spark_links(), expected)
        vendor.unlink()
        self.assertEqual(self.cp.collect_spark_links(), expected)
        self.spark_path(net, "alias", "0000:01:00.0")
        self.assertEqual(self.cp.collect_spark_links(), expected)

    def test_spark_links_unknown_fields_never_publish_raw_values(self):
        net = self.spark_net()
        a = self.spark_path(net, "local-only", "0000:01:00.0")
        (a / "speed").unlink()
        for bad in (None, "-1", "4294967295", "0", "private detail", "9" * 100):
            if bad is not None:
                (a / "speed").write_text(bad)
            data = self.cp.collect_spark_links()
            self.assertEqual(data["status"], "partial")
            self.assertEqual(data["ports"][0]["paths"][0],
                             dict(domain=0, observed=True, state="up", speed_mbps=None))
        (a / "speed").write_text("100000")
        for state in (b"unknown", b"dormant", b"private detail\xff"):
            (a / "operstate").write_bytes(state)
            data = self.cp.collect_spark_links()
            self.assertEqual(data["status"], "partial")
            self.assertEqual(data["ports"][0]["paths"][0],
                             dict(domain=0, observed=True, state="unknown", speed_mbps=None))

    def test_spark_links_sample_every_fifteen_seconds(self):
        self.assertEqual([(period, tier["spark_links"]) for period, tier in self.cp.TIERS if "spark_links" in tier],
                         [(15.0, self.cp.collect_spark_links)])



if __name__ == "__main__":
    unittest.main()
