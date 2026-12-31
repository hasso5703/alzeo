"""Switch to the Live profile using the cockpit's own jobs and admission gate."""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import os
import re
import subprocess
import time
from pathlib import Path

import live_plan as plan
import spark_gate
import spark_lanes as lanes
from live_plan import PROFILE, TARGET, Refused, require


SAMPLE_DELAYS = ("room_unknown", "state_stale", "state_unknown", "job_busy")
LANE_DELAYS = SAMPLE_DELAYS + (
    "insufficient_room",
    "not_ready",
    "state_changed",
    "not_startable",
    "not_stopped",
    "not_installed",
)


def install_unit(cp):
    """First install on a 128 GB Spark whose optional Nano unit was omitted.

    Use the same fixed stage, destination and authorizations as a normal
    Nano Load. No new sudoers entries, no enable, no start, no client edits.
    """
    require(not cp.DRY_RUN, "dry")
    path = cp.MISTRAL_5_NANO_UNIT_PATH
    source = cp.CONFIG_DIR / (cp.MISTRAL_5_NANO_UNIT + ".switch-stage")
    require(
        path == Path("/etc/systemd/system/qwen38-mistral-5-nano.service")
        and source
        == Path.home() / ".config/qwen38/qwen38-mistral-5-nano.service.switch-stage",
        "install_unit",
    )
    require(cp.JOB_LOCK.acquire(blocking=False), "job_busy")
    try:
        require(
            not cp.install_running()
            and not os.path.lexists(path)
            and not cp.pending_present(cp.MISTRAL_5_NANO_UNIT),
            "state_changed",
        )
        args = [
            "bash",
            cp.REPO_DIR / "lanes/install-mistral-5-nano.sh",
            "--switch-stage",
            "--profile",
            *PROFILE,
        ]
        opts = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "timeout": 120,
        }
        subprocess.run(args, **opts, check=True)
        require(not source.is_symlink() and source.is_file(), "install_unit")
        content = source.read_bytes()
        settings = cp.nano_settings(content.decode())
        require(
            (settings.get("window"), settings.get("budget")) == PROFILE
            and not cp.install_running()
            and not os.path.lexists(path)
            and not cp.pending_present(cp.MISTRAL_5_NANO_UNIT),
            "state_changed",
        )
        subprocess.run(
            ["sudo", "-n", "install", "-m", "644", source, path], **opts, check=True
        )
        require(path.read_bytes() == content, "install_unit")
        subprocess.run(["sudo", "-n", "systemctl", "daemon-reload"], **opts, check=True)
        if source.read_bytes() == content:
            source.unlink()
    except (OSError, UnicodeError, subprocess.SubprocessError) as e:
        raise Refused("install_unit") from e
    finally:
        cp.JOB_LOCK.release()


@contextlib.contextmanager
def private_start(cp, unit):
    """Preserve any pending client selection until a regular engine start."""
    require(isinstance(unit, str) and Path(unit).name == unit, "unknown_unit")
    try:
        fd = os.open(
            cp.CONFIG_DIR / (".live-start-" + unit),
            os.O_RDONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
            0o600,
        )
    except OSError as exc:
        raise Refused("job_busy") from exc
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Refused("job_busy") from exc
        yield
    finally:
        os.close(fd)


def check_sides(cp):
    view = lanes._View(cp, None)
    for u in cp.lc.NANO_SEPARATE:
        side = view.engine(u)
        require(not side or side["state"] in ("stopped", "failed"), "side_busy")


def profile_receipt(record):
    window, budget = record["profile"]
    temporary = record["profiles"][1]
    return f"{temporary} {window} {budget}\n".encode()


def public_restore(record):
    if not record:
        return None
    if record.get("invalid"):
        return {"invalid": True, "token": record["token"]}
    result = {k: record[k] for k in ("lane", "profile", "changed", "token")}
    if record.get("review_run"):
        result["restarted"] = True
    return result


class Switch:
    def __init__(
        self, cp, stage, save, cancelled, *, clock=time.monotonic, sleep=time.sleep
    ):
        self.cp = cp
        self.nano = cp.MISTRAL_5_NANO_UNIT
        self.stage = stage
        self.save = save
        self.cancelled = cancelled
        self.clock = clock
        self.sleep = sleep
        self.sent = False

    def check(self):
        require(not self.cancelled(), "cancelled")
        require(not self.cp.install_running(), "installer_busy")

    def wait(self, fn, seconds, reason, *, transient=LANE_DELAYS):
        until = self.clock() + seconds
        while self.clock() < until:
            self.check()
            try:
                value = fn()
                if value:
                    return value
            except (Refused, lanes.Refused) as exc:
                # The unit and lifecycle samples can straddle two ticks. A
                # change confirmed by our own checks is not sampling lag.
                if isinstance(exc, Refused) and str(exc) == "state_changed":
                    raise
                if str(exc) not in transient:
                    raise
            self.sleep(1)
        raise Refused(reason)

    def action(self, name, params, *, observe=None):
        cp = self.cp
        self.check()
        require(not cp.DRY_RUN, "dry")
        status, result = cp.start_action(name, params, origin="live")
        require(
            status == 202 and result.get("job") and not result.get("dry_run"),
            "job_busy" if result.get("error") == "busy" else "blocked",
        )
        self.sent = True
        started = self.clock()
        waiting = name == "unit" and params.get("verb") in ("start", "stop")
        while True:
            # Even on cancellation let the accepted job settle before releasing
            # the proxy's stop reservation or permitting any subsequent action.
            with cp.JOBS_MUTEX:
                job = cp.JOBS.get(result["job"])
                state = job.status if job else None
            if state == "done":
                return
            if (
                state != "running"
                or self.clock() - started
                > (getattr(job, "timeout", None) or 3600) + 120
            ):
                if waiting:
                    self.wait_unit_job(params["unit"], params["verb"])
                raise Refused(
                    name + "_failed" if name != "unit" else params["verb"] + "_failed"
                )
            if observe is not None:
                # A failed receipt write is retried when the job settles.
                # Never release the private start lock in the meantime.
                with contextlib.suppress(OSError):
                    observe()
            self.sleep(0.3)

    def settled_state(self, unit):
        raw = self.cp.run(
            ["systemctl", "show", unit, "--all", "-p", "ActiveState,Job"], timeout=3
        )
        values = dict(row.split("=", 1) for row in raw.splitlines() if "=" in row)
        if getattr(raw, "ok", True) and "Job" in values and values.get("ActiveState"):
            return "pending" if values["Job"] else values["ActiveState"]
        return None

    def wait_unit_job(self, unit, verb):
        # A failed systemctl client can leave an accepted job in systemd.
        # Keep the gate or client lock while systemd settles. A broken D-Bus must not
        # reserve the whole cockpit and the proxy indefinitely.
        started = self.clock()
        deadline = started + 180
        while self.clock() < deadline:
            state = self.settled_state(unit)
            if state in ("inactive", "failed", "active"):
                return
            if state in ("pending", "activating", "deactivating", "reloading"):
                # Type=notify can still be loading. As long as systemd
                # confirms an active transition, allow the normal engine
                # startup window. Keep the shorter timeout for a lost bus.
                deadline = min(started + 3600, self.clock() + 180)
            self.sleep(2)
        raise Refused(verb + "_unknown")

    def stop(self, old, validate):
        cp = self.cp
        gate = spark_gate.Gate(cp)
        self.sent = False
        since = None
        transient = {
            "state_stale",
            "state_unknown",
            "counts_unknown",
            "counts_stale",
            "job_busy",
            "gate_busy",
            "room_unknown",
            "requests_busy",
        }
        while True:
            self.check()
            try:
                require(plan.snapshot(cp) == old, "state_changed")
                counts = plan.traffic(cp, old["unit"])
                self.stage("waiting", **counts)
                require(None not in counts.values(), "counts_unknown")
                if counts["requests"] or counts["proxy"]:
                    # Real work may take arbitrarily long. Waiting is cancellable.
                    since = None
                    self.sleep(1)
                    continue
                validate()
                require(gate.acquire(0), "gate_busy")
                try:
                    spec = lanes.resolve(cp, old["unit"], "unit.stop")
                    require(plan.snapshot(cp) == old, "state_changed")
                    require(gate.pin(0), "gate_busy")
                    self.stage("stopping")
                    self.action(**spec)
                    break
                finally:
                    gate.release()
            except (Refused, lanes.Refused) as exc:
                if self.sent or str(exc) not in transient:
                    raise
                now = self.clock()
                if str(exc) == "requests_busy" or since is None:
                    since = now
                elif now - since >= 20:
                    raise
            self.sleep(1)
        self.wait(lambda: lanes._View(cp, None).current is None, 120, "stop_failed")

    def reconcile(self, record):
        """Recognize only an exact staged profile or its exact rollback."""
        path = self.cp.MISTRAL_5_NANO_UNIT_PATH
        found = plan.stamp(path)
        if found == record["nano_stamp"]:
            return
        files = record.get("profiles")
        require(found and files, "state_changed")
        value = hashlib.sha256(path.read_bytes()).hexdigest()
        require(value in files and plan.stamp(path) == found, "state_changed")
        record.update(changed=value == files[1], nano_stamp=found)
        self.save(record)

    def set_profile(self, record, selected):
        window, budget = selected
        self.stage("profile")
        require(
            plan.stamp(self.cp.MISTRAL_5_NANO_UNIT_PATH) == record["nano_stamp"],
            "state_changed",
        )
        try:
            self.action(
                "switch",
                {
                    "target": TARGET,
                    "nano_window": window,
                    "nano_budget": budget,
                    "nano_boot": "keep",
                },
            )
        finally:
            # systemd may have installed the new unit even if the command failed.
            self.reconcile(record)
        require(plan.profile(self.cp) == tuple(selected), "profile_changed")

    def start(self, unit, validate, record=None):
        cp = self.cp
        self.stage("starting")

        def ready_to_start():
            require(not lanes._View(cp, None).current, "state_changed")
            return lanes.resolve(cp, unit, "unit.start")

        # A profile change reaches the unit file before the next engine
        # sample. Retry Nano's full preflight until they agree. A real edit
        # still has to pass the saved profile and file checks below.
        retry = LANE_DELAYS + ("target_changed",) if unit == self.nano else LANE_DELAYS
        spec = self.wait(ready_to_start, 90, "not_startable", transient=retry)
        validate()

        def running():
            view = lanes._View(cp, None)
            require(view.current in (None, unit), "state_changed")
            if view.states.get(unit) in ("stopped", "failed"):
                # The sample can belong to the previous run, even while
                # systemd is already starting a replacement. Keep the client
                # lock until the manager confirms a terminal state.
                require(
                    self.settled_state(unit) not in ("inactive", "failed"),
                    "start_failed",
                )
            return view.activation(unit)

        with private_start(cp, unit):
            previous = None
            if record is not None:
                # The empty string is a valid baseline for an idle service.
                # A missing answer is not. Otherwise a delayed sample from
                # before systemd started the job could be saved as our run.
                def baseline():
                    old = cp.unit_invocation(unit)
                    if old is not None:
                        return (old,)

                (previous,) = self.wait(baseline, 30, "state_unknown")

            def remember_start():
                # Type=notify can take minutes to become ready. Record the
                # first new invocation while the job is running, so a cockpit
                # restart doesn't lose it or adopt a later automatic restart.
                if record is None or record.get("invocation"):
                    return
                run = cp.unit_invocation(unit) or ""
                if (
                    run != previous
                    and re.fullmatch("[a-f0-9]{32}", run)
                    and run != "0" * 32
                ):
                    self.save({**record, "invocation": run})
                    record["invocation"] = run

            self.sent = False
            try:
                self.action(
                    **spec, observe=remember_start if record is not None else None
                )
            finally:
                # The command can time out while the engine continues loading.
                if self.sent:
                    remember_start()
            self.stage("engine")
            activation = self.wait(running, 3600, "engine_timeout")
            if record and record.get("invocation"):
                require(record["invocation"] == activation[2], "state_changed")
            return activation

    def prepare(self, old, public):
        cp = self.cp
        if not public["nano"]["install"]:
            return old
        require(not public["loaded"], "nano_repair")
        require(public["nano"]["fits"] is True, "disk")
        require(plan.snapshot(cp) == old, "state_changed")
        if not old["nano_stamp"]:
            self.stage("unit")
            install_unit(cp)
            changed = plan.snapshot(cp)
            require(
                all(
                    old[k] == changed[k]
                    for k in old
                    if k not in ("nano_stamp", "profile")
                )
                and changed["profile"] == PROFILE,
                "state_changed",
            )
            old = changed
        if public["nano"]["build"]:
            # The current lane is still running. Do not count RAM it might free later.
            require(
                plan.memory(cp, loaded=True)["available"] >= plan.build_reserve(cp),
                "build_memory",
            )
            self.stage("prepare")
            self.action("prepare", {"target": TARGET})
        require(plan.snapshot(cp) == old, "state_changed")
        self.stage("fetch")
        self.action("fetch", {"target": TARGET})
        require(plan.snapshot(cp) == old, "state_changed")
        return old

    def use(self, old, public):
        cp = self.cp
        if public["loaded"]:
            require(plan.snapshot(cp) == old, "state_changed")
            return plan.engine(cp)

        def can_change():
            check_sides(cp)
            require(
                not set(plan.guards(cp)).difference(public["warnings"]), "protections"
            )
            plan.require_room(plan.memory(cp, loaded=False, replacing=old["unit"]))
            require(not cp.pending_present(self.nano), "pending_update")
            return True

        self.wait(can_change, 20, "room_unknown")
        require(plan.snapshot(cp) == old, "state_changed")
        require(cp.lane_startable(TARGET) is True, "not_startable")
        require(old["profile"], "unknown_profile")
        record = {
            "old_activation": old["activation"],
            "profiles": plan.profile_files(cp, old["profile"]),
            "lane": old["lane"],
            "unit": old["unit"],
            "profile": old["profile"],
            "old_stamp": old["old_stamp"],
            "nano_stamp": old["nano_stamp"],
            "off": old["off"],
            "activation": None,
            "changed": False,
        }
        # No destructive step is taken until recovery is durable.
        self.save(record)
        self.sent = False
        try:
            if old["unit"]:
                self.stop(old, can_change)
        except Exception:
            if not self.sent:
                self.save(None)
            raise
        require(
            plan.stamp(cp.MISTRAL_5_NANO_UNIT_PATH) == old["nano_stamp"],
            "state_changed",
        )
        if old["profile"] != PROFILE:
            # Memory credited to the previous engine may have been taken
            # by another app as it stopped. Verify the actual room before
            # touching the unit file, then again at the actual start.
            self.wait(lambda: plan.memory(cp, loaded=False)["fits"], 30, "memory")
            self.set_profile(record, PROFILE)

        def validate():
            check_sides(cp)
            require(
                plan.profile(cp) == PROFILE
                and plan.stamp(cp.MISTRAL_5_NANO_UNIT_PATH) == record["nano_stamp"],
                "profile_changed",
            )
            require(
                not set(plan.guards(cp)).difference(public["warnings"]), "protections"
            )
            # A stopped container can take a few ticks to release its allocations.
            self.wait(lambda: plan.memory(cp, loaded=False)["fits"], 30, "memory")

        activation = self.start(self.nano, validate, record)
        record["activation"] = activation
        self.save(record)
        return plan.engine(cp)

    def restore(self, record):
        cp = self.cp
        unit = record["unit"]
        self.reconcile(record)

        def unchanged():
            require(not unit or unit in lanes.text_units(cp), "state_changed")
            if record.get("profiles"):
                # An explicit regular switch consumes the receipt, even if it
                # picks exactly the same window and leaves the unit untouched.
                receipt = cp.CONFIG_DIR / ".live-profile"
                require(
                    receipt.is_file()
                    and not receipt.is_symlink()
                    and receipt.read_bytes() == profile_receipt(record),
                    "state_changed",
                )
            # Restore uses private starts. A change to the ordinary OpenCode
            # installation needs no rollback and does not invalidate this one.
            require(
                plan.stamp(cp.MISTRAL_5_NANO_UNIT_PATH) == record["nano_stamp"],
                "state_changed",
            )
            if unit and unit != self.nano:
                require(
                    plan.lane_stamp(cp, unit) == record["old_stamp"], "state_changed"
                )
                require(not cp.pending_present(unit), "pending_update")
                require(cp.lane_startable(record["lane"]) is True, "not_startable")

        unchanged()
        current = self.wait(lambda: plan.snapshot(cp), 3600, "engine_timeout")
        active = current["activation"]
        known = active and (
            active == record["activation"]
            or (record.get("invocation") and active[2] == record["invocation"])
        )
        # A file-only rollback cannot change an already running Live engine.
        # A reviewed restart is also a known temporary run, even if the
        # original unit was put back while the operator was confirming.
        reviewed = active and active == record.get("review_run")
        temporary = (known or reviewed) and record.get("profiles")
        if (
            unit
            and current["unit"] == unit
            and (unit != self.nano or not (record["changed"] or temporary))
        ):
            # The previous lane is already back, possibly via reboot or after
            # an interrupted restore. Do not send it another stop or start.
            # --nano-unit can restore the inactive unit without switching
            # clients, enabling it at boot or touching the serving engine.
            unchanged()
            if record["changed"]:
                self.set_profile(record, record["profile"])
            self.save(None)
            return
        if current["unit"]:
            require(current["unit"] == self.nano, "state_changed")
            if not known and not reviewed:
                # The box or Nano restarted. Only propose stopping a replacement
                # of a profile we wrote. Save rotates the consent token. Nothing
                # stops until the operator explicitly confirms this exact run.
                require(record["changed"] and record.get("profiles"), "state_changed")
                unchanged()
                self.save({**record, "review_run": active})
                raise Refused("nano_restarted")

            def can_restore():
                unchanged()
                if unit == self.nano:
                    check_sides(cp)
                    require(not cp.pending_present(unit), "pending_update")
                    require(cp.lane_startable(TARGET) is True, "not_startable")
                    plan.require_room(
                        plan.memory(
                            cp,
                            loaded=False,
                            replacing=self.nano,
                            profile_key=record["profile"],
                            audio=False,
                        )
                    )
                elif unit:
                    lanes.preflight(cp, unit, replacing=self.nano)
                return True

            # The proxy may serve requests for a long time. Check before
            # waiting and again after the last request drains.
            self.wait(
                can_restore,
                20,
                "room_unknown",
                transient=SAMPLE_DELAYS,
            )
            self.stop(current, can_restore)
            record.pop("review_run", None)
            record.update(activation=None, invocation=None)
            self.save(record)
        unchanged()
        # A different lane can serve while the inactive Nano file is being
        # restored. If that write fails, retry it without another restart.
        if unit and unit != self.nano:
            self.start(unit, unchanged)
        if record["changed"]:
            self.set_profile(record, record["profile"])
        if unit == self.nano:
            self.start(unit, unchanged)
        self.save(None)
