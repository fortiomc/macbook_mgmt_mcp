import json
from pathlib import Path
import tempfile
import unittest
from synthetic_wrapper import FixtureWrapper, Result


class ContractTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / 'fixture.json'
        self.spec = {'descriptor': {'revision': 'r1', 'capabilities': {'inspect': 'v1', 'overview': 'v1'}},
                     'inspect': {'response': {'revision': 'r1', 'schema': 'v1', 'state': 'held',
                                              'holder': 'a', 'deadline': 200, 'metadata_holder': 'a'}},
                     'overview': {'response': {'revision': 'r1', 'schema': 'v1', 'count': 1}}}
        self.validated = {'inspect': ('r1', 'v1'), 'overview': ('r1', 'v1')}
        self.wrapper = FixtureWrapper(self.path, self.validated)
        self.save()

    def save(self):
        self.path.write_text(json.dumps(self.spec))

    def calls(self):
        p = self.path.with_suffix('.calls')
        return p.read_text().splitlines() if p.exists() else []

    def test_supported_contract(self):
        self.assertEqual(self.wrapper.run('inspect', session='a'), Result('ok', {'state': 'held', 'owned': True}))
        self.assertEqual(self.calls(), ['inspect'])

    def test_independent_session(self):
        self.assertFalse(self.wrapper.run('inspect', session='b').data['owned'])

    def test_unknown_revision_blocks_before_operation(self):
        self.spec['descriptor']['revision'] = 'r2'; self.save()
        self.assertEqual(self.wrapper.run('inspect').status, 'blocked')
        self.assertEqual(self.calls(), [])

    def test_independent_capability_survives_incompatibility(self):
        self.spec['descriptor']['capabilities']['inspect'] = 'v2'; self.save()
        self.assertEqual(self.wrapper.run('inspect').status, 'blocked')
        self.assertEqual(self.wrapper.run('overview'), Result('ok', {'count': 1}))
        self.assertEqual(self.calls(), ['overview'])

    def test_per_function_validation_after_revision_change(self):
        self.spec['descriptor']['revision'] = 'r2'
        self.spec['overview']['response']['revision'] = 'r2'; self.save()
        w = FixtureWrapper(self.path, {'inspect': ('r1', 'v1'), 'overview': ('r2', 'v1')})
        self.assertEqual(w.run('inspect').status, 'blocked')
        self.assertEqual(w.run('overview').status, 'ok')

    def test_revision_changed_between_probe_and_response(self):
        self.spec['inspect']['response']['revision'] = 'r2'; self.save()
        self.assertEqual(self.wrapper.run('inspect').status, 'unknown')
        self.assertEqual(self.calls(), ['inspect'])

    def test_schema_mismatch(self):
        self.spec['inspect']['response']['schema'] = 'v2'; self.save()
        self.assertEqual(self.wrapper.run('inspect').status, 'unknown')

    def test_expired_stays_held(self):
        self.spec['inspect']['response']['state'] = 'expired_held'; self.save()
        self.assertEqual(self.wrapper.run('inspect', session='a'), Result('ok', {'state': 'expired_held', 'owned': False}))

    def test_missing_or_invalid_deadline(self):
        for deadline in (None, False, '200', -1):
            with self.subTest(deadline=deadline):
                self.spec['inspect']['response']['deadline'] = deadline; self.save()
                self.assertEqual(self.wrapper.run('inspect', session='a').status, 'unknown')

    def test_wrong_metadata_holder(self):
        self.spec['inspect']['response']['metadata_holder'] = 'b'; self.save()
        self.assertEqual(self.wrapper.run('inspect', session='a').status, 'unknown')

    def test_contradictory_free_state(self):
        self.spec['inspect']['response']['state'] = 'free'; self.save()
        self.assertEqual(self.wrapper.run('inspect').status, 'unknown')

    def test_missing_fields_not_free(self):
        self.spec['inspect']['response'] = {'revision': 'r1', 'schema': 'v1', 'state': 'free'}; self.save()
        self.assertEqual(self.wrapper.run('inspect').status, 'unknown')

    def test_explicit_free_readback(self):
        self.spec['inspect']['response'].update(state='free', holder=None, deadline=None, metadata_holder=None); self.save()
        self.assertEqual(self.wrapper.run('inspect'), Result('ok', {'state': 'free', 'owned': False}))

    def test_unavailable_no_retry(self):
        self.spec['inspect']['error'] = True; self.save()
        self.assertEqual(self.wrapper.run('inspect').status, 'unknown')
        self.assertEqual(self.calls(), ['inspect'])

    def test_timeout_no_retry(self):
        self.spec['inspect']['timeout'] = True; self.save()
        self.assertEqual(self.wrapper.run('inspect').status, 'unknown')
        self.assertEqual(self.calls(), ['inspect'])

    def test_malformed_response(self):
        self.spec['inspect']['malformed'] = True; self.save()
        self.assertEqual(self.wrapper.run('inspect').status, 'unknown')

    def test_unsupported_method_never_invoked(self):
        self.assertEqual(self.wrapper.run('anything').status, 'blocked')
        self.assertEqual(self.calls(), [])

    def test_unknown_state(self):
        self.spec['inspect']['response']['state'] = 'unexpected'; self.save()
        self.assertEqual(self.wrapper.run('inspect').status, 'unknown')

    def test_descriptor_unavailable(self):
        self.path.unlink()
        self.assertEqual(self.wrapper.run('inspect').status, 'unknown')
        self.assertEqual(self.calls(), [])

if __name__ == '__main__':
    unittest.main()
