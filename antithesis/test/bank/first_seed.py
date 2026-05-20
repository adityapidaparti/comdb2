#!/usr/bin/env python3
"""First-command bank seed.

Antithesis runs `first_` commands once per timeline after setup_complete
and before any driver dispatches, with no faults injected. We use it to
ensure the accounts + counter tables exist and the initial accounts are
present. `seed_bank` is idempotent, so re-runs on restart are safe.
"""

from __future__ import annotations

import sys

from comdb2_workload.seed import seed_bank


def main() -> int:
    ok = seed_bank()
    if not ok:
        print("[first_seed] bank seeding failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
