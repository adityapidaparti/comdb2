#!/usr/bin/env python3
"""Continuous bank sum-invariant probe.

`anytime_` runs concurrent with drivers and during the quiet windows that
precede `eventually_`. It picks a random node and reads the accounts table.
If the read succeeds we emit the sum + non-negative assertions. If the read
fails under fault, we return 0 silently — the parallel drivers will catch
the violation when they hit a healthy node.

Distinct from parallel_driver_read.py: this command runs even when no driver
is currently active (e.g., between fault windows), giving Antithesis a
denser stream of invariant observations.
"""

from __future__ import annotations

import sys

from antithesis.assertions import always, sometimes

from comdb2_workload import bank, rand


def main() -> int:
    host = rand.choice(bank.all_hosts())
    rr = bank.read_accounts(host=host, timeout_secs=4.0)

    if not rr.ok or len(rr.rows) != bank.NUM_ACCOUNTS:
        # Read transport failed; not informative either way, skip.
        return 0

    always(
        rr.sum_balances == bank.INITIAL_TOTAL,
        "bank.anytime.sum_balances_equals_initial_total",
        {
            "expected": bank.INITIAL_TOTAL,
            "actual": rr.sum_balances,
            "host": host,
            "rows": [(r.id, r.balance) for r in rr.rows],
        },
    )
    neg = bank.first_negative(rr.rows)
    always(
        neg is None,
        "bank.anytime.balance_non_negative",
        {
            "first_negative_id": (neg.id if neg else None),
            "first_negative_balance": (neg.balance if neg else None),
            "host": host,
        },
    )

    # Coverage marker — confirm the anytime path observed a non-seed table
    # state at some point. The proxy `min_balance < INITIAL_BALANCE` only
    # proves the table has been mutated since seed time; once any transfer
    # has reduced any balance the marker stays true forever, so this is
    # NOT evidence of concurrent active writes. Renamed accordingly so
    # future readers don't conflate it with a liveness signal for in-flight
    # drivers (workload-audit.md LOW anytime_sum_invariant.py:58).
    sometimes(
        rr.min_balance < bank.INITIAL_BALANCE,
        "bank.anytime.observed_mutated_state",
        {"min_balance": rr.min_balance, "host": host},
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
