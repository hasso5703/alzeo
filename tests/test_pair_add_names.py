"""One controller, up to seven direct peers. No SSH, sockets, keys or running proxies."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import ssl
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


def load(path):
    spec = importlib.util.spec_from_file_location("pair_test", ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PairNames(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        # Keep the installed proxy's actual name, pin and PEM parsing. No TLS connections.
        with patch.dict(os.environ, {"HOME": tmp.name}, clear=True), patch.object(sys, "argv", ["proxy"]):
            self.proxy = load("servers/keepalive-proxy.py")
        self.proxy._pair_tls = lambda conf: None
        self.boxes, self.calls = {}, []
        self.controller = self.box("controller")
        self.worker = self.box("worker")

    def box(self, host, name=None):
        with patch.dict(os.environ, {"HOME": str(self.root / host)}, clear=True):
            tool = load("clients/pair.py")

        def identity(_):
            # Public synthetic bytes distinguish two machines with the same display name.
            tool.IDENTITY.mkdir(exist_ok=True)
            cert = tool.IDENTITY / "cert.pem"
            if not cert.exists():
                cert.write_text(ssl.DER_cert_to_PEM_cert(host.encode()))
            return cert.read_text()

        tool.ensure_identity = identity
        tool.proxy_module = lambda: self.proxy
        tool.reach = lambda *args: ([], None)
        tool.ssh_call = self.exchange
        self.boxes[host] = tool
        self.cli(tool, "name", name or host)
        return tool

    def exchange(self, dest, do, req, timeout=None):
        self.calls.append(do)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.boxes[dest].remote(dict(req, do=do))
        reply = json.loads(out.getvalue())
        if "error" in reply:
            raise SystemExit(reply["error"])
        return reply

    def cli(self, tool, *args):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            tool.main(list(args))
        return out.getvalue()

    def add(self, host, *opts):
        return self.cli(self.controller, "add", host, "--back", "controller", *opts)

    def files(self):
        return {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

    def assert_conflict(self, host, *opts):
        self.calls.clear()
        before = self.files()
        with self.assertRaisesRegex(SystemExit, "different certificate.*pair.py name") as conflict:
            self.add(host, *opts)
        self.assertEqual(self.calls, ["preview"])
        self.assertEqual(self.files(), before)
        return str(conflict.exception)

    def test_controller_rejects_a_homonym_before_the_other_box_writes(self):
        self.add("worker")
        newcomer = self.box("newcomer", "worker")
        self.assert_conflict("newcomer")  # no identity yet
        self.cli(newcomer, "identity")
        self.assert_conflict("newcomer", "--no-check")
        self.cli(newcomer, "name", "worker2")
        self.add("newcomer")
        self.assertEqual([p["name"] for p in self.controller.read_conf()["peers"]], ["worker", "worker2"])

    def test_worker_rejects_a_homonym_before_either_box_writes(self):
        other = self.box("other", "controller")
        self.cli(other, "add", "worker", "--back", "other")
        self.assert_conflict("worker")
        self.cli(self.controller, "identity")
        self.assert_conflict("worker", "--no-check")

    def test_reinstall_requires_explicit_removal_on_the_box_with_the_old_pin(self):
        self.add("worker")
        for changed, owner in (("worker", "controller"), ("controller", "worker")):
            with self.subTest(changed=changed):
                box, keeper = self.boxes[changed], self.boxes[owner]
                cert = box.IDENTITY / "cert.pem"
                cert.unlink()
                self.assert_conflict("worker")
                cert.write_text(ssl.DER_cert_to_PEM_cert((changed + "-new").encode()))
                message = self.assert_conflict("worker", "--no-check")
                self.assertIn("pair.py identity", message)
                self.assertIn(f"pair.py remove {changed} on {owner}", message)
                self.cli(keeper, "remove", changed)
                self.add("worker")
                self.assertEqual(keeper.read_conf()["peers"][0]["sha256"], box.colons(box.my_sha(self.proxy)))

    def test_remove_after_reinstall_keeps_the_other_boxs_unrelated_homonym(self):
        self.box("sibling")
        self.add("sibling")
        keep = self.controller.read_conf()
        self.add("worker")
        fresh = self.box("replacement", "worker")
        other = self.box("other", "controller")
        self.cli(other, "add", "replacement", "--back", "other")
        self.boxes["worker"] = fresh
        before = fresh.PAIR_FILE.read_bytes()
        message = self.cli(self.controller, "remove", "worker")
        self.assertIn("different certificate", message)
        self.assertEqual(self.controller.read_conf(), keep)
        self.assertEqual(fresh.PAIR_FILE.read_bytes(), before)

    def test_remove_on_the_other_box_follows_the_pin_even_if_its_name_is_reused(self):
        self.add("worker")
        conf = self.worker.read_conf()
        conf["peers"][0]["name"] = "previous"
        self.worker.PAIR_FILE.write_text(json.dumps(conf))
        other = self.box("other", "controller")
        self.cli(other, "add", "worker", "--back", "other")
        self.cli(self.controller, "remove", "worker")
        peer, = self.worker.read_conf()["peers"]
        self.assertEqual(peer["sha256"], other.colons(other.my_sha(self.proxy)))

    def test_remove_without_this_boxs_certificate_requests_manual_cleanup(self):
        self.add("worker")
        (self.controller.IDENTITY / "cert.pem").unlink()
        before = self.worker.PAIR_FILE.read_bytes()
        message = self.cli(self.controller, "remove", "worker")
        self.assertIn("pair.py remove controller", message)
        self.assertEqual(self.worker.PAIR_FILE.read_bytes(), before)
        self.assertEqual(self.controller.read_conf()["peers"], [])

    def test_paired_controller_cannot_be_renamed_in_place(self):
        self.box("sibling")
        self.add("sibling")
        other = self.box("other", "controller")
        self.cli(other, "add", "worker", "--back", "other")
        message = self.assert_conflict("worker")
        self.assertIn("worker already has a peer named controller", message)
        self.assertIn("remove its peers", message)

    def test_same_pin_can_repair_a_missing_cert_file_field_on_either_box(self):
        self.add("worker")
        for box in (self.controller, self.worker):
            conf = box.read_conf()
            (box.CONFIG / conf["peers"][0].pop("cert_file")).unlink()
            box.PAIR_FILE.write_text(json.dumps(conf))
        with patch.object(self.controller, "reach", return_value=(None, "offline")):
            with self.assertRaisesRegex(SystemExit, "offline"):
                self.add("worker")
        for box in (self.controller, self.worker):
            entry, = box.read_conf()["peers"]
            pem = (box.CONFIG / entry["cert_file"]).read_text()
            self.assertEqual(entry["sha256"], box.colons(box.fingerprint(self.proxy, pem, "restored")))
        self.add("worker")

    def test_bad_entries_are_reported_without_changes(self):
        self.add("worker")
        for box in (self.controller, self.worker):
            original = box.PAIR_FILE.read_bytes()
            peer, = box.read_conf()["peers"]
            del peer["sha256"]
            for broken in (None, peer):
                with self.subTest(box=box.CONFIG, broken=broken):
                    box.PAIR_FILE.write_text(json.dumps(dict(box.read_conf(), peers=[broken])))
                    before = self.files()
                    self.calls.clear()
                    with self.assertRaisesRegex(SystemExit, "sha256"):
                        self.add("worker")
                    self.assertEqual(self.calls, ["preview"])
                    self.assertEqual(self.files(), before)
            box.PAIR_FILE.write_bytes(original)

    def test_repeat_add_when_the_proxy_preserves_colons_in_pins(self):
        self.add("worker")
        parse = self.proxy._pair_parse

        def parse_with_colons(text):
            conf = parse(text)
            for peer in conf["peers"]:
                peer["sha256"] = self.controller.colons(peer["sha256"])
            return conf

        with patch.object(self.proxy, "_pair_parse", parse_with_colons):
            self.assertIn("same certificate", self.add("worker"))

    def test_failed_rename_restores_both_names_and_certificates(self):
        self.add("worker")
        boxes = (self.controller, self.worker)

        def peers():
            restored = []
            for box in boxes:
                entry, = box.read_conf()["peers"]
                cert = box.CONFIG / entry.pop("cert_file")
                restored.append((entry, cert.read_bytes()))
                self.assertEqual(list(box.PAIR_DIR.glob("*.crt")), [cert])
            return restored

        before = peers()
        for box in boxes:
            conf = box.read_conf()
            box.PAIR_FILE.write_text(json.dumps(dict(conf, name=conf["name"] + "2")))
        self.worker.reach = lambda *args: (None, "offline")
        with self.assertRaisesRegex(SystemExit, "offline"):
            self.add("worker")
        self.assertEqual(peers(), before)
        self.assertFalse(list(self.root.rglob("undo-*")))

    def test_interruptions_before_accept_need_no_undo(self):
        before = self.files()
        with patch.object(self.worker, "do_preview", side_effect=SystemExit("timeout")):
            with self.assertRaisesRegex(SystemExit, "timeout"):
                self.add("worker")
        with patch.object(self.controller, "ensure_identity", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.add("worker")
        self.assertEqual(self.calls, ["preview", "preview"])
        self.assertEqual(self.files(), before)

    def test_retry_after_first_check_failed_keeps_the_new_identity(self):
        with patch.object(self.controller, "reach", return_value=(None, "offline")):
            with self.assertRaisesRegex(SystemExit, "offline"):
                self.add("worker")
        pin = self.worker.my_sha(self.proxy)
        self.assertIsNotNone(pin)
        self.add("worker")
        self.assertEqual(self.controller.read_conf()["peers"][0]["sha256"], self.controller.colons(pin))

    def test_seven_direct_peers_and_a_repeat_add(self):
        for i in range(2, 9):
            old = self.controller.read_conf()["peers"]
            host = f"spark{i}"
            worker = self.box(host)
            self.add(host)
            peers = self.controller.read_conf()["peers"]
            self.assertEqual(peers[:-1], old)
            self.assertEqual(peers[-1]["name"], host)
            self.assertEqual([q["name"] for q in worker.read_conf()["peers"]], ["controller"])
        self.box("different", "spark4")
        self.assert_conflict("different")
        self.add("spark4")
        new = self.controller.read_conf()["peers"]
        self.assertEqual(new[:-1], [q for q in peers if q["name"] != "spark4"])
        self.assertEqual(new[-1]["sha256"], peers[2]["sha256"])
        self.assertEqual(len(list(self.controller.PAIR_DIR.glob("*.crt"))), 7)

    def test_failed_seventh_add_keeps_the_first_six(self):
        for i in range(2, 8):
            self.box(f"spark{i}")
            self.add(f"spark{i}")
        self.cli(self.worker, "identity")
        before = self.files()
        self.worker.reach = lambda *args: (None, "offline")
        with self.assertRaisesRegex(SystemExit, "offline"):
            self.add("worker")
        restored = self.files()
        # The existing empty-pair writer orders name before peers after rollback.
        worker_file = self.worker.PAIR_FILE.relative_to(self.root)
        self.assertEqual(json.loads(restored.pop(worker_file)), json.loads(before.pop(worker_file)))
        self.assertEqual(restored, before)

    def test_a_renamed_peer_cannot_take_another_peers_name(self):
        self.add("worker")
        self.box("other")
        self.add("other")
        conf = self.worker.read_conf()
        self.worker.PAIR_FILE.write_text(json.dumps(dict(conf, name="other")))
        self.assert_conflict("worker")
        self.worker.PAIR_FILE.write_text(json.dumps(dict(conf, name="renamed")))
        self.add("worker")
        self.assertEqual([q["name"] for q in self.controller.read_conf()["peers"]], ["other", "renamed"])

    def test_collision_after_preview_is_rechecked_on_the_controller(self):
        self.add("worker")
        newcomer = self.box("newcomer", "worker")
        before = self.controller.PAIR_FILE.read_bytes()
        self.controller.PAIR_FILE.write_text('{"name": "controller", "peers": []}')

        def exchange(dest, do, req, timeout=None):
            if do == "accept":
                self.controller.PAIR_FILE.write_bytes(before)
            return self.exchange(dest, do, req, timeout)

        self.controller.ssh_call = exchange
        with self.assertRaisesRegex(SystemExit, "different certificate"):
            self.add("newcomer")
        self.assertEqual(self.controller.PAIR_FILE.read_bytes(), before)
        self.assertEqual(newcomer.read_conf()["peers"], [])
        self.assertEqual(self.calls[-1], "undo")

    def test_collision_after_preview_is_rechecked_on_the_worker(self):
        other = self.box("other", "controller")
        self.cli(other, "add", "worker", "--back", "other")
        before = self.worker.PAIR_FILE.read_bytes()
        self.worker.PAIR_FILE.write_text('{"name": "worker", "peers": []}')

        def exchange(dest, do, req, timeout=None):
            if do == "accept":
                self.worker.PAIR_FILE.write_bytes(before)
            return self.exchange(dest, do, req, timeout)

        self.controller.ssh_call = exchange
        with self.assertRaisesRegex(SystemExit, "different certificate"):
            self.add("worker")
        self.assertEqual(self.worker.PAIR_FILE.read_bytes(), before)
        self.assertEqual(self.controller.read_conf()["peers"], [])

    def test_a_different_box_at_accept_is_refused(self):
        def exchange(dest, do, req, timeout=None):
            if do == "accept":
                self.cli(self.worker, "name", "changed")
            return self.exchange(dest, do, req, timeout)

        self.controller.ssh_call = exchange
        with self.assertRaisesRegex(SystemExit, "name or certificate changed"):
            self.add("worker")
        self.assertEqual(self.controller.read_conf()["peers"], [])
        self.assertEqual(self.worker.read_conf()["peers"], [])


if __name__ == "__main__":
    unittest.main()
