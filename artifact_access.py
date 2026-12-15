"""Read-only scoped artifact browsing and disposable download verification."""
import hashlib
import json
import os
import pathlib
import re
import selectors
import subprocess
import tempfile
import time

import core
import workspace_actions as wa

MAX_LIST = 65536
HARD_MAX_BYTES = 256 * 1024 * 1024


def _path(value, empty=False):
    if value == "" and empty:
        return value
    if not isinstance(value, str) or not 1 <= len(value) <= 1024:
        raise ValueError("Invalid artifact path")
    if any(not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._+@=-]{0,254}", part)
           or part in (".", "..") for part in value.split("/")):
        raise ValueError("Invalid artifact path segment")
    return value


def _settings(config, workspace_id):
    workspace = wa._entry(config, workspace_id)
    spec = workspace["artifact_store"]
    prefix = _path(spec["prefix"])
    if len(prefix.split("/")) < 2:
        raise ValueError("An alias and bucket must be configured")
    client = pathlib.Path(spec["client"]).expanduser()
    if not client.is_absolute() or not client.is_file() or not os.access(client, os.X_OK):
        raise ValueError("Invalid configured artifact client")
    argv = [str(client)]
    if "config_dir" in spec:
        directory = pathlib.Path(spec["config_dir"]).expanduser()
        if not directory.is_absolute() or not directory.is_dir():
            raise ValueError("Invalid configured client directory")
        argv += ["--config-dir", str(directory)]
    limit = spec.get("max_bytes", 32 * 1024 * 1024)
    if type(limit) is not int or not 1 <= limit <= HARD_MAX_BYTES:
        raise ValueError("Invalid configured artifact size limit")
    timeout = spec.get("timeout", 30)
    if type(timeout) is not int or not 1 <= timeout <= 60:
        raise ValueError("Invalid configured timeout")
    return argv, prefix, limit, timeout


def _run(argv, deadline, limit, sink=None):
    """Read stdout only; bound stderr, elapsed time and bytes before writing."""
    env = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "LANG", "LC_ALL") if k in os.environ}
    env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
    data = bytearray()
    count = 0
    error_bytes = 0
    with subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          start_new_session=True) as process:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ, True)
                selector.register(process.stderr, selectors.EVENT_READ, False)
                while selector.get_map() or process.poll() is None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("Artifact operation timed out")
                    for key, _ in selector.select(min(remaining, 0.1)):
                        chunk = os.read(key.fd, 8192)
                        if not chunk:
                            selector.unregister(key.fileobj)
                            continue
                        if key.data:
                            count += len(chunk)
                            if count > limit:
                                raise ValueError("Artifact output exceeds configured limit")
                            if sink is None:
                                data.extend(chunk)
                            else:
                                sink.write(chunk)
                        else:
                            error_bytes += len(chunk)
                            if error_bytes > MAX_LIST:
                                raise ValueError("Artifact client stderr exceeds limit")
            if process.wait() != 0:
                raise RuntimeError("Artifact client failed; inspect locally without sharing credentials")
        except BaseException:
            wa._stop(process)
            raise
    return bytes(data), count


def _records(raw):
    records = []
    for line in raw.splitlines():
        record = json.loads(line)
        if not isinstance(record, dict) or record.get("status") != "success":
            raise RuntimeError("Artifact client returned an unsuccessful record")
        records.append(record)
    return records


def access(config, workspace_id, operation, path=""):
    if operation not in ("list", "verify"):
        raise ValueError("Only list and verify are supported")
    relative = _path(path, empty=operation == "list")
    argv, prefix, limit, timeout = _settings(config, workspace_id)
    target = prefix + ("/" + relative if relative else "")
    if not wa.LOCK.acquire(blocking=False):
        raise RuntimeError("Another workspace action is running")
    try:
        core.audit("artifact_access", workspace_id, {"operation": operation, "path": relative})
        deadline = time.monotonic() + timeout
        if operation == "list":
            raw, _ = _run(argv + ["--json", "ls", target + "/"], deadline, MAX_LIST)
            entries = []
            for record in _records(raw):
                # Never forward client URLs, credentials, arbitrary metadata or raw errors.
                entries.append({k: record[k] for k in ("key", "type", "size", "lastModified", "etag")
                                if k in record and isinstance(record[k], (str, int))})
            return {"path": relative, "entries": entries}
        raw, _ = _run(argv + ["--json", "stat", target], deadline, MAX_LIST)
        records = _records(raw)
        if len(records) != 1:
            raise ValueError("Expected exactly one artifact")
        size = records[0].get("size")
        if type(size) is not int or not 0 <= size <= limit:
            raise ValueError("Artifact size is unknown or exceeds configured limit")
        # POSIX TemporaryFile is unlinked and cannot be supplied by the caller.
        # Bytes are never returned over MCP and no artifact is executed.
        with tempfile.TemporaryFile(mode="w+b") as temp:
            _, received = _run(argv + ["cat", target], deadline, size, sink=temp)
            if received != size:
                raise ValueError("Downloaded size does not match stat")
            temp.seek(0)
            digest = hashlib.sha256()
            while True:
                if time.monotonic() > deadline:
                    raise TimeoutError("Artifact verification timed out")
                chunk = temp.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
            result = {"path": relative, "bytes": received, "sha256": digest.hexdigest()}
        result["temporary_file_closed"] = True
        core.audit("artifact_verified", workspace_id, result)
        return result
    finally:
        wa.LOCK.release()
