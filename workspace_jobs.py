"""Opt-in, bounded local workspace jobs; no caller-supplied argv or target."""
import pathlib
import os
import secrets
import selectors
import shutil
import signal
import subprocess
import sys
import threading
import time

import core
import workspace_actions as wa

MAX_TIMEOUT = 3600
TAIL_BYTES = 16384
MAX_RECORDS = 8
REGISTRY_LOCK = threading.Lock()
JOBS = {}


def _root(workspace):
    root = pathlib.Path(workspace["root"]).expanduser()
    if not root.is_absolute():
        raise ValueError("Workspace root must be absolute")
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Workspace root is not a directory")
    return root


def disk_usage(config, workspace_id):
    usage = shutil.disk_usage(_root(wa._entry(config, workspace_id)))
    return {"total_bytes": usage.total, "used_bytes": usage.used,
            "free_bytes": usage.free, "scope": "filesystem, not checkout size"}


def _authorized(expiry):
    return core.maintenance_expiry() is not None and time.time() < expiry


class Job:
    def __init__(self, workspace_id, action, root, timeout, expiry):
        self.id = secrets.token_urlsafe(24)
        self.workspace_id = workspace_id
        self.action = action
        self.root = root
        self.timeout = timeout
        self.expiry = expiry
        self.started = time.monotonic()
        self.finished = None
        self.state = "running"
        self.reason = None
        self.exit_code = None
        self.audit_failed = False
        self.cancel = threading.Event()
        self.lock = threading.Lock()
        self.tails = {"stdout": bytearray(), "stderr": bytearray()}
        self.counts = {"stdout": 0, "stderr": 0}
        self.thread = None

    def append(self, stream, data):
        with self.lock:
            self.counts[stream] += len(data)
            self.tails[stream].extend(data)
            excess = len(self.tails[stream]) - TAIL_BYTES
            if excess > 0:
                del self.tails[stream][:excess]

    def snapshot(self):
        with self.lock:
            elapsed = (self.finished if self.finished is not None else time.monotonic()) - self.started
            return dict(job_id=self.id, workspace_id=self.workspace_id, action=self.action,
                        state=self.state, elapsed_seconds=round(elapsed, 1),
                        timeout_seconds=self.timeout, exit_code=self.exit_code,
                        stopped_reason=self.reason, cancel_requested=self.cancel.is_set(),
                        audit_failed=self.audit_failed,
                        stdout_tail=self.tails["stdout"].decode("utf-8", "replace"),
                        stderr_tail=self.tails["stderr"].decode("utf-8", "replace"),
                        stdout_bytes=self.counts["stdout"], stderr_bytes=self.counts["stderr"],
                        stdout_tail_truncated=self.counts["stdout"] > TAIL_BYTES,
                        stderr_tail_truncated=self.counts["stderr"] > TAIL_BYTES)


def _supervise(parent, timeout, expiry, mode_root, argv):
    # The supervisor and its command share the private process group created
    # by the server. If the server disappears, or the local lease expires,
    # kill that group, including this supervisor. No detached commands.
    if os.getpgrp() != os.getpid():
        raise RuntimeError("Supervisor must be its process group leader")
    core.ROOT = pathlib.Path(mode_root)
    deadline = time.monotonic() + timeout

    def guard():
        if (os.getppid() != parent or not _authorized(expiry)
                or time.monotonic() >= deadline):
            os.killpg(os.getpgrp(), signal.SIGKILL)

    guard()
    child = subprocess.Popen(argv, stdin=subprocess.DEVNULL)
    while True:
        guard()
        code = child.poll()
        if code is not None:
            return code if code >= 0 else 128 - code
        time.sleep(0.1)


def _run(job, process):
    reason = None
    deadline = job.started + job.timeout
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ, "stdout")
            selector.register(process.stderr, selectors.EVENT_READ, "stderr")
            while selector.get_map() or process.poll() is None:
                if job.cancel.is_set():
                    reason = "cancelled"
                    break
                if not _authorized(job.expiry):
                    reason = "maintenance_revoked"
                    break
                if time.monotonic() >= deadline:
                    reason = "timeout"
                    break
                for key, _ in selector.select(0.1):
                    data = os.read(key.fd, 8192)
                    if data:
                        job.append(key.data, data)
                    else:
                        selector.unregister(key.fileobj)
            if reason is not None:
                wa._stop(process)
            else:
                process.wait()
                if process.returncode < 0:
                    if not _authorized(job.expiry):
                        reason = "maintenance_revoked"
                    elif time.monotonic() >= deadline:
                        reason = "timeout"
                    else:
                        reason = "supervisor_stopped"
    except BaseException:
        reason = "worker_error"
        wa._stop(process)
    finally:
        process.stdout.close()
        process.stderr.close()
        audit_failed = False
        try:
            core.audit("workspace_job_result", job.workspace_id,
                       {"action": job.action, "job_id": job.id,
                        "exit_code": process.returncode, "stopped_reason": reason})
        except Exception:
            audit_failed = True
        with job.lock:
            job.exit_code = process.returncode
            job.reason = reason
            job.audit_failed = job.audit_failed or audit_failed
            job.finished = time.monotonic()
            job.state = ("stopped" if reason else
                         "succeeded" if process.returncode == 0 else "failed")
            wa.LOCK.release()


def start(config, workspace_id, action):
    workspace, spec = wa._entry(config, workspace_id, action)
    if spec.get("job") is not True:
        raise PermissionError("Action is not locally enabled for managed jobs")
    if spec.get("bench_place") is not None or spec.get("mode", "maintenance") != "maintenance":
        raise PermissionError("Managed jobs require a local non-bench maintenance action")
    root = _root(workspace)
    argv = spec["argv"]
    if (not isinstance(argv, list) or not argv
            or not all(isinstance(arg, str) and arg and "\0" not in arg for arg in argv)
            or not os.path.isabs(argv[0])):
        raise ValueError("Action argv must be a nonempty list with an absolute executable")
    timeout = spec.get("timeout", 300)
    if type(timeout) is not int or not 1 <= timeout <= MAX_TIMEOUT:
        raise ValueError("Managed job timeout must be 1..3600 seconds")
    expiry = core.maintenance_expiry()
    if expiry is None:
        raise PermissionError("Enable maintenance locally")
    with REGISTRY_LOCK:
        if not wa.LOCK.acquire(blocking=False):
            raise RuntimeError("Another workspace action or job is running")
        process = None
        job = None
        try:
            if not _authorized(expiry):
                raise PermissionError("Maintenance expired or revoked")
            for key in list(JOBS):
                if len(JOBS) < MAX_RECORDS:
                    break
                if JOBS[key].snapshot()["state"] != "running":
                    del JOBS[key]
            if len(JOBS) >= MAX_RECORDS:
                raise RuntimeError("Job record limit")
            job = Job(workspace_id, action, root, timeout, expiry)
            env = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "LANG",
                   "LC_ALL", "SSH_AUTH_SOCK") if k in os.environ}
            env.update(PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
                       GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", PAGER="cat",
                       GIT_PAGER="cat", PYTHONUNBUFFERED="1")
            core.audit("workspace_job_start", workspace_id, {"action": action, "job_id": job.id})
            supervisor = [sys.executable, str(pathlib.Path(__file__).resolve()),
                          "--supervise", str(os.getpid()), str(timeout), str(expiry),
                          str(core.ROOT), *argv]
            process = subprocess.Popen(supervisor, cwd=root, env=env,
                                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, start_new_session=True)
            job.thread = threading.Thread(target=_run, args=(job, process), daemon=True)
            JOBS[job.id] = job
            job.thread.start()
        except BaseException:
            if process is not None:
                wa._stop(process)
                process.stdout.close()
                process.stderr.close()
            if job is not None:
                JOBS.pop(job.id, None)
            wa.LOCK.release()
            raise
    return job.snapshot()


def control(config, workspace_id, operation, action="", job_id=""):
    wa._id(workspace_id)
    if operation == "start":
        if job_id or not action:
            raise ValueError("Start requires action only")
        return start(config, workspace_id, action)
    if operation not in ("status", "cancel") or action or not job_id:
        raise ValueError("Status/cancel require the exact job ID")
    with REGISTRY_LOCK:
        job = JOBS.get(job_id)
        if job is None or job.workspace_id != workspace_id:
            raise KeyError("Unknown job ID for this workspace")
        if operation == "cancel" and job.snapshot()["state"] == "running":
            job.cancel.set()
            try:
                core.audit("workspace_job_cancel", workspace_id, {"job_id": job.id})
            except Exception:
                with job.lock:
                    job.audit_failed = True
    return job.snapshot()


def close_all():
    with REGISTRY_LOCK:
        jobs = list(JOBS.values())
        for job in jobs:
            job.cancel.set()
    for job in jobs:
        if job.thread is not None:
            job.thread.join(timeout=2)


if __name__ == "__main__":
    if len(sys.argv) < 7 or sys.argv[1] != "--supervise":
        raise SystemExit("Internal supervisor only")
    raise SystemExit(_supervise(int(sys.argv[2]), int(sys.argv[3]), float(sys.argv[4]),
                                sys.argv[5], sys.argv[6:]))
