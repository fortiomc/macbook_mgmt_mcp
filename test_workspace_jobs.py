import json
import pathlib
import subprocess
import os
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import core
import workspace_actions as wa
import workspace_jobs as jobs


class ManagedJobTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        self.root_patch = patch.object(core, "ROOT", self.root)
        self.root_patch.start()
        self.addCleanup(self.root_patch.stop)
        self.addCleanup(self.cleanup_jobs)
        self.enable()
        self.spec = {"job": True, "mode": "maintenance",
                     "argv": [sys.executable, "-c", "print('done')"], "timeout": 10}
        self.config = {"workspaces": {"demo": {"root": str(self.root), "actions": {
            "long": self.spec,
            "short": {"mode": "readonly", "argv": [sys.executable, "-c", "print('short')"]},
        }}, "other": {"root": str(self.root), "actions": {}}}}

    def cleanup_jobs(self):
        jobs.close_all()
        with jobs.REGISTRY_LOCK:
            jobs.JOBS.clear()

    def enable(self):
        (self.root / "mode.json").write_text(json.dumps(
            {"mode": "maintenance", "expires": time.time() + 120}))

    def revoke(self):
        (self.root / "mode.json").unlink()

    def start(self, code=None, timeout=None):
        if code is not None:
            self.spec["argv"] = [sys.executable, "-c", code]
        if timeout is not None:
            self.spec["timeout"] = timeout
        return jobs.control(self.config, "demo", "start", action="long")["job_id"]

    def status(self, job_id):
        return jobs.control(self.config, "demo", "status", job_id=job_id)

    def wait(self, job_id, predicate=lambda s: s["state"] != "running", seconds=8):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            result = self.status(job_id)
            if predicate(result):
                return result
            time.sleep(0.05)
        self.fail("Timed out waiting for job state: " + repr(self.status(job_id)))

    def test_progress_and_completion(self):
        key = self.start("import time; print('phase one', flush=True); time.sleep(1.2); print('phase two')")
        result = self.wait(key, lambda s: "phase one" in s["stdout_tail"])
        self.assertEqual(result["state"], "running")
        result = self.wait(key)
        self.assertEqual(result["state"], "succeeded")
        self.assertEqual(result["exit_code"], 0)
        self.assertIn("phase two", result["stdout_tail"])
        self.assertGreater(result["elapsed_seconds"], 1)
        self.assertEqual(wa.run_action(self.config, "demo", "short")["exit_code"], 0)

    def test_large_output_bounded(self):
        key = self.start("print('x' * 100000); print('tail-marker')")
        result = self.wait(key)
        self.assertEqual(result["state"], "succeeded")
        self.assertGreater(result["stdout_bytes"], 100000)
        self.assertTrue(result["stdout_tail_truncated"])
        self.assertLessEqual(len(result["stdout_tail"]), jobs.TAIL_BYTES)
        self.assertIn("tail-marker", result["stdout_tail"])

    def test_failure_is_not_success(self):
        key = self.start("import sys; print('error', file=sys.stderr); sys.exit(7)")
        result = self.wait(key)
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["exit_code"], 7)
        self.assertIn("error", result["stderr_tail"])

    def test_shared_lock_cancel_and_exact_handle(self):
        key = self.start("import time; print('started'); time.sleep(8)")
        with self.assertRaises(RuntimeError):
            wa.run_action(self.config, "demo", "short")
        with self.assertRaises(RuntimeError):
            self.start()
        with self.assertRaises(KeyError):
            jobs.control(self.config, "other", "cancel", job_id=key)
        with self.assertRaises(KeyError):
            self.status("unknown")
        request = jobs.control(self.config, "demo", "cancel", job_id=key)
        self.assertTrue(request["cancel_requested"])
        result = self.wait(key)
        self.assertEqual(result["state"], "stopped")
        self.assertEqual(result["stopped_reason"], "cancelled")

    def test_timeout(self):
        key = self.start("import time; time.sleep(8)", timeout=1)
        result = self.wait(key)
        self.assertEqual(result["state"], "stopped")
        self.assertEqual(result["stopped_reason"], "timeout")

    def test_revocation(self):
        key = self.start("import time; print('started'); time.sleep(8)")
        self.wait(key, lambda s: "started" in s["stdout_tail"])
        self.revoke()
        result = self.wait(key)
        self.assertEqual(result["state"], "stopped")
        self.assertEqual(result["stopped_reason"], "maintenance_revoked")
        with self.assertRaises(PermissionError):
            self.start()

    def test_reject_unapproved_and_bench(self):
        self.assertTrue(wa.list_workspaces(self.config)["workspaces"]["demo"]["actions"]["long"]["job"])
        with self.assertRaises(PermissionError):
            wa.run_action(self.config, "demo", "long")
        with self.assertRaises(PermissionError):
            jobs.control(self.config, "demo", "start", action="short")
        self.spec["bench_place"] = "example"
        with self.assertRaises(PermissionError):
            self.start()
        self.spec.pop("bench_place")
        self.spec["mode"] = "readonly"
        with self.assertRaises(PermissionError):
            self.start()

    def test_audit_failure_does_not_block_cancel(self):
        key = self.start("import time; time.sleep(8)")
        with patch.object(core, "audit", side_effect=OSError("audit unavailable")):
            request = jobs.control(self.config, "demo", "cancel", job_id=key)
            self.assertTrue(request["cancel_requested"])
        result = self.wait(key)
        self.assertEqual(result["stopped_reason"], "cancelled")
        self.assertTrue(result["audit_failed"])

    def test_supervisor_parent_loss(self):
        first = self.root / "started"
        late = self.root / "late"
        child = ("import time; from pathlib import Path; "
                 "Path('started').touch(); time.sleep(1.5); Path('late').touch()")
        launcher = (
            "import os, subprocess, sys, time, pathlib; "
            "subprocess.Popen([sys.executable, sys.argv[1], '--supervise', str(os.getpid()), "
            "'5', sys.argv[2], sys.argv[3], sys.executable, '-c', sys.argv[4]], "
            "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, "
            "start_new_session=True); "
            "deadline=time.monotonic()+2;\n"
            "while not pathlib.Path('started').exists() and time.monotonic()<deadline: time.sleep(.05)\n"
            "sys.exit(0 if pathlib.Path('started').exists() else 2)"
        )
        result = subprocess.run([sys.executable, "-c", launcher, jobs.__file__,
                                 str(core.maintenance_expiry()), str(self.root), child],
                                cwd=self.root, timeout=4)
        self.assertEqual(result.returncode, 0)
        self.assertTrue(first.exists())
        time.sleep(1.8)
        self.assertFalse(late.exists(), "Child continued after supervisor parent disappeared")

    def test_invalid_timeout_and_disk_scope(self):
        self.spec["timeout"] = jobs.MAX_TIMEOUT + 1
        with self.assertRaises(ValueError):
            self.start()
        result = jobs.disk_usage(self.config, "demo")
        self.assertGreater(result["total_bytes"], 0)
        self.assertGreaterEqual(result["free_bytes"], 0)
        self.assertEqual(result["scope"], "filesystem, not checkout size")


if __name__ == "__main__":
    unittest.main()
