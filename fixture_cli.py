"""Isolated scripted CLI fixture. No network, credentials, or real resources."""
import json
import sys
import time
from pathlib import Path


def main():
    spec = json.loads(Path(sys.argv[1]).read_text())
    method = sys.argv[2]
    if method == 'describe':
        print(json.dumps(spec['descriptor']))
        return
    if method not in ('inspect', 'overview'):
        raise SystemExit(2)
    # Append only test invocation names, not raw output.
    with Path(sys.argv[1]).with_suffix('.calls').open('a') as f:
        f.write(method + '\n')
    action = spec.get(method, {})
    if action.get('timeout'):
        time.sleep(10)
    if action.get('error'):
        print('synthetic failure', file=sys.stderr)
        raise SystemExit(1)
    if action.get('malformed'):
        print('not JSON')
        return
    print(json.dumps(action.get('response')))

if __name__ == '__main__':
    main()
