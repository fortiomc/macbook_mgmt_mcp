"""Explicit, local-only acceptance of pre-approved synthetic MCP jobs.

Does not install fixtures, alter authorization, or access real workspaces.
Run with the server's virtualenv from its checkout.
"""
import json
from pathlib import Path
import sys
import time

import yaml
from smoke_test import call


PROGRESS_CODE = (
    "import time; [(print(f'Phase {i}/6'), time.sleep(5)) "
    "for i in range(1,7)]; print('DONE')"
)
REQUEST_ID = 10
WORKSPACE = "synthetic"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def verify_local_fixture():
    root = Path(__file__).resolve().parent
    config = yaml.safe_load((root / "devices.yaml").read_text())
    spec = config.get("workspaces", {}).get(WORKSPACE, {})
    expected_root = Path.home() / ".devmcp-synthetic"
    require(expected_root.is_dir() and
            Path(spec.get("root", "")).resolve() == expected_root.resolve(),
            "Missing or unexpected synthetic root")
    expected = {
        "progress": {"mode": "maintenance", "job": True,
                     "argv": [sys.executable, "-u", "-c", PROGRESS_CODE],
                     "timeout": 60},
        "cancel_test": {"mode": "maintenance", "job": True,
                        "argv": ["/bin/sleep", "120"], "timeout": 180},
    }
    require(spec.get("actions") == expected,
            "Synthetic action definitions differ; review locally before running")


def tool(name, **arguments):
    global REQUEST_ID
    REQUEST_ID += 1
    reply = call("tools/call", {"name": name, "arguments": arguments}, REQUEST_ID)
    require(not reply.get("isError"), f"{name} returned an MCP error")
    data = reply.get("structuredContent")
    if data is None:
        parts = reply.get("content", [])
        require(len(parts) == 1 and parts[0].get("type") == "text",
                "Unexpected MCP response")
        data = json.loads(parts[0]["text"])
    require(isinstance(data, dict), "Expected a mapping result")
    return data


def job(operation, **kwargs):
    return tool("workspace_job", workspace_id=WORKSPACE, operation=operation, **kwargs)


def wait_terminal(handle, timeout):
    deadline = time.monotonic() + timeout
    seen = set()
    running_progress = set()
    while time.monotonic() < deadline:
        result = job("status", job_id=handle)
        for line in result["stdout_tail"].splitlines():
            if line.startswith("Phase ") and line not in seen:
                print(line, flush=True)
                seen.add(line)
        if result["state"] != "running":
            return result, seen, running_progress
        running_progress.update(seen)
        time.sleep(0.5)
    raise RuntimeError("No terminal state observed within polling budget")


def run_fixture(action, cancel=False):
    handle = None
    terminal = False
    try:
        started = job("start", action=action)
        handle = started["job_id"]
        require(started["state"] == "running", "Expected running state at start")
        if cancel:
            before = job("status", job_id=handle)
            require(before["state"] == "running", "Cancel fixture not running")
            request = job("cancel", job_id=handle)
            require(request["cancel_requested"] is True, "Cancel not acknowledged")
        result, seen, running_progress = wait_terminal(handle, 15 if cancel else 70)
        terminal = True
        require(not result["audit_failed"], "Audit failure")
        if cancel:
            require(result["state"] == "stopped" and
                    result["stopped_reason"] == "cancelled", "Cancellation not confirmed")
        else:
            require(result["state"] == "succeeded" and result["exit_code"] == 0,
                    "Completion not confirmed")
            require(bool(running_progress), "No intermediate progress observed")
            require(seen == {f"Phase {i}/6" for i in range(1, 7)} and
                    "DONE" in result["stdout_tail"].splitlines(),
                    "Missing synthetic output")
        print(f"PASS: {action}, state={result['state']}, "
              f"elapsed={result['elapsed_seconds']}s, exit={result['exit_code']}")
    finally:
        if handle is None:
            print("WARNING: start handle unavailable; do not retry without local inspection", file=sys.stderr)
        if handle and not terminal:
            try:
                state = job("status", job_id=handle)
                if state["state"] == "running":
                    job("cancel", job_id=handle)
                    wait_terminal(handle, 15)
            except Exception:
                print("WARNING: cleanup unconfirmed; inspect server locally", file=sys.stderr)


def main():
    verify_local_fixture()
    listing = tool("workspace_list")
    require(listing["mode"] == "maintenance", "Enable maintenance locally")
    actions = listing["workspaces"][WORKSPACE]["actions"]
    for name in ("progress", "cancel_test"):
        require(actions[name].get("job") is True, "Fixture not enabled")
    disk = tool("workspace_disk_usage", workspace_id=WORKSPACE)
    require(disk["scope"] == "filesystem, not checkout size" and
            disk["total_bytes"] > 0 and
            0 <= disk["free_bytes"] <= disk["total_bytes"],
            "Invalid filesystem usage")
    print("PASS: filesystem usage")
    run_fixture("progress")
    run_fixture("cancel_test", cancel=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
