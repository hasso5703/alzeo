"""What Alzeo Live's guide is told of the box (dashboard/live_reach.py): Tailscale and its Serve rules, NVIDIA Sync, a
microphone of the box's own, and how the connection came.

No command runs: the Tailscale CLI is a function handed its argv, and every file is written in a throw-away folder.
The JSON shapes are those `tailscale status --json` and `tailscale serve status --json` print (1.106).
"""

import importlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "dashboard"))
reach = importlib.import_module("live_reach")
panel = importlib.import_module("live_panel")

NAME = "spark-1a2b.tail1234.ts.net"
RUNNING = {"BackendState": "Running", "Self": {"DNSName": NAME + "."}, "CertDomains": [NAME]}


def serve(*rules, funnel=()):
    """A serve config with one "/" handler per (port, target)."""
    return {"TCP": {str(p): {"HTTPS": True} for p, _ in rules},
            "Web": {f"{NAME}:{p}": {"Handlers": {"/": {"Proxy": t}}} for p, t in rules},
            **({"AllowFunnel": {f"{NAME}:{p}": True for p in funnel}} if funnel else {})}


def cli(status=RUNNING, served=None):
    """The Tailscale CLI as tailscale() calls it: what each read prints, None for a failed command."""
    def run(argv):
        if argv == ["tailscale", "status", "--json", "--peers=false"]:
            return status
        if argv == ["tailscale", "serve", "status", "--json"]:
            return served if served is not None else {}
        raise AssertionError(f"unexpected command {argv}")
    return run


def ts(port=30090, relay=30091, busy=(), **kw):
    return reach.tailscale(port, relay, set(busy), run=cli(**kw), which=lambda name: "/usr/bin/" + name)


class Addresses(unittest.TestCase):
    def test_the_tailnet_ranges_and_nothing_else(self):
        for addr in ("100.64.0.1", "100.127.255.254", "100.101.102.103%tailscale0", "fd7a:115c:a1e0::1",
                     "::ffff:100.64.0.9"):
            self.assertTrue(reach.on_tailnet(addr), addr)
        for addr in ("100.63.255.255", "100.128.0.1", "192.168.1.20", "127.0.0.1", "fd7a:115c:a1e1::1", "", None,
                     "spark.local", "100.64.0.1.5"):
            self.assertFalse(reach.on_tailnet(addr), addr)

    def test_a_proxy_target_is_the_box_s_own_port_only(self):
        for target in ("http://127.0.0.1:30090", "http://localhost:30090/", "http://[::1]:30090", "30090",
                       "127.0.0.1:30090"):
            self.assertTrue(reach.proxies_to(target, 30090), target)
        for target in ("http://127.0.0.1:300900", "http://192.168.1.20:30090", "https://127.0.0.1:30090",
                       "http://127.0.0.1:30091", "", None, "file:///srv"):
            self.assertFalse(reach.proxies_to(target, 30090), target)

    def test_listening_ports_come_from_proc(self):
        with tempfile.TemporaryDirectory() as tmp:
            tcp = Path(tmp) / "tcp"
            tcp.write_text("  sl  local_address rem_address   st tx_queue rx_queue\n"
                           "   0: 00000000:7592 00000000:0000 0A 00000000:00000000 00:00000000 00000000\n"   # 30098 listen
                           "   1: 3C367264:20FB 00000000:0000 0A 00000000:00000000 00:00000000 00000000\n"   # 8443 listen
                           "   2: 0100007F:7592 0100007F:D2F0 01 00000000:00000000 00:00000000 00000000\n"   # established
                           "   3: garbage\n")
            self.assertEqual(reach.listening_ports((str(tcp), str(Path(tmp) / "missing"))), {30098, 8443})


class Tailscale(unittest.TestCase):
    def test_missing_stopped_or_signed_out(self):
        self.assertEqual(reach.tailscale(30090, 30091, set(), run=cli(), which=lambda name: None), {"installed": False})
        for status in ({"BackendState": "Stopped"}, {"BackendState": "NeedsLogin"}):
            self.assertEqual(ts(status=status), {"installed": True, "running": False}, status)
        # nothing readable (tailscaled slow past the timeout, an odd answer) is unknown, never "stopped": the page came
        # through Tailscale may well be talking to it (critical review of v1.79.0)
        for status in (None, ["Running"], "x"):
            self.assertEqual(ts(status=status), {"installed": True, "running": None}, status)

    def test_a_rule_on_the_cockpit_gives_its_address_and_the_relay_s_command(self):
        out = ts(served=serve((8443, "http://127.0.0.1:30090"), (443, "http://127.0.0.1:4096")))
        self.assertEqual(out["url"], f"https://{NAME}:8443/")
        self.assertEqual(out["relay_cmd"], "sudo tailscale serve --bg --https=8444 http://127.0.0.1:30091")
        self.assertEqual((out["cmd"], out["public"], out["url_public"], out["https"], out["name"]), (None, [], False, True, NAME))

    def test_no_relay_command_past_the_last_port(self):
        out = ts(served=serve((65535, "http://127.0.0.1:30090")))
        self.assertEqual(out["relay_cmd"], None)  # 65536 is no port

    def test_port_443_needs_no_port_in_the_address(self):
        out = ts(served=serve((443, "http://localhost:30090")))
        self.assertEqual(out["url"], f"https://{NAME}/")
        self.assertEqual(out["relay_cmd"], "sudo tailscale serve --bg --https=444 http://127.0.0.1:30091")

    def test_a_relay_already_served_and_a_relay_port_taken(self):
        out = ts(served=serve((8443, "http://127.0.0.1:30090"), (8444, "http://127.0.0.1:30091")))
        self.assertEqual(out["relay_cmd"], None)
        out = ts(served=serve((8443, "http://127.0.0.1:30090")), busy={8444})
        self.assertEqual((out["url"], out["relay_cmd"]), (f"https://{NAME}:8443/", None))
        out = ts(relay=0, served=serve((8443, "http://127.0.0.1:30090")))
        self.assertEqual(out["relay_cmd"], None)

    def test_a_relay_on_another_port_than_the_next_is_no_relay_for_the_page(self):
        # the page on 8443 looks for the relay on 8444 alone (agent.js): one served on 9443 leaves it without
        # (review of v1.79.0)
        out = ts(served=serve((8443, "http://127.0.0.1:30090"), (9443, "http://127.0.0.1:30091")))
        self.assertEqual(out["relay_cmd"], "sudo tailscale serve --bg --https=8444 http://127.0.0.1:30091")
        out = ts(served=serve((9443, "http://127.0.0.1:30091")), busy={9442})
        self.assertEqual(out["cmd"], "sudo tailscale serve --bg --https=8443 http://127.0.0.1:30090"
                                     " && sudo tailscale serve --bg --https=8444 http://127.0.0.1:30091")

    def test_a_rule_over_plain_http_is_no_https_address(self):
        # `tailscale serve --http=80 30090` writes its Web entry too, with HTTP on its port (ipn/serve.go): the page it
        # opens is no secure context, so no https address may be said of it (final review of v1.79.0)
        plain = {"TCP": {"80": {"HTTP": True}}, "Web": {f"{NAME}:80": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:30090"}}}}}
        out = ts(served=plain)
        self.assertEqual(out["url"], None)
        self.assertEqual(out["cmd"], "sudo tailscale serve --bg --https=8443 http://127.0.0.1:30090"
                                     " && sudo tailscale serve --bg --https=8444 http://127.0.0.1:30091")
        # a relay served over plain http on 8444 is no relay: the cockpit and its relay go on the next free pair
        plain_relay = {"TCP": {"8444": {"HTTP": True}}, "Web": {f"{NAME}:8444": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:30091"}}}}}
        self.assertEqual(ts(served=plain_relay)["cmd"], "sudo tailscale serve --bg --https=9443 http://127.0.0.1:30090"
                                                        " && sudo tailscale serve --bg --https=9444 http://127.0.0.1:30091")

    def test_a_public_rule_is_said_public(self):
        out = ts(served=serve((443, "http://127.0.0.1:30090"), funnel=(443,)))
        self.assertEqual((out["url"], out["url_public"], out["public"]), (f"https://{NAME}/", True, [f"https://{NAME}/"]))
        out = ts(served=serve((443, "http://127.0.0.1:30090"), funnel=(8443,)))
        self.assertEqual((out["url_public"], out["public"]), (False, []))

    def test_any_public_rule_is_said_and_the_link_is_a_private_one(self):
        # the first rule private, a second one public: the page said "private" of a cockpit open to the internet
        # (critical review of v1.79.0)
        out = ts(served=serve((443, "http://127.0.0.1:30090"), (8443, "http://127.0.0.1:30090"), funnel=(8443,)))
        self.assertEqual((out["url"], out["url_public"], out["public"]), (f"https://{NAME}/", False, [f"https://{NAME}:8443/"]))
        out = ts(served=serve((8443, "http://127.0.0.1:30090"), (8444, "http://127.0.0.1:30091"), funnel=(8444,)))
        self.assertEqual((out["url_public"], out["public"]), (False, [f"https://{NAME}:8444/"]))

    def test_a_rule_to_the_box_s_own_address_counts_and_a_former_name_does_not(self):
        status = {**RUNNING, "Self": {"DNSName": NAME + ".", "TailscaleIPs": ["100.101.102.103", "fd7a:115c:a1e0::5"]}}
        own = ts(status=status, served=serve((8443, "http://100.101.102.103:30090")))
        self.assertEqual(own["url"], f"https://{NAME}:8443/")
        v6 = ts(status=status, served=serve((8443, "http://[fd7a:115c:a1e0::5]:30090")))
        self.assertEqual(v6["url"], f"https://{NAME}:8443/")
        elsewhere = ts(status=status, served=serve((8443, "http://100.101.102.104:30090")))
        self.assertEqual(elsewhere["url"], None)
        # the machine renamed: its rule stays under the former name, which no device reaches any more
        former = {"TCP": {"8443": {"HTTPS": True}},
                  "Web": {"old-name.tail1234.ts.net:8443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:30090"}}}}}
        out = ts(served=former)
        self.assertEqual(out["url"], None)
        self.assertTrue(out["cmd"].startswith("sudo tailscale serve --bg --https=9443 "), out["cmd"])

    def test_no_rule_gives_the_command_and_the_address_it_will_open(self):
        out = ts(served=serve((443, "http://127.0.0.1:4096")))
        self.assertEqual(out["cmd"], "sudo tailscale serve --bg --https=8443 http://127.0.0.1:30090"
                                     " && sudo tailscale serve --bg --https=8444 http://127.0.0.1:30091")
        self.assertEqual((out["future"], out["url"]), (f"https://{NAME}:8443/", None))
        self.assertEqual(ts(relay=0)["cmd"], "sudo tailscale serve --bg --https=8443 http://127.0.0.1:30090")

    def test_the_offered_port_skips_what_is_in_use(self):
        # a Serve rule of something else on 8443, a program on 8444 (the relay's port then), a program on 9443
        self.assertEqual(ts(served=serve((8443, "http://127.0.0.1:9000")))["future"], f"https://{NAME}:9443/")
        self.assertEqual(ts(busy={8444})["future"], f"https://{NAME}:9443/")
        self.assertEqual(ts(relay=0, busy={8444})["future"], f"https://{NAME}:8443/")
        self.assertEqual(ts(busy={8443, 9444})["future"], f"https://{NAME}:10443/")
        # the three offers taken: the next free pair above them, a command to run as it is
        self.assertEqual(ts(busy={8443, 9443, 10443})["future"], f"https://{NAME}:10444/")
        self.assertEqual(ts(busy={8443, 9443, 10443, 10445})["future"], f"https://{NAME}:10446/")
        out = ts(busy=set(range(8443, 10601)))
        self.assertEqual((out["cmd"], out["future"], out["name"]), (None, None, NAME))

    def test_a_relay_served_alone_gets_the_cockpit_on_the_port_before(self):
        # the page looks for the relay on the port after its own (agent.js): the cockpit goes on the port before
        out = ts(served=serve((8444, "http://127.0.0.1:30091")))
        self.assertEqual(out["cmd"], "sudo tailscale serve --bg --https=8443 http://127.0.0.1:30090")
        self.assertEqual(ts(served=serve((9444, "http://127.0.0.1:30091")))["future"], f"https://{NAME}:9443/")
        self.assertEqual(ts(served=serve((444, "http://127.0.0.1:30091")))["future"], f"https://{NAME}/")
        # that port taken: the first free offer, with the relay's own rule on the port after it
        out = ts(served=serve((9444, "http://127.0.0.1:30091")), busy={9443})
        self.assertEqual(out["cmd"], "sudo tailscale serve --bg --https=8443 http://127.0.0.1:30090"
                                     " && sudo tailscale serve --bg --https=8444 http://127.0.0.1:30091")

    def test_without_magicdns_or_certificates(self):
        out = ts(status={"BackendState": "Running", "Self": {"DNSName": ""}})
        self.assertEqual((out["name"], out["https"], out["cmd"]), (None, False, None))
        # a node keeps its name with MagicDNS off: that name resolves nowhere, so no address is offered on it
        out = ts(status={"BackendState": "Running", "Self": {"DNSName": NAME + "."}, "CertDomains": [NAME],
                         "CurrentTailnet": {"MagicDNSEnabled": False}})
        self.assertEqual((out["name"], out["https"], out["cmd"]), (None, False, None))
        out = ts(status={**RUNNING, "CurrentTailnet": {"MagicDNSEnabled": True}})
        self.assertEqual((out["name"], out["https"]), (NAME, True))
        out = ts(status={"BackendState": "Running", "Self": {"DNSName": NAME + "."}})
        self.assertEqual((out["https"], out["future"]), (False, f"https://{NAME}:8443/"))

    def test_a_malformed_answer_is_an_empty_one(self):
        for served in ([], "x", {"Web": [], "TCP": None, "AllowFunnel": "y"}, {"Web": {"bad": {"Handlers": []}}},
                       {"Web": {f"{NAME}:x": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:30090"}}}}}):
            out = ts(served=served)
            self.assertEqual(out["url"], None, served)
            self.assertTrue(out["cmd"], served)

    def test_opencode_on_443_and_the_cockpit_on_8443(self):
        # a box that serves OpenCode's web page on 443 and the cockpit on 8443, nothing public, the relay not served
        status = {"BackendState": "Running", "Self": {"DNSName": "dgx-spark.tail0000.ts.net."},
                  "CertDomains": ["dgx-spark.tail0000.ts.net"]}
        served = {"TCP": {"443": {"HTTPS": True}, "8443": {"HTTPS": True}},
                  "Web": {"dgx-spark.tail0000.ts.net:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:4096"}}},
                          "dgx-spark.tail0000.ts.net:8443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:30090"}}}}}
        out = ts(status=status, served=served, busy={443, 8443, 30090, 30091})
        self.assertEqual(out["url"], "https://dgx-spark.tail0000.ts.net:8443/")
        self.assertEqual(out["relay_cmd"], "sudo tailscale serve --bg --https=8444 http://127.0.0.1:30091")


class Sync(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)

    def apps(self, content, base=None):
        conf = (base or self.home / ".config") / "NVIDIA" / "Sync" / "config"
        conf.mkdir(parents=True, exist_ok=True)
        (conf / "custom.json").write_text(content if isinstance(content, str) else json.dumps(content))

    def test_not_paired(self):
        self.assertEqual(reach.sync(30090, self.home, {}), {"paired": False, "app": None})

    def test_paired_with_or_without_the_cockpit_s_app(self):
        (self.home / ".config" / "NVIDIA" / "Sync").mkdir(parents=True)
        self.assertEqual(reach.sync(30090, self.home, {}), {"paired": True, "app": None})
        # the shape NVIDIA Sync writes: the port as a string, the URL with its path
        self.apps([{"id": "a", "port": "4096", "name": "OpenCode", "url": "http://127.0.0.1:4096/x", "autoOpen": True},
                   {"id": "b", "port": "30090", "name": "alzeo", "url": "http://localhost:30090/", "autoOpen": False}])
        self.assertEqual(reach.sync(30090, self.home, {}),
                         {"paired": True, "app": {"name": "alzeo", "open": False, "live": False, "shown": True}})
        self.apps([{"port": 30090, "name": "  Alzeo \n Live ", "url": "http://localhost:30090/live", "autoOpen": True,
                    "shown": False}])
        self.assertEqual(reach.sync(30090, self.home, {})["app"],
                         {"name": "Alzeo Live", "open": True, "live": True, "shown": False})
        self.assertEqual(reach.sync(30091, self.home, {})["app"], None)

    def test_sync_lands_on_live_only_when_it_opens_a_browser(self):
        # NVIDIA Sync opens the browser for an app only with "Auto open in browser" ticked (docs.nvidia.com/sync):
        # a path of live with it off opens nothing (code review of v1.79.0)
        for app, want in (({"url": "http://localhost:30090/live", "autoOpen": False}, (False, False)),
                          ({"url": "http://localhost:30090/", "autoOpen": True}, (True, False)),
                          ({"url": "http://localhost:30090/#live", "autoOpen": True}, (True, True)),
                          ({"url": "http://localhost:30090/live", "autoOpen": "true"}, (False, False))):
            self.apps([{"port": "30090", "name": "alzeo", **app}])
            got = reach.sync(30090, self.home, {})["app"]
            self.assertEqual((got["open"], got["live"]), want, app)

    def test_an_object_holding_the_list_is_read_the_same(self):
        self.apps({"custom_apps": [{"port": "30090", "name": "alzeo", "autoOpen": True}]})
        self.assertEqual(reach.sync(30090, self.home, {})["app"]["name"], "alzeo")
        self.apps({"other": [{"port": "30090", "name": "alzeo"}]})
        self.assertIsNone(reach.sync(30090, self.home, {})["app"])

    def test_a_broken_file_is_no_app(self):
        for content in ("{not json", {"port": "30090"}, ["30090"], [{"port": "30090", "name": ""}]):
            self.apps(content)
            app = reach.sync(30090, self.home, {})["app"]
            self.assertTrue(app is None or app == {"name": None, "open": False, "live": False, "shown": True}, content)

    def test_a_long_name_is_cut(self):
        self.apps([{"port": "30090", "name": "x" * 500}])
        self.assertEqual(len(reach.sync(30090, self.home, {})["app"]["name"]), 60)

    def test_xdg_config_home_first(self):
        other = self.home / "xdg"
        self.apps([{"port": "30090", "name": "elsewhere"}], base=other)
        self.assertEqual(reach.sync(30090, self.home, {"XDG_CONFIG_HOME": str(other)})["app"]["name"], "elsewhere")
        self.assertFalse(reach.sync(30090, self.home, {})["paired"])


class BoxAndConnection(unittest.TestCase):
    def test_a_capture_device_or_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            pcm = Path(tmp) / "pcm"
            pcm.write_text("00-03: HDMI 0 : HDMI 0 : playback 1\n")
            self.assertFalse(reach.box_mic(pcm))
            pcm.write_text("00-03: HDMI 0 : HDMI 0 : playback 1\n01-00: USB Audio : USB Audio : playback 1 : capture 1\n")
            self.assertTrue(reach.box_mic(pcm))
            # no pcm list at all: no sound device, so no microphone either
            self.assertFalse(reach.box_mic(Path(tmp) / "missing"))
            self.assertIsNone(reach.box_mic(Path(tmp)))           # a folder: unreadable as a list

    def test_how_the_connection_came(self):
        c = reach.connection
        self.assertEqual(c({"local": "100.101.102.103", "peer": "100.64.0.9"}), {"tailnet": True, "box": False, "proxied": False})
        self.assertEqual(c({"local": "192.168.1.20", "peer": "192.168.1.30"}), {"tailnet": False, "box": False, "proxied": False})
        self.assertEqual(c({"local": "192.168.1.20", "peer": "192.168.1.20"})["box"], True)
        self.assertEqual(c({"local": "127.0.1.1", "peer": "127.0.1.1"})["box"], True)
        # a proxy or a tunnel arrives on 127.0.0.1 and ::1 even without forwarding headers: nothing is said of it
        for addr in ("127.0.0.1", "::1"):
            self.assertEqual(c({"local": addr, "peer": addr})["box"], False, addr)
        # behind a proxy the address is the proxy's: nothing is said of who asks
        self.assertEqual(c({"local": "127.0.0.1", "peer": "127.0.0.1", "proxied": True}), {"tailnet": False, "box": False, "proxied": True})
        self.assertEqual(c(None), {"tailnet": False, "box": False, "proxied": False})


class Cache(unittest.TestCase):
    def setUp(self):
        reach._cache.clear()
        self.addCleanup(reach._cache.clear)

    def patched(self, tailscale):
        for name, value in (("tailscale", tailscale), ("sync", lambda *a: {"paired": False, "app": None}),
                            ("box_mic", lambda *a: False), ("listening_ports", lambda *a: set())):
            patch = mock.patch.object(reach, name, side_effect=value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_the_box_is_read_once_per_window_and_per_question(self):
        calls = []
        self.patched(lambda *a: calls.append(a) or {"installed": False})
        first = reach.reach(30090, 30091, {"local": "1.2.3.4", "peer": "100.64.0.1"})
        second = reach.reach(30090, 30091, {"local": "1.2.3.4", "peer": "1.2.3.4"})
        self.assertEqual(len(calls), 1)
        self.assertEqual((first["here"]["tailnet"], second["here"]["box"], first["port"], first["relay_port"]),
                         (True, True, 30090, 30091))
        reach.reach(30190, 30091, {})
        self.assertEqual(len(calls), 2)
        with mock.patch.object(reach.time, "monotonic", return_value=reach.time.monotonic() + reach.CACHE_S + 1):
            reach.reach(30190, 30091, {})
        self.assertEqual(len(calls), 3)

    def test_a_secure_page_reads_the_microphone_alone(self):
        calls = []
        self.patched(lambda *a: calls.append(a) or {"installed": True, "running": True})
        out = reach.reach(30090, 30091, {}, full=False)
        self.assertEqual((calls, out["tailscale"], out["sync"], out["box_mic"]),
                         ([], {"installed": None}, {"paired": False, "app": None}, False))
        self.assertEqual(reach.reach(30090, 30091, {})["tailscale"], {"installed": True, "running": True})

    def test_the_time_is_taken_after_a_slow_read(self):
        # read before the tools, the time made a slow read's answer stale at birth, read again at once (code review)
        clock = [1000.0]
        def slow(*a):
            clock[0] += reach.CACHE_S + 5
            return {"installed": False}
        self.patched(slow)
        with mock.patch.object(reach.time, "monotonic", side_effect=lambda: clock[0]):
            reach.reach(30090, 30091, {})
            reach.reach(30090, 30091, {})
        self.assertEqual(clock[0], 1000.0 + reach.CACHE_S + 5)

    def test_a_failing_read_is_an_empty_answer(self):
        self.patched(lambda *a: 1 / 0)
        out = reach.reach(30090, 30091, {"local": "a", "peer": "a"})
        self.assertEqual((out["tailscale"], out["sync"], out["box_mic"]),
                         ({"installed": None}, {"paired": False, "app": None}, None))
        self.assertTrue(out["here"]["box"])

    def test_a_secure_page_and_a_guide_keep_a_slot_each(self):
        calls = []
        self.patched(lambda *a: calls.append(a) or {"installed": True, "running": True})
        for _ in range(3):
            reach.reach(30090, 30091, {})
            reach.reach(30090, 30091, {}, full=False)
        self.assertEqual(len(calls), 1)

    def test_no_lock_is_held_while_the_tools_run(self):
        seen = []
        self.patched(lambda *a: seen.append(reach._lock.locked()) or {"installed": False})
        reach.reach(30090, 30091, {})
        self.assertEqual(seen, [False])


class PanelInfo(unittest.TestCase):
    def test_info_and_reach_carry_the_guide_s_facts(self):
        cp = mock.Mock(PORT=30090, AGENT_PORT=30091, DRY_RUN=False)
        live = object.__new__(panel.Live)
        live.cp = cp
        seen = []
        def fake(port, relay, here, full):
            seen.append((port, relay, here, full))
            return {"tailscale": {"installed": False}}
        with mock.patch.object(panel.live_reach, "reach", side_effect=fake), \
             mock.patch.object(panel.Live, "snapshot", return_value={"active": False}, create=True):
            info = live.dispatch({"op": "info"}, "owner", {"local": "a", "peer": "b"})
            self.assertEqual(info["reach"], {"tailscale": {"installed": False}})
            live.dispatch({"op": "info", "reach": True}, "owner")
            live.dispatch({"op": "info", "reach": "yes"}, "owner")
            self.assertEqual(live.dispatch({"op": "reach"}, "owner"), {"tailscale": {"installed": False}})
        # a page asks for the box's Tailscale and Sync only with reach true; the poll of an insecure page always does
        self.assertEqual(seen, [(30090, 30091, {"local": "a", "peer": "b"}, False), (30090, 30091, None, True),
                                (30090, 30091, None, False), (30090, 30091, None, True)])


if __name__ == "__main__":
    unittest.main()
