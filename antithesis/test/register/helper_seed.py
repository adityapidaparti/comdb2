#!/usr/bin/env python3
"""Idempotent seed for the register workload.

Invoked from `workload-entrypoint.sh` before `setup_complete`. The
`helper_` prefix keeps Antithesis from dispatching this as a test
command. Bank seeding is handled by `bank/first_seed.py` (a `first_`
command in the bank test template); this helper covers register only.
"""

from __future__ import annotations

import sys

from comdb2_workload.seed import seed_register


def main() -> int:
    if not seed_register():
        print("[helper_seed] failed to seed register", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
