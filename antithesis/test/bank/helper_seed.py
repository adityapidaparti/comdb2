#!/usr/bin/env python3
"""Idempotent seed for the bank + register workloads.

This script runs from the workload entrypoint before `setup_complete` is
emitted, so every test command (driver, anytime, eventually) can assume the
`accounts` and `register` tables exist and are populated.

The `helper_` prefix makes Antithesis ignore this file at the test-template
layer; we invoke it explicitly from the entrypoint instead.
"""

from __future__ import annotations

import sys

from comdb2_workload.seed import seed_bank, seed_register


def main() -> int:
    bank_ok = seed_bank()
    register_ok = seed_register()
    if not bank_ok:
        print("[helper_seed] failed to seed accounts", file=sys.stderr)
    if not register_ok:
        print("[helper_seed] failed to seed register", file=sys.stderr)
    return 0 if (bank_ok and register_ok) else 1


if __name__ == "__main__":
    sys.exit(main())
