"""Opt-in Labgrid control using the farm's existing lg-hold and native queue.
No target commands except explicitly configured, ownership-gated workspace actions.
"""
import getpass
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time

import core
import workspace_actions as wa

LEASE_TTL = 45
LOCK = threading.RLock()
SESSIONS = {}
MAX_SECONDS = 3600
CLI_TIMEOUT = 12


def _settings(config, workspace_id, place):
    wa._id(place)
    workspace = wa._entry(config, workspace_id)
    spec = workspace["bench_farm"]
    if place not in spec["places"]:
        raise PermissionError("Place is not locally approved")
    paths = {}
    for key in ("client", "hold", "python"):
        p = Path(spec[key]).expanduser()
        if not p.is_absolute() or not p.is_file():
            raise ValueError("Invalid local bench tool path")
        paths[key] = str(p)
    if not Path(paths["hold"]).with_name("lgplace.py").is_file():
        raise ValueError("Missing farm lgplace.py")
    coord = spec["coordinator"]
    if not isinstance(coord, str) or not re.fullmatch(r"[A-Za-z0-9.-]+:[0-9]{1,5}", coord):
        raise ValueError("Invalid configured coordinator")
    return dict(paths, coordinator=coord)


def _env(settings, user=None, host=None, token=None):
    env = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "SSH_AUTH_SOCK") if k in os.environ}
    env.update(PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
               LG_COORDINATOR=settings["coordinator"], LG_CLIENT=settings["client"])
    if user is not None:
        env.update(LG_USERNAME=user, LG_HOSTNAME=host)
    if token:
        env.update(LG_TOKEN=token, LG_RESERVATION=token)
    return env


def _cli(settings, *args, session=None, timeout=CLI_TIMEOUT, waiting=False):
    env = _env(settings, session.user, session.host, session.token) if session else _env(settings)
    try:
        result = subprocess.run([settings["client"], "-x", settings["coordinator"], *args],
                                env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        if waiting:
            return ""
        raise RuntimeError("Labgrid request timed out; state unknown") from None
    if result.returncode:
        # Do not return reservation tokens or other raw CLI output in errors.
        raise RuntimeError("Labgrid command refused or failed; inspect live status")
    if len(result.stdout) > 65536:
        raise RuntimeError("Labgrid response exceeds limit")
    return result.stdout


def _parse_reservation_export(raw):
    """Parse documented --shell output as data, never execute it."""
    values = {}
    for line in raw.splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"export (LG_TOKEN|LG_RESERVATION)=([A-Z0-9]{10})", line.strip())
        if not match or match.group(1) in values:
            raise RuntimeError("Unknown reservation token; reservation will expire")
        values[match.group(1)] = match.group(2)
    if not values or len(set(values.values())) != 1:
        raise RuntimeError("Unknown reservation token; reservation will expire")
    return next(iter(values.values()))


def _parse_place(place, raw):
    lines = raw.splitlines()
    if not lines or lines[0] != f"Place '{place}':":
        raise RuntimeError("Unexpected place response")
    head = raw.split("Matching resource", 1)[0]
    fields = dict(re.findall(r"(?m)^  ([a-z ]+):[ \t]*(.*)$", head))
    if "acquired" not in fields:
        raise RuntimeError("Missing acquired state")
    tags = {}
    for item in fields.get("tags", "").split(", "):
        k, sep, value = item.partition("=")
        if sep:
            tags[k] = value
    holder = fields["acquired"].strip()
    if not holder or (holder != "None" and "/" not in holder):
        raise RuntimeError("Malformed holder")
    return {"holder": None if holder == "None" else holder, "tags": tags,
            "reservation": fields.get("reservation"), "comment": fields.get("comment", "")}


def _show(settings, place):
    return _parse_place(place, _cli(settings, "-p", place, "show"))


def _reservations(settings):
    # Never expose other clients' reservation tokens.
    raw = _cli(settings, "reservations")
    result = []
    for match in re.finditer(r"(?ms)^Reservation '([A-Z0-9]+)':\n(.*?)(?=^Reservation '|\Z)", raw):
        token, body = match.groups()
        fields = dict(re.findall(r"(?m)^  ([a-z]+):[ \t]*(.*)$", body))
        alloc = re.search(r"(?m)^    main: (.+)$", body.split("allocations:", 1)[-1]) if "allocations:" in body else None
        if not fields.get("owner") or not fields.get("state"):
            raise RuntimeError("Malformed reservation response")
        result.append({"token": token, "owner": fields["owner"], "state": fields["state"],
                       "allocated_place": alloc.group(1) if alloc else None})
    if raw.strip() and not result:
        raise RuntimeError("Unexpected reservation response")
    return result


def _reservation(session):
    return next((r for r in _reservations(session.settings) if r["token"] == session.token
                 and r["owner"] == session.identity), None)


def _maintenance():
    if core.mode() != "maintenance":
        raise PermissionError("Enable maintenance locally")


def _duration(seconds):
    if type(seconds) is not int or not 30 <= seconds <= MAX_SECONDS:
        raise ValueError("Duration must be 30..3600 seconds")
    return seconds


class Session:
    def __init__(self, workspace_id, place, settings, purpose, seconds):
        self.workspace_id = workspace_id
        self.place = place
        self.settings = settings
        self.handle = secrets.token_urlsafe(24)
        self.user = getpass.getuser() + ".mcp-" + secrets.token_hex(6)
        self.host = socket.gethostname()
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", self.host + self.user):
            raise ValueError("Invalid local Labgrid identity")
        self.identity = self.host + "/" + self.user
        self.purpose = purpose
        self.token = None
        self.proc = None
        self.lease_id = None
        self.deadline = time.monotonic() + seconds
        self.next_poll = 0
        self.temp = tempfile.TemporaryDirectory(prefix="devmcp-bench-")
        self.file = Path(self.temp.name) / "deadline"
        self._write_deadline()

    def _write_deadline(self):
        path = self.file.with_suffix(".new")
        path.write_text(str(self.deadline))
        path.chmod(0o600)
        os.replace(path, self.file)

    def extend(self, seconds):
        self.deadline = time.monotonic() + _duration(seconds)
        self._write_deadline()


def _active(session):
    _maintenance()
    if time.monotonic() >= session.deadline:
        raise PermissionError("Local booking expired")


def _assert_owned(session, minimum=0):
    _active(session)
    if not session.proc or session.proc.poll() is not None or not session.lease_id:
        raise PermissionError("No running managed lease")
    place = _show(session.settings, session.place)
    tags = place["tags"]
    until = tags.get("lease_until", "")
    expected_holder = re.sub(r"[^a-z0-9_.-]", "_", session.identity.lower())[:120]
    if (place["holder"] != session.identity or tags.get("lease_id") != session.lease_id
            or tags.get("lease_holder") != expected_holder or not until.isdigit()
            or int(until) <= time.time() + minimum):
        raise PermissionError("Labgrid ownership or lease deadline not confirmed")
    _active(session)
    return int(until)


def _status(settings, place, session=None):
    state = _show(settings, place)
    reservations = _reservations(settings)
    own = next((r for r in reservations if session and r["token"] == session.token
                and r["owner"] == session.identity), None)
    holder = state["holder"]
    result = {"place": place, "holder": holder, "pool": state["tags"].get("pool"),
              "state": "occupied" if holder else "reserved" if state["reservation"] else "free",
              "lease_until": state["tags"].get("lease_until") or state["tags"].get("hold_until"),
              "purpose": state["tags"].get("lease_purpose") or state["tags"].get("hold_purpose"),
              "comment": state["comment"],
              "queue": [{k: v for k, v in r.items() if k != "token"} for r in reservations]}
    if session:
        result["session_id"] = session.handle
        result["own_reservation"] = own["state"] if own else None
        result["local_seconds_remaining"] = max(0, int(session.deadline - time.monotonic()))
        result["owned"] = False
        if session.proc and session.lease_id:
            try:
                _assert_owned(session)
                result["owned"] = True
                result["state"] = "owned"
            except (PermissionError, RuntimeError):
                pass
    return result


def _cancel(session):
    if not session.token:
        return
    reservation = _reservation(session)
    if reservation:
        _cli(session.settings, "cancel-reservation", session.token, session=session)
    session.token = None


def _close(session):
    # End the local sleeper first. lg-hold then cleans up its own place.
    session.file.unlink(missing_ok=True)
    if session.proc and session.proc.poll() is None:
        session.proc.terminate()
        try:
            session.proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            # Never force release a live place; allow the server reaper to recover.
            session.proc.kill()
            session.proc.wait(timeout=3)
    state = _show(session.settings, session.place)
    if state["holder"] == session.identity:
        raise RuntimeError("Own holder still present; wait for farm reaper; no force release")
    _cancel(session)
    session.temp.cleanup()
    SESSIONS.pop(session.workspace_id, None)


def _poll_queue(session):
    reservation = _reservation(session)
    if not reservation or reservation["state"] not in ("waiting", "allocated"):
        raise RuntimeError("Reservation missing or expired")
    # Native wait refreshes the actual coordinator reservation. A bounded timeout
    # while waiting is normal, not an allocation assertion.
    _cli(session.settings, "wait", session.token, session=session, timeout=8, waiting=True)
    session.next_poll = time.monotonic() + 12


def control(config, workspace_id, place, operation, session_id="", purpose="", seconds=300):
    settings = _settings(config, workspace_id, place)
    with LOCK:
        session = SESSIONS.get(workspace_id)
        if operation == "status" and not session_id:
            return _status(settings, place)
        if operation == "reserve":
            _maintenance()
            if session:
                raise RuntimeError("A managed reservation or hold already exists in this workspace")
            if not isinstance(purpose, str) or not purpose.strip() or len(purpose) > 80 or not purpose.isprintable():
                raise ValueError("Provide a short explicit purpose")
            if _show(settings, place)["tags"].get("pool") != "shared":
                raise PermissionError("Only shared places may be reserved")
            session = Session(workspace_id, place, settings, purpose, _duration(seconds))
            SESSIONS[workspace_id] = session
            try:
                out = _cli(settings, "reserve", "--shell", f"name={place}", "pool=shared", session=session)
                session.token = _parse_reservation_export(out)
                _active(session)
                core.audit("bench_reserve", workspace_id, place)
                return _status(settings, place, session)
            except BaseException:
                try:
                    _close(session)
                except Exception:
                    pass
                raise
        if not session or session.handle != session_id or session.place != place or session.settings != settings:
            raise PermissionError("Invalid or stale booking session")
        if operation in ("release", "cancel"):
            _close(session)
            core.audit("bench_release", workspace_id, place)
            return _status(settings, place)
        _active(session)
        if operation == "status":
            return _status(settings, place, session)
        if operation == "renew":
            if session.proc:
                _assert_owned(session)
            else:
                _poll_queue(session)
            session.extend(seconds)
            core.audit("bench_renew", workspace_id, place)
            return _status(settings, place, session)
        if operation == "check":
            return {"place": place, "owned": True, "lease_until": _assert_owned(session)}
        if operation != "acquire":
            raise ValueError("Unknown bench operation")
        if session.proc:
            raise RuntimeError("This session already attempted acquisition")
        reservation = _reservation(session)
        state = _show(settings, place)
        if (not reservation or reservation["state"] != "allocated" or reservation["allocated_place"] != place
                or state["holder"] or state["reservation"] != session.token):
            raise PermissionError("Reservation is not allocated to this session")
        if session.deadline - time.monotonic() < 30:
            raise PermissionError("Renew the session before acquiring")
        session.proc = subprocess.Popen(
            [settings["python"], settings["hold"], "--ttl", f"{LEASE_TTL}s",
             "--purpose", session.purpose, place, "--", sys.executable,
             str(Path(__file__).resolve()), "--sleeper", str(session.file), str(os.getpid())],
            env=_env(settings, session.user, session.host, session.token),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)
        try:
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline:
                _active(session)
                if session.proc.poll() is not None:
                    raise RuntimeError("lg-hold exited before ownership was confirmed")
                state = _show(settings, place)
                if state["holder"] == session.identity and state["tags"].get("lease_id"):
                    session.lease_id = state["tags"]["lease_id"]
                    _assert_owned(session)
                    core.audit("bench_acquire", workspace_id, place)
                    return _status(settings, place, session)
                if state["holder"] and state["holder"] != session.identity:
                    raise PermissionError("Place occupied by another client")
                time.sleep(.5)
            raise RuntimeError("Acquire state not confirmed")
        except BaseException:
            try:
                _close(session)
            except Exception:
                pass
            raise


def run_owned(config, workspace_id, place, session_id, action):
    """Only fixed locally authorized actions, with live holder and lease-ID checks."""
    settings = _settings(config, workspace_id, place)
    with LOCK:
        session = SESSIONS.get(workspace_id)
        if not session or session.handle != session_id or session.place != place or session.settings != settings:
            raise PermissionError("Invalid or stale booking session")
        _, spec = wa._entry(config, workspace_id, action)
        if spec.get("bench_place") != place or spec.get("mode", "maintenance") != "maintenance":
            raise PermissionError("Action is not approved for this bench")
        _assert_owned(session, minimum=3)
        def guard():
            _assert_owned(session, minimum=3)
        try:
            return wa.run_action(config, workspace_id, action, bench_guard=guard,
                                 bench_env={"LG_HOSTNAME": session.host, "LG_USERNAME": session.user,
                                            "LG_PLACE": place, "LG_COORDINATOR": settings["coordinator"]})
        except BaseException:
            # Do not release automatically after a possibly interrupted device
            # operation; human must verify that remote work has stopped.
            core.audit("bench_action_interrupted", workspace_id, action)
            raise


def janitor():
    while True:
        time.sleep(2)
        with LOCK:
            for session in list(SESSIONS.values()):
                try:
                    if (core.mode() != "maintenance" or time.monotonic() >= session.deadline
                            or (session.proc and session.proc.poll() is not None)):
                        _close(session)
                    elif not session.proc and time.monotonic() >= session.next_poll:
                        _poll_queue(session)
                except Exception:
                    # On unavailable coordinator leave the real holder/token alone;
                    # expire locally and retry cleanup; never reacquire.
                    session.deadline = min(session.deadline, time.monotonic())
                    try:
                        session._write_deadline()
                    except OSError:
                        pass


def sleeper(file, server_pid):
    # No hardware work. Exit on local deadline, mode revocation, removed
    # control file or server death. lg-hold owns the actual lease lifecycle.
    while True:
        try:
            os.kill(server_pid, 0)
            if core.mode() != "maintenance" or time.monotonic() >= float(Path(file).read_text()):
                return
        except (OSError, ValueError):
            return
        time.sleep(.5)


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] != "--sleeper":
        raise SystemExit(2)
    sleeper(sys.argv[2], int(sys.argv[3]))
