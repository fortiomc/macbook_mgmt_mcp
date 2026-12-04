# v0.3.2 — bounded local maintenance duration

- Local CLI default 480 minutes (8 hours), explicit integer duration 1–480.
- Display local expiry and remaining time without renewing the lease.
- Private atomic lease file; reject malformed, non-finite, expired and overlong grants.
- Readonly, stop and restart continue to revoke maintenance. Existing session cleanup,
  SSH command timeouts, audit and local-only authorization remain unchanged.
- No new MCP tools or remote mode changes. Running one-shot commands may continue
  after expiry; an 8-hour grant increases exposure compared with the previous 15 minutes.
- Upgrade locally with `git pull --ff-only`, `./devmcp restart`, then explicitly
  `./devmcp mode maintenance` if needed. Restart is necessary for the server-side
  validator; no reinstallation or connector schema refresh required.
