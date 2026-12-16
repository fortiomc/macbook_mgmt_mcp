"""Offline fixture-only wrapper contract. Not a production CLI adapter."""
from dataclasses import dataclass
import json
from pathlib import Path
import subprocess
import sys

MAX_OUTPUT = 8192
METHODS = frozenset({'inspect', 'overview'})


@dataclass(frozen=True)
class Result:
    status: str
    data: dict | None = None


class FixtureWrapper:
    def __init__(self, fixture: Path, validated: dict[str, tuple[str, str]], timeout=2.0):
        self.fixture = fixture
        self.validated = dict(validated)
        self.timeout = timeout

    def _call(self, method):
        # Only the bundled offline fixture can be executed; no external CLI path.
        try:
            result = subprocess.run(
                [sys.executable, '-I', '-S', str(Path(__file__).with_name('fixture_cli.py')),
                 str(self.fixture), method], capture_output=True,
                stdin=subprocess.DEVNULL, timeout=self.timeout, check=True)
            if len(result.stdout) > MAX_OUTPUT:
                return None
            obj = json.loads(result.stdout)
            return obj if isinstance(obj, dict) else None
        except (OSError, subprocess.SubprocessError, ValueError, UnicodeError):
            return None

    def run(self, method, *, session=None):
        if method not in METHODS:
            return Result('blocked')
        descriptor = self._call('describe')
        if descriptor is None:
            return Result('unknown')
        caps = descriptor.get('capabilities')
        if not isinstance(caps, dict):
            return Result('blocked')
        expected = self.validated.get(method)
        revision = descriptor.get('revision')
        if expected is None or (revision, caps.get(method)) != expected:
            return Result('blocked')
        response = self._call(method)
        if response is None or response.get('revision') != revision or response.get('schema') != expected[1]:
            return Result('unknown')
        if method == 'overview':
            count = response.get('count')
            return Result('ok', {'count': count}) if type(count) is int and count >= 0 else Result('unknown')
        # The fixture supplies authoritative state. We reject contradictory or
        # malformed observations; we never acquire, renew, release, or retry.
        if not {'state', 'holder', 'deadline', 'metadata_holder'} <= response.keys():
            return Result('unknown')
        state = response.get('state')
        holder = response.get('holder')
        deadline = response.get('deadline')
        metadata_holder = response.get('metadata_holder')
        if state == 'free':
            if any(v is not None for v in (holder, deadline, metadata_holder)):
                return Result('unknown')
            return Result('ok', {'state': 'free', 'owned': False})
        if state not in ('held', 'expired_held') or not isinstance(holder, str) or not holder.strip():
            return Result('unknown')
        if type(deadline) is not int or deadline <= 0 or metadata_holder != holder:
            return Result('unknown')
        return Result('ok', {'state': state, 'owned': state == 'held' and session == holder})
