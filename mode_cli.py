"""Local-only maintenance lease CLI. Not exposed as an MCP tool."""
import datetime
import json
import math
import os
import re
import sys
import tempfile
import time

import core


def show_mode():
    now = time.time()
    expires = core.maintenance_expiry(now)
    if expires is None:
        print("readonly")
        return
    remaining = math.ceil(expires - now)
    local = datetime.datetime.fromtimestamp(expires).astimezone().isoformat(timespec="seconds")
    print(f"maintenance | remaining {remaining // 3600}h {(remaining % 3600) // 60:02d}m {remaining % 60:02d}s | expires {local}")


def grant(minutes):
    if type(minutes) is not int or not 1 <= minutes <= core.MAX_MAINTENANCE_MINUTES:
        raise ValueError("Maintenance duration must be 1..480 minutes")
    # mkstemp creates a private 0600 file; atomic replacement avoids partial JSON
    # and does not follow an existing mode.json symlink.
    fd, temporary = tempfile.mkstemp(prefix=".mode-", suffix=".tmp", dir=core.ROOT)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump({"mode": "maintenance", "expires": time.time() + minutes * 60}, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, core.ROOT / "mode.json")
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main(args=None):
    args = sys.argv[1:] if args is None else args
    if not args:
        show_mode()
        return 0
    if args == ["readonly"]:
        (core.ROOT / "mode.json").unlink(missing_ok=True)
        show_mode()
        return 0
    if args[0] == "maintenance" and len(args) <= 2:
        if len(args) == 1:
            minutes = core.DEFAULT_MAINTENANCE_MINUTES
        elif re.fullmatch(r"[1-9][0-9]{0,2}", args[1]):
            minutes = int(args[1])
        else:
            minutes = 0
        if 1 <= minutes <= core.MAX_MAINTENANCE_MINUTES:
            grant(minutes)
            show_mode()
            return 0
    print("Usage: devmcp mode [readonly | maintenance [1..480 minutes]]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
