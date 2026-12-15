import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

import core
import workspace_actions as wa


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        self.config = {"workspaces": {"demo": {"root": str(self.root), "actions": {
            "status": {"mode": "readonly", "argv": [sys.executable, "-c", "import os; print(os.getcwd())"]},
            "write": {"argv": [sys.executable, "-c", "from pathlib import Path; Path('marker').touch()"]},
        }}}}
        self.addCleanup(patch.stopall)
        self.mode = patch.object(core, "mode", return_value="readonly").start()
        patch.object(core, "audit").start()

    def spec(self):
        return self.config["workspaces"]["demo"]["actions"]["status"]

    def test_empty_and_discovery(self):
        self.assertEqual(wa.list_workspaces({})["workspaces"], {})
        info = wa.list_workspaces(self.config)["workspaces"]["demo"]["actions"]
        self.assertEqual(info["write"]["mode"], "maintenance")
        self.assertNotIn("argv", info["status"])

    def test_readonly_and_cwd(self):
        result = wa.run_action(self.config, "demo", "status")
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["stdout"].strip(), str(self.root.resolve()))

    def test_maintenance_gate(self):
        with self.assertRaises(PermissionError):
            wa.run_action(self.config, "demo", "write")
        self.assertFalse((self.root / "marker").exists())
        self.mode.return_value = "maintenance"
        self.assertEqual(wa.run_action(self.config, "demo", "write")["exit_code"], 0)
        self.assertTrue((self.root / "marker").exists())

    def test_reject_unknown_and_invalid(self):
        for name in ("../demo", "missing"):
            with self.assertRaises((ValueError, KeyError)):
                wa.run_action(self.config, name, "status")
        with self.assertRaises(KeyError):
            wa.run_action(self.config, "demo", "missing")
        self.spec()["argv"] = ["echo", "oops"]
        with self.assertRaises(ValueError):
            wa.run_action(self.config, "demo", "status")

    def test_timeout_and_output_limit(self):
        self.spec().update(argv=[sys.executable, "-c", "import time; time.sleep(10)"], timeout=1)
        self.assertTrue(wa.run_action(self.config, "demo", "status")["timeout"])
        self.spec().update(argv=[sys.executable, "-c", "print('x' * 100000)"])
        result = wa.run_action(self.config, "demo", "status")
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["stdout"]), wa.MAX_OUTPUT)

    def test_revocation(self):
        self.spec().update(mode="maintenance", argv=[sys.executable, "-c", "import time; time.sleep(10)"])
        self.mode.side_effect = ["maintenance", "maintenance", "readonly"]
        result = wa.run_action(self.config, "demo", "status")
        self.assertEqual(result["stopped_reason"], "maintenance_revoked")

    def test_busy(self):
        with wa.LOCK:
            with self.assertRaises(RuntimeError):
                wa.run_action(self.config, "demo", "status")


if __name__ == "__main__":
    unittest.main()
