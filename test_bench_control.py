import pathlib
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import bench_control as bc
import workspace_actions as wa


class BenchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = pathlib.Path(self.tmp.name)
        (root / "lg-hold").touch()
        (root / "lgplace.py").touch()
        self.cfg = {"workspaces": {"demo": {"root": str(root), "bench_farm": {
            "client": sys.executable, "python": sys.executable, "hold": str(root / "lg-hold"),
            "coordinator": "example.invalid:20408", "places": ["bench-test"]},
            "actions": {"test": {"mode": "maintenance", "bench_place": "bench-test",
                                  "argv": [sys.executable, "-c", "print('ok')"]}}}}}
        self.settings = bc._settings(self.cfg, "demo", "bench-test")
        self.session = bc.Session("demo", "bench-test", self.settings, "test", 300)
        self.addCleanup(self.session.temp.cleanup)
        self.addCleanup(bc.SESSIONS.clear)
        self.mode = patch("core.mode", return_value="maintenance").start()
        patch("core.audit").start()
        self.addCleanup(patch.stopall)

    def test_parse_fails_closed(self):
        for raw in ("", "Place 'other':\n  acquired: None", "Place 'bench-test':\n  tags: pool=shared"):
            with self.assertRaises(RuntimeError):
                bc._parse_place("bench-test", raw)
        self.assertIsNone(bc._parse_place("bench-test", "Place 'bench-test':\n  acquired: None\n")["holder"])

    def test_guard(self):
        s = self.session
        s.proc = Mock()
        s.proc.poll.return_value = None
        s.lease_id = "lease-test"
        holder_tag = bc.re.sub(r"[^a-z0-9_.-]", "_", s.identity.lower())[:120]
        state = {"holder": s.identity, "tags": {"lease_id": s.lease_id,
                 "lease_holder": holder_tag, "lease_until": str(int(time.time()) + 45)}}
        with patch.object(bc, "_show", return_value=state):
            self.assertGreater(bc._assert_owned(s), time.time())
            state["tags"]["lease_id"] = "other"
            with self.assertRaises(PermissionError):
                bc._assert_owned(s)
            state["tags"]["lease_id"] = s.lease_id
            state["holder"] = "another/user"
            with self.assertRaises(PermissionError):
                bc._assert_owned(s)
            state["holder"] = s.identity
            state["tags"]["lease_until"] = "0"
            with self.assertRaises(PermissionError):
                bc._assert_owned(s)
            self.mode.return_value = "readonly"
            with self.assertRaises(PermissionError):
                bc._assert_owned(s)

    def test_unallocated_refused(self):
        s = self.session
        bc.SESSIONS["demo"] = s
        s.token = "ABCDEFGHIJ"
        with patch.object(bc, "_reservation", return_value={"state": "waiting"}), patch.object(bc, "_show", return_value={"holder": "other/user", "reservation": None}), patch.object(bc.subprocess, "Popen") as spawn:
            with self.assertRaises(PermissionError):
                bc.control(self.cfg, "demo", "bench-test", "acquire", s.handle)
            spawn.assert_not_called()

    def test_wrong_handle_and_direct_action_refused(self):
        bc.SESSIONS["demo"] = self.session
        with self.assertRaises(PermissionError):
            bc.control(self.cfg, "demo", "bench-test", "release", "wrong")
        with self.assertRaises(PermissionError):
            wa.run_action(self.cfg, "demo", "test")
        with self.assertRaises(PermissionError):
            bc.run_owned(self.cfg, "demo", "bench-test", "wrong", "test")

    def test_guarded_action_and_environment(self):
        s = self.session
        bc.SESSIONS["demo"] = s
        self.cfg["workspaces"]["demo"]["actions"]["test"]["argv"] = [sys.executable, "-c", "import os; print(os.environ['LG_USERNAME'])"]
        with patch.object(bc, "_assert_owned", return_value=int(time.time()) + 45) as guard:
            r = bc.run_owned(self.cfg, "demo", "bench-test", s.handle, "test")
        self.assertEqual(r["stdout"].strip(), s.user)
        self.assertGreaterEqual(guard.call_count, 3)

    def test_renew_and_queue(self):
        s = self.session
        bc.SESSIONS["demo"] = s
        with patch.object(bc, "_poll_queue") as poll, patch.object(bc, "_status", return_value={"ok": True}):
            bc.control(self.cfg, "demo", "bench-test", "renew", s.handle, seconds=600)
        poll.assert_called_once_with(s)
        self.assertGreater(s.deadline - time.monotonic(), 590)

    def test_personal_and_unapproved_refused(self):
        with patch.object(bc, "_show", return_value={"tags": {"pool": "personal"}}):
            with self.assertRaises(PermissionError):
                bc.control(self.cfg, "demo", "bench-test", "reserve", purpose="test")
        with self.assertRaises(PermissionError):
            bc._settings(self.cfg, "demo", "other")

    def test_no_foreign_release(self):
        s = self.session
        s.token = "ABCDEFGHIJ"
        bc.SESSIONS["demo"] = s
        with patch.object(bc, "_show", return_value={"holder": "other/user"}), patch.object(bc, "_reservation", return_value=None), patch.object(bc, "_cli") as cli:
            bc._close(s)
        cli.assert_not_called()
        self.assertNotIn("demo", bc.SESSIONS)


if __name__ == "__main__":
    unittest.main()
