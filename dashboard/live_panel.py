"""Lazy, local cockpit adapter for the optional Alzeo Live tab.

The cockpit uses only the standard library. Audio dependencies and the user's
OpenCode conversation live in separate processes, loaded on explicit request.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import pwd
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import live_lanes
import live_reach
import live_plan as plan
import live_transport
import spark_lanes as lanes
from live_history import History
from live_plan import Refused, require

VOICES = (
    "ff_siwis",
    "af_heart",
    "am_michael",
    "bf_emma",
    "bm_george",
    "ef_dora",
    "em_alex",
    "if_sara",
    "im_nicola",
    "pf_dora",
    "pm_alex",
    "hf_alpha",
    "hm_omega",
)


def project_path(value):
    """Only folders explicitly chosen under this user's home. No shell expansion."""
    require(
        isinstance(value, str)
        and len(value) <= 4096
        and not any(ord(ch) < 32 for ch in value),
        "project",
    )
    if not value:
        return ""
    home = Path.home().resolve()
    value = value.removeprefix("~/")
    try:
        path = (home / value).resolve(strict=True)
        require(
            home in path.parents
            and path.is_dir()
            and path.stat().st_uid == os.getuid(),
            "project",
        )
        return str(path)
    except (OSError, RuntimeError) as e:
        raise Refused("project") from e


# A lane switch, from stopping the lane that served to Nano's start: cancelled in its middle, the box would serve
# nothing until a restore (its own owner may not cancel there either). Live's own start-up after it may be ended.
SWITCHING = ("stopping", "profile", "starting", "engine", "unit", "prepare", "fetch")


def session_id(cp, headers):
    for value in cp.ar.cookie_values(headers.get("Cookie"), "cockpit"):
        if cp.cookie_authed("cockpit=" + value):
            return plan.digest(value)
    return None


def error_code(exc):
    if isinstance(exc, (Refused, lanes.Refused)) and re.fullmatch(
        "[a-z_0-9]{2,45}", str(exc)
    ):
        return str(exc)
    return "unavailable"


def _sync_folder(folder):
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _replace(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        try:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, path)
            _sync_folder(path.parent)
        finally:
            Path(f.name).unlink(missing_ok=True)


def _lease(cp):
    # Installers and switches share this lock. The directory has a
    # different, short-lived lock for writes to the unit files.
    lease = os.open(
        cp.CONFIG_DIR / ".live.lock",
        os.O_CREAT | os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
        0o600,
    )
    try:
        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        os.close(lease)
        raise Refused("installer_busy") from exc
    return lease


class Live:
    def __init__(self, cp):
        self.cp = cp
        self.home = plan.home_dir()
        self.lock = threading.RLock()
        self.planning = threading.Lock()
        self.stop_requested = threading.Event()
        # another signed-in browser ended this session (its own tab lost, or another device): the supervisor is stopped
        # even once ready, when a cancel no longer applies
        self.end_requested = threading.Event()
        self.since = None
        self.active = False
        self.owner = self.sid = self.voice = self.path = None
        self.stage = {"stage": "idle"}
        self.record = None
        self.saved = self.home / "previous.json"
        self.read_restore()

    def read_restore(self):
        try:
            data = json.loads(self.saved.read_bytes())
            unit = data["unit"]
            require(
                unit is None
                or (type(unit) is str and lanes._lanes(self.cp)[unit] == data["lane"]),
                "invalid",
            )
            if unit is None:
                require(data["lane"] is None, "invalid")
            profile = data["profile"]
            require(
                type(data["changed"]) is bool
                and type(profile) is list
                and len(profile) == 2
                and profile[1] in self.cp._NANO_OPTIONS[profile[0]]["memory"],
                "invalid",
            )
            for key in ("token", "nano_stamp", "old_stamp", "off"):
                if key == "token" or data[key] is not None:
                    require(re.fullmatch(r"[a-f0-9]{32,64}", data[key]), "invalid")
            for name in ("activation", "old_activation", "review_run"):
                if data.get(name) is not None:
                    require(
                        isinstance(data[name], list) and len(data[name]) == 3, "invalid"
                    )
                    data[name] = tuple(data[name])
            if data.get("profiles") is not None:
                hashes = data["profiles"]
                require(
                    isinstance(hashes, list)
                    and len(hashes) == 2
                    and all(re.fullmatch(r"[a-f0-9]{64}", v) for v in hashes),
                    "invalid",
                )
            if data.get("invocation") is not None:
                require(re.fullmatch(r"[a-f0-9]{32}", data["invocation"]), "invalid")
            self.record = data
        except FileNotFoundError:
            # A crash can leave a receipt just before creating or just after
            # dismissing previous.json. Do not disturb an active writer.
            marker = self.cp.CONFIG_DIR / ".live-profile"
            if marker.is_file():
                with contextlib.suppress(Refused, OSError):
                    lease = _lease(self.cp)
                    try:
                        if not os.path.lexists(self.saved):
                            marker.unlink(missing_ok=True)
                    finally:
                        os.close(lease)
            return
        except (OSError, TypeError, KeyError, ValueError):
            # Preserve the last known setup even after an interrupted upgrade
            # or a renamed lane. Never overwrite an unreadable recovery file.
            self.record = {"invalid": True, "token": secrets.token_hex(16)}

    def save(self, data):
        with self.lock:
            marker = self.cp.CONFIG_DIR / ".live-profile"
            if data is None:
                self.saved.unlink(missing_ok=True)
                if self.home.is_dir():
                    _sync_folder(self.saved.parent)
                marker.unlink(missing_ok=True)
                self.record = None
                return
            next_record = {**data, "token": secrets.token_hex(16)}
            self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
            initial = self.record is None and data.get("profiles")
            if initial:
                # The boot hook cannot rely on the cockpit being alive or use
                # its private storage. This receipt is inert until the exact
                # temporary unit is in place. Never include a session token.
                _replace(marker, live_lanes.profile_receipt(data))
            try:
                # The client receipt can be inert on its own. A recovery
                # record must never outlive a failed initial receipt write.
                _replace(self.saved, json.dumps(next_record).encode())
            except OSError:
                if initial and not os.path.lexists(self.saved):
                    marker.unlink(missing_ok=True)
                raise
            self.record = next_record

    def mark(self, stage, **details):
        with self.lock:
            self.stage = {"stage": stage, **details}

    def blocks(self, action, params):
        if not self.active:
            return False
        if action == "box_setting":
            return params.get("set") not in ("memory-guard on", "anti-freeze on")
        return action not in ("diag_bundle", "gpu_clock")

    def snapshot(self, owner):
        # one lock for who owns it and what is said: another browser claiming Live in between was shown its session
        # (CodeRabbit review of v1.79.0)
        with self.lock:
            if self.active and owner != self.owner:
                # what another browser may know of a session it cannot join: since when, whether its own browser is
                # still there and OpenCode still working (a lost tab waits CHANNEL grace, 180 s, after the work ends)
                other = {"stage": "in_use", "active": True, "since": int(self.since or 0),
                         "started": int((self.since or 0) * 1000)}
                path = self.path if self.stage.get("stage") == "ready" else None
            else:
                other = None
                result = {
                    **self.stage,
                    "active": self.active,
                    "restore": live_lanes.public_restore(self.record)
                    if not self.active
                    else None,
                }
                if self.active:
                    result.update(session=self.sid, voice=self.voice)
                path = self.path
        if other is not None:
            if path:
                with contextlib.suppress(OSError, Refused, ValueError):
                    room = live_transport.call(path, "status")
                    other.update(away=not room.get("attached"), busy=bool(room.get("busy")))
            return other
        if path and result["stage"] == "ready":
            with contextlib.suppress(OSError, Refused, ValueError):
                result["room"] = live_transport.call(path, "status")
        return result

    def claim(self, data, owner):
        cp = self.cp
        require(not cp.DRY_RUN, "dry")
        op = data["op"]
        if op == "start":
            require(data.get("voice") in VOICES, "voice")
            data["project"] = project_path(data.get("project", ""))
        require(cp.JOB_LOCK.acquire(blocking=False), "job_busy")
        try:
            with self.lock:
                require(not self.active, "in_use")
                if op == "restore":
                    require(
                        self.record and self.record["token"] == data.get("token"),
                        "state_changed",
                    )
                    require(not self.record.get("invalid"), "review_restore")
                    if self.record.get("review_run"):
                        require(data.get("stopRestarted") is True, "nano_restarted")
                self.owner = owner
                sid = self.sid = secrets.token_hex(16)
                self.voice = data.get("voice") if op == "start" else None
                self.stop_requested.clear()
                self.end_requested.clear()
                self.since = time.time()
                self.mark("checking")
                self.active = True
                worker = threading.Thread(
                    target=self.run, args=(data,), daemon=True, name="alzeo-live"
                )
        finally:
            cp.JOB_LOCK.release()
        try:
            worker.start()
        except RuntimeError:
            with self.lock:
                self.active = False
                self.mark("failed", reason="unavailable")
            raise
        return {"session": sid}

    def install(self):
        self.mark("install")
        # This child owns only the optional user-space audio build. It never
        # controls a lane. Cancelling it also stops its downloads and compilers.
        with subprocess.Popen(
            plan.command(self.cp, self.home, "prepare"),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            errors="replace",
            start_new_session=True,
            env={
                **os.environ,
                "ALZEO_LIVE_BUILD_MIB": str(plan.build_reserve(self.cp)),
            },
        ) as proc:
            reason = "install_failed"

            def progress():
                nonlocal reason
                for line in proc.stdout:
                    with contextlib.suppress(ValueError, KeyError, TypeError):
                        data = json.loads(line)
                        if not isinstance(data, dict):
                            continue
                        text = data.get("step")
                        if isinstance(text, str) and re.fullmatch(
                            r"[a-zA-Z0-9 ._+/()-]{1,110}", text
                        ):
                            self.mark("install", step=text)
                        if (
                            data.get("error")
                            == "Live build needs more available memory"
                        ):
                            reason = "build_memory"

            reader = threading.Thread(target=progress, daemon=True)
            reader.start()
            while True:
                try:
                    code = proc.wait(timeout=0.4)
                    break
                except subprocess.TimeoutExpired:
                    if not self.stop_requested.is_set():
                        continue
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(proc.pid, signal.SIGTERM)
                    try:
                        code = proc.wait(timeout=8)
                    except subprocess.TimeoutExpired:
                        with contextlib.suppress(ProcessLookupError):
                            os.killpg(proc.pid, signal.SIGKILL)
                        code = proc.wait()
                    break
            reader.join()
            require(not self.stop_requested.is_set(), "cancelled")
            require(code == 0, reason)
        require(plan.installation(self.cp, self.home)["ready"], "install_failed")

    def run(self, data):
        cp = self.cp
        final = "finished"
        detail = {}
        lease = None
        try:
            lease = _lease(cp)
            flow = live_lanes.Switch(
                cp, self.mark, self.save, self.stop_requested.is_set
            )
            if data["op"] == "restore":
                with self.lock:
                    restore = dict(self.record)
                flow.restore(restore)
                final = "restored"
                return
            old, public = plan.make(cp, self.home)
            sound = public["audio"]
            require(public["consent"] == data.get("consent"), "state_changed")
            require(
                not self.record
                or (not self.record.get("invalid") and public["loaded"]),
                "review_restore",
            )
            require(
                not public["off"] or data.get("allowOpenCode") is True, "opencode_off"
            )
            require(
                not public["warnings"] or data.get("allowWarnings") is True,
                "protections",
            )
            require(public["loaded"] or data.get("switch") is True, "review_switch")
            require(not sound["missing"], "dependencies")
            plan.require_room(public["memory"])
            require(
                not public["nano"]["install"] or public["nano"]["fits"] is True, "disk"
            )
            require(
                sound["ready"]
                and not public["nano"]["install"]
                or data.get("install") is True,
                "review_install",
            )
            if not sound["ready"]:
                require(sound["free"] >= sound["required"], "disk")
                self.install()
            flow.check()
            require(plan.snapshot(cp) == old, "state_changed")
            if public["nano"]["install"]:
                latest = plan.disk(cp)
                require(
                    latest["fits"] is True
                    and latest["weights"] <= public["nano"]["weights"]
                    and latest["build"] <= public["nano"]["build"],
                    "disk",
                )
                old = flow.prepare(old, public)
            activation = flow.use(old, public)
            flow.check()
            require(
                not set(plan.guards(cp)).difference(public["warnings"]), "protections"
            )
            require(plan.memory(cp, loaded=True)["fits"], "memory")
            self.serve(activation, data["project"])
        except Exception as e:  # noqa: BLE001 (always release the session on worker errors)
            reason = error_code(e)
            if reason == "cancelled":
                final = "cancelled"
            else:
                final = "failed"
                detail = {"reason": reason}
        finally:
            if lease is not None:
                os.close(lease)
            with self.lock:
                self.path = None
                self.owner = None
                self.active = False
                self.mark(final, **detail)

    def serve(self, activation, project):
        cp = self.cp
        proxy = plan.port(cp)
        env = {
            **os.environ,
            "ALZEO_LIVE_HOME": str(self.home),
            "ALZEO_LIVE_PARENT": str(os.getpid()),
            "ALZEO_LIVE_CONFIG": str(cp.CONFIG_DIR),
            "ALZEO_LIVE_PROXY_PORT": str(proxy.port),
            "ALZEO_LIVE_PROXY_SCHEME": proxy.scheme,
            "ALZEO_LIVE_PROXY_PIN": plan.local_certificate(cp, proxy),
            "ALZEO_LIVE_PROXY_HOST": "::1" if proxy.hostname == "::1" else "127.0.0.1",
            "ALZEO_LIVE_VOICE": self.voice,
            "ALZEO_LIVE_PROJECT": project,
        }
        self.mark("integrity")
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="alzeo-live-") as tmp:
            folder = Path(tmp)
            env["ALZEO_LIVE_RUN"] = tmp
            phase = folder / "phase.json"
            command = [sys.executable, "-IBu", str(plan.ROOT / "supervisor.py")]
            require(
                lanes._View(cp, None).activation(cp.MISTRAL_5_NANO_UNIT) == activation,
                "state_changed",
            )
            with subprocess.Popen(
                command,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ) as proc:
                last = None
                try:
                    while True:
                        ended = proc.poll() is not None
                        if phase.is_file():
                            current = json.loads(phase.read_bytes())
                            stage = current["stage"]
                            if current != last:
                                with self.lock:
                                    if stage == "ready":
                                        self.path = folder / "stream.sock"
                                    self.mark(stage, devices=current.get("devices", {}))
                                last = current
                        else:
                            stage = "integrity"
                        if ended:
                            break
                        if (self.stop_requested.is_set() and self.path is None) or self.end_requested.is_set():
                            raise Refused("cancelled")
                        time.sleep(0.35)
                finally:
                    if proc.poll() is None:
                        proc.terminate()
                require(
                    proc.returncode == 0 and stage == "finished",
                    stage.removeprefix("failed_")
                    if stage.startswith("failed_")
                    else "unavailable",
                )

    def reach(self, here, full=True):
        """What the guide of a browser that may not use its microphone here needs (live_reach); a page that is already a
        secure context asks for the microphone of the box alone (full false)."""
        return live_reach.reach(self.cp.PORT, max(int(getattr(self.cp, "AGENT_PORT", 0) or 0), 0), here, full)

    def dispatch(self, data, owner, here=None, session=None):
        op = data.get("op")
        if op == "info":
            return {
                "account": pwd.getpwuid(os.getuid()).pw_name,
                "port": self.cp.PORT,
                "voices": list(VOICES),
                "status": self.snapshot(owner),
                "reach": self.reach(here, data.get("reach") is True),
            }
        if op == "reach":
            return self.reach(here)
        if op == "status":
            return self.snapshot(owner)
        if op == "plan":
            require(not self.active, "in_use")
            require(self.planning.acquire(blocking=False), "job_busy")
            try:
                return plan.make(self.cp, self.home)[1]
            finally:
                self.planning.release()
        if op in ("start", "restore"):
            return self.claim(data, owner)
        if op == "dismiss":
            with self.lock:
                require(
                    not self.active
                    and self.record
                    and self.record["token"] == data.get("token"),
                    "state_changed",
                )
                self.save(None)
                self.mark("idle")
            return {"ok": True}
        if op == "signin_code":
            # for the address the guide opens next (HTTPS, or localhost): the page is signed in and sent its CSRF token;
            # the session the code signs in is this one's kind, and ends with it
            code = self.cp.draw_code(session() if callable(session) else None)
            require(code, "unavailable")
            return {"code": code, "ttl": int(self.cp.CODE_TTL_S)}
        if op == "spend_code":
            # a browser already signed in will not use the code its link carried: spent at once, nothing signed in
            require(isinstance(data.get("code"), str), "bad_request")
            require(self.cp.spend_code(data["code"]) is not None, "unavailable")  # the page tries again
            return {"ok": True}
        if op == "end_other":
            # a signed-in browser ends a session it does not own (its own tab lost, or another device): every session
            # of the cockpit has the same rights, and the page asks first. Only the session it was shown (its start,
            # since: one that started during the 10 s question is no one's to end), and never in the middle of a lane
            # switch, where its own owner may not cancel either (code review of v1.79.0)
            with self.lock:
                require(self.active and self.owner and owner != self.owner, "changed")
                require(data.get("started") == int((self.since or 0) * 1000), "changed")
                require(self.stage["stage"] not in SWITCHING, "working")
                self.stop_requested.set()
                self.end_requested.set()
            with contextlib.suppress(Exception):
                self.cp.audit({"kind": "live_end_other"})
            return {"ok": True}
        if op in ("history", "detail", "erase"):
            db = History(self.home)
            if op == "history":
                return db.list(data.get("offset", 0))
            if op == "detail":
                try:
                    return db.page(data.get("id"), data.get("after", 0))
                except FileNotFoundError:
                    if os.path.lexists(db.path):
                        raise
                    return {"entries": [], "next": None}
            with self.lock:
                require(not self.active, "in_use")
                return db.forget(data.get("id"))
        require(op in ("end", "leave", "interrupt", "cancel"), "bad_request")
        with self.lock:
            require(
                self.active and owner == self.owner and data.get("session") == self.sid,
                "changed",
            )
            if op == "cancel":
                require(
                    not self.path
                    and self.stage["stage"] in ("checking", "waiting", "install"),
                    "working",
                )
                self.stop_requested.set()
                return {"ok": True}
            path = self.path
            require(path and op in ("leave", "end", "interrupt"), "bad_request")
        return live_transport.call(path, op)

    def handle(self, handler, data=None):
        cp = self.cp
        try:
            owner = session_id(cp, handler.headers)
            require(owner and not handler.from_another_site(), "origin")
            if data is not None:
                here = getattr(handler, "here", None)
                return handler.send_json(
                    self.dispatch(
                        data,
                        owner,
                        (here() or {}).get("data") if callable(here) else None,
                        lambda: cp.session_of(handler.headers.get("Cookie")),
                    )
                )
            with self.lock:
                require(self.active and self.owner == owner and self.path, "not_ready")
                sid = self.sid
                path = self.path
            if handler.path == "/api/live/greeting":
                return handler.send_bytes(
                    live_transport.call(path, "greeting"), "audio/wav"
                )
            require(handler.path == "/api/live/stream", "bad_request")

            def alive():
                return (
                    self.active
                    and self.sid == sid
                    and self.owner == owner
                    and session_id(cp, handler.headers) == owner
                )

            return live_transport.stream(cp, handler, path, sid, alive)
        except (Refused, lanes.Refused) as exc:
            code = error_code(exc)
            return handler.send_json({"error": code}, 403 if code == "origin" else 409)
        except (ValueError, TypeError):
            return handler.send_json({"error": "bad_request"}, 400)
        except Exception:  # noqa: BLE001 (never echo worker errors)
            return handler.send_json({"error": "unavailable"}, 503)
