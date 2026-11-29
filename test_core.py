import unittest
from core import ssh_args, mode
class Tests(unittest.TestCase):
    def test_alias(self): self.assertEqual(ssh_args('router')[-1],'router')
    def test_bad_alias(self):
        for x in ['-oProxyCommand=x','a b','a;ls','']:
            with self.assertRaises(ValueError): ssh_args(x)
