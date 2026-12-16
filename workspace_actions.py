"""Local, explicitly configured workspace actions. No caller-supplied command or path."""
import os
import pathlib
import re
import selectors
import signal
import subprocess
import threading
import time

import core

MAX_OUTPUT = 65536
MAX_TIMEOUT = 60
LOCK = threading.Lock()


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", value):
        raise ValueError("Invalid workspace or action ID")
    return value


def _entry(config, workspace_id, action=None):
    workspace = config.get("workspaces", {})[_id(workspace_id)]
    if action is None:
        return workspace
    return workspace, workspace.get("actions", {})[_id(action)]


def list_workspaces(config):
    result = {}
    for name, workspace in config.get("workspaces", {}).items():
        _id(name)
        result[name] = {
            "actions": { _id(key): {"mode": value.get("mode", "maintenance"), **({"job": True} if value.get("job") is True else {})}
                         for key, value in workspace.get("actions", {}).items() }
        }
    return {"mode": core.mode(), "workspaces": result}


def _stop(process):
    # The group is created by this invocation, never supplied by the caller.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


def run_action(config, workspace_id, action, *, bench_guard=None, bench_env=None):
    workspace, spec = _entry(config, workspace_id, action)
    if spec.get("job") is True:
        raise PermissionError("Managed job requires workspace_job start")
    if spec.get("bench_place") is not None and bench_guard is None:
        raise PermissionError("Bench action requires workspace_bench_run and a valid lease")
    if bench_guard is not None and spec.get("bench_place") is None:
        raise PermissionError("Action is not a bench action")
    access = spec.get("mode", "maintenance")
    if access not in ("readonly", "maintenance"):
        raise ValueError("Invalid action mode")
    if access == "maintenance" and core.mode() != "maintenance":
        raise PermissionError("Enable maintenance locally with devmcp mode maintenance")
    root = pathlib.Path(workspace["root"]).expanduser()
    if not root.is_absolute():
        raise ValueError("Workspace root must be absolute")
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Workspace root is not a directory")
    argv = spec["argv"]
    if (not isinstance(argv, list) or not argv or
            not all(isinstance(arg, str) and arg and "\0" not in arg for arg in argv)
            or not os.path.isabs(argv[0])):
        raise ValueError("Action argv must be a nonempty list with an absolute executable")
    timeout = spec.get("timeout", 20)
    if type(timeout) is not int or not 1 <= timeout <= MAX_TIMEOUT:
        raise ValueError("Action timeout must be 1..60 seconds")
    if not LOCK.acquire(blocking=False):
        raise RuntimeError("Another workspace action is running")
    try:
        if access == "maintenance" and core.mode() != "maintenance":
            raise PermissionError("Maintenance expired or revoked")
        # Local admin must trust the executable, checkout and dependencies.
        # Exclude arbitrary launchd secrets and avoid interactive prompting.
        env = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "SSH_AUTH_SOCK") if k in os.environ}
        env.update(PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
                   GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", PAGER="cat", GIT_PAGER="cat")
        if bench_guard is not None:
            bench_guard()
            env.update(bench_env)
        core.audit("workspace_run", workspace_id, action)
        with subprocess.Popen(argv, cwd=root, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              start_new_session=True) as process:
            buffers = {"stdout": bytearray(), "stderr": bytearray()}
            deadline = time.monotonic() + timeout
            reason = None
            next_guard = time.monotonic() + 2
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stdout, selectors.EVENT_READ, "stdout")
                    selector.register(process.stderr, selectors.EVENT_READ, "stderr")
                    while selector.get_map() or process.poll() is None:
                        if access == "maintenance" and core.mode() != "maintenance":
                            reason = "maintenance_revoked"
                            break
                        if bench_guard is not None and time.monotonic() >= next_guard:
                            bench_guard()
                            next_guard = time.monotonic() + 2
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            reason = "timeout"
                            break
                        for key, _ in selector.select(min(remaining, 0.1)):
                            data = os.read(key.fd, 8192)
                            if not data:
                                selector.unregister(key.fileobj)
                                continue
                            buffer = buffers[key.data]
                            room = MAX_OUTPUT - sum(map(len, buffers.values()))
                            buffer.extend(data[:room])
                            if len(data) > room:
                                reason = "output_limit"
                                break
                        if reason:
                            break
                    if reason:
                        _stop(process)
                    else:
                        process.wait()
                        if bench_guard is not None:
                            bench_guard()
            except BaseException:
                _stop(process)
                raise
            result = {k: v.decode("utf-8", "replace") for k, v in buffers.items()}
            result.update(exit_code=process.returncode, timeout=reason == "timeout",
                          truncated=reason == "output_limit", stopped_reason=reason)
            core.audit("workspace_result", workspace_id, {"action": action, "exit_code": process.returncode, "stopped_reason": reason})
            return result
    finally:
        LOCK.release()
