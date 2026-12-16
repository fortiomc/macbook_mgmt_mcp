# Local configuration validation

This procedure covers generic local client configuration and offline fixtures only. It does not authorize remote access, shared resource changes, or device operations.

## Validation gates

1. Establish the intended local change, exact files, expected diff, backup, and rollback. Review the fixed action allowlist. Maintenance mode alone does not authorize a change.
2. Distinguish SSH alias expansion, DNS resolution, network reachability, authentication, and authorization. A successful offline alias check establishes only the effective client configuration for the fixture.
3. Preserve unrelated aliases, identity selection, and host key verification. Never print credentials, weaken host verification, or use an unrestricted shell action.
4. Run the offline regression checks:
   `python3 -m unittest -v test_ssh_config_fixture`
   OpenSSH is required. A skipped test is not a pass.
5. Report each gate separately. Record partial success when a tool exits successfully but reports skipped work. A passing fixture does not establish production compatibility.

## Generic resource coordination review

For a synthetic resource, define the expected ownership, expiry, cancellation, and cleanup semantics before testing. Treat unknown ownership or unreachable coordination as unverified. Keep explicit authorization separate from resource ownership. Expiry and confirmed cleanup are distinct events; a local process exit does not establish the state of any other process. Never force a takeover as part of routine acceptance.

No production endpoints, credentials, private inventory, or deployment settings belong in these fixtures.
