import hashlib
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import artifact_access as aa


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        self.config = {"workspaces": {"demo": {"artifact_store": {
            "client": sys.executable, "prefix": "alias/bucket/root"
        }}}}
        self.audit = patch("core.audit").start()
        self.addCleanup(patch.stopall)

    def test_path_validation(self):
        for value in ("../x", "x/../y", "/x", "x//y", "x/", "-flag", "x?y", "https://host", "x\\y", "x;ls"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                aa.access(self.config, "demo", "verify", value)
        with self.assertRaises(ValueError):
            aa.access(self.config, "demo", "delete", "x")
        with self.assertRaises(ValueError):
            aa.access(self.config, "demo", "verify", "")

    def test_list_scoped_and_filtered(self):
        raw = json.dumps({"status": "success", "key": "run/", "size": 0, "type": "folder",
                          "url": "secret"}).encode()
        with patch.object(aa, "_run", return_value=(raw, len(raw))) as call:
            result = aa.access(self.config, "demo", "list", "component/ship")
        self.assertEqual(call.call_args.args[0][-1], "alias/bucket/root/component/ship/")
        self.assertEqual(result["entries"], [{"key": "run/", "size": 0, "type": "folder"}])

    def test_verified_download(self):
        raw = b'{"status":"success","size":3}'
        def run(argv, deadline, limit, sink=None):
            if sink is None:
                return raw, len(raw)
            self.assertEqual(argv[-2:], ["cat", "alias/bucket/root/run/file.txt"])
            self.assertEqual(limit, 3)
            sink.write(b"abc")
            return b"", 3
        with patch.object(aa, "_run", side_effect=run):
            result = aa.access(self.config, "demo", "verify", "run/file.txt")
        self.assertEqual(result["sha256"], hashlib.sha256(b"abc").hexdigest())
        self.assertEqual(result["bytes"], 3)
        self.assertTrue(result["temporary_file_closed"])

    def test_invalid_size_and_mismatch(self):
        for size in (-1, None, True):
            raw = json.dumps({"status": "success", "size": size}).encode()
            with patch.object(aa, "_run", return_value=(raw, len(raw))) as call:
                with self.assertRaises(ValueError):
                    aa.access(self.config, "demo", "verify", "file")
                self.assertEqual(call.call_count, 1)
        raw = b'{"status":"success","size":3}'
        with patch.object(aa, "_run", side_effect=[(raw, len(raw)), (b"", 2)]):
            with self.assertRaises(ValueError):
                aa.access(self.config, "demo", "verify", "file")

    def test_large_size_not_rejected_before_transfer(self):
        size = 2 * 1024 * 1024 * 1024
        raw = json.dumps({"status": "success", "size": size}).encode()
        with patch.object(aa, "_run", side_effect=[(raw, len(raw)), (b"", 0)]) as call:
            with self.assertRaisesRegex(ValueError, "Downloaded size"):
                aa.access(self.config, "demo", "verify", "large.img")
            self.assertEqual(call.call_count, 2)
            self.assertEqual(call.call_args.args[2], size)

    def test_expected_checksum(self):
        raw = b'{"status":"success","size":3}'
        def run(argv, deadline, limit, sink=None):
            if sink is None:
                return raw, len(raw)
            sink.write(b"abc")
            return b"", 3
        with patch.object(aa, "_run", side_effect=run):
            result = aa.access(self.config, "demo", "verify", "file", hashlib.sha256(b"abc").hexdigest())
            self.assertTrue(result["sha256_matches"])
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                aa.access(self.config, "demo", "verify", "file", "0" * 64)

    def test_actual_process_bounded(self):
        cmd = [sys.executable, "-c", "print('abc', end='')"]
        self.assertEqual(aa._run(cmd, time.monotonic() + 5, 3), (b"abc", 3))
        with self.assertRaises(ValueError):
            aa._run(cmd, time.monotonic() + 5, 2)
        with self.assertRaises(TimeoutError):
            aa._run([sys.executable, "-c", "import time; time.sleep(10)"], time.monotonic() + .2, 3)
        with self.assertRaises(RuntimeError):
            aa._run([sys.executable, "-c", "raise SystemExit(1)"], time.monotonic() + 5, 3)

    def test_busy(self):
        with aa.wa.LOCK, self.assertRaises(RuntimeError):
            aa.access(self.config, "demo", "list")

    def test_unconfigured(self):
        with self.assertRaises(KeyError):
            aa.access({"workspaces": {"demo": {}}}, "demo", "list")


if __name__ == "__main__":
    unittest.main()
