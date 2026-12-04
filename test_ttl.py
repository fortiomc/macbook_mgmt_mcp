import tempfile, pathlib, json, unittest
from unittest.mock import patch
import core
class TTLTests(unittest.TestCase):
    def test_ttl(self):
        with tempfile.TemporaryDirectory() as d, patch.object(core,'ROOT',pathlib.Path(d)), patch.object(core.time,'time',return_value=1000):
            p=pathlib.Path(d)/'mode.json'
            self.assertEqual(core.mode(),'readonly')
            p.write_text(json.dumps(dict(mode='maintenance',expires=1001)))
            self.assertEqual(core.mode(),'maintenance')
            p.write_text(json.dumps(dict(mode='maintenance',expires=1000)))
            self.assertEqual(core.mode(),'readonly')
            p.write_text('broken')
            self.assertEqual(core.mode(),'readonly')

    def test_invalid_and_overlong_leases(self):
        with tempfile.TemporaryDirectory() as d, patch.object(core,'ROOT',pathlib.Path(d)), patch.object(core.time,'time',return_value=1000):
            p = pathlib.Path(d) / 'mode.json'
            for expires in [True, None, "1001", float("inf"), float("nan"), 29801, 999, 1000, 10**400]:
                with self.subTest(expires=expires):
                    p.write_text(json.dumps(dict(mode='maintenance', expires=expires)))
                    self.assertEqual(core.mode(), 'readonly')
            p.write_text(json.dumps(dict(mode='maintenance', expires=29800)))
            self.assertEqual(core.mode(), 'maintenance')
            p.write_text(json.dumps(dict(mode='readonly', expires=29800)))
            self.assertEqual(core.mode(), 'readonly')

class LocalModeCLITests(unittest.TestCase):
    def setUp(self):
        import mode_cli
        self.cli = mode_cli
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = pathlib.Path(self.folder.name)
        root_patch = patch.object(core, 'ROOT', self.root)
        root_patch.start()
        self.addCleanup(root_patch.stop)
        self.clock = patch.object(core.time, 'time', return_value=1000)
        self.now = self.clock.start()
        self.addCleanup(self.clock.stop)
        self.file = self.root / 'mode.json'

    def invoke(self, *args):
        import contextlib, io
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = self.cli.main(list(args))
        return rc, out.getvalue(), err.getvalue()

    def test_default_eight_hours_and_expiry(self):
        rc, out, _ = self.invoke('maintenance')
        self.assertEqual(rc, 0)
        self.assertIn('remaining 8h 00m 00s', out)
        self.assertEqual(json.loads(self.file.read_text())['expires'], 29800)
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.now.return_value = 29799
        self.assertEqual(core.mode(), 'maintenance')
        self.now.return_value = 29800
        self.assertEqual(core.mode(), 'readonly')
        self.assertEqual(self.invoke()[1], 'readonly\n')

    def test_explicit_duration_and_renewal(self):
        self.assertEqual(self.invoke('maintenance','60')[0],0)
        self.assertEqual(json.loads(self.file.read_text())['expires'],4600)
        self.now.return_value = 1200
        self.assertEqual(self.invoke('maintenance','1')[0],0)
        self.assertEqual(json.loads(self.file.read_text())['expires'],1260)
        self.now.return_value = 1260
        self.assertEqual(core.mode(),'readonly')

    def test_invalid_does_not_grant_or_modify(self):
        for args in [('maintenance','0'),('maintenance','481'),('maintenance','-1'),('maintenance','1.5'),('maintenance','abc'),('maintenance','60','extra'),('readonly','extra'),('invalid',)]:
            self.assertEqual(self.invoke(*args)[0],2)
            self.assertFalse(self.file.exists())
        self.invoke('maintenance','60')
        before = self.file.read_bytes()
        self.assertEqual(self.invoke('maintenance','999')[0],2)
        self.assertEqual(self.file.read_bytes(),before)

    def test_readonly_revokes(self):
        self.invoke('maintenance','480')
        self.assertEqual(core.mode(),'maintenance')
        self.assertEqual(self.invoke('readonly')[0],0)
        self.assertFalse(self.file.exists())
        self.assertEqual(core.mode(),'readonly')
        self.assertEqual(self.invoke('readonly')[0],0)
