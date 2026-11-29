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
