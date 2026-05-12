#!/usr/bin/env python3
"""Bank parallel read-only driver.

A pure read driver complements the transfer driver — it reaches for the same
sum / non-negative invariants but from a different code path (no writes
queued in this txn, just SERIALIZABLE-snapshotted reads). Running both as
parallel drivers means a partition that breaks the read path (e.g. a coherency
lease bug) can be caught by *this* driver even when the transfer driver
happens to land on a healthy node.

Properties exercised:
- bank-balance-sum-invariant — the read-side check.
- bank-balance-non-negative — same.

The assertion messages here intentionally differ from the transfer driver's
("read_only" prefix) so triage can tell which driver observed the violation.
"""

from __future__ import annotations

import sys

from antithesis.assertions import always, sometimes

from comdb2_workload import bank, rand


READS_PER_INVOCATION = 3
TIMEOUT_SECS = 5.0


def driver() -> int:
    observed_ok = 0
    observed_failure = 0

    for _ in range(READS_PER_INVOCATION):
        host = rand.choice(bank.all_hosts())
        rr = bank.read_accounts(host=host, timeout_secs=TIMEOUT_SECS)

        if not rr.ok or len(rr.rows) != bank.NUM_ACCOUNTS:
            observed_failure += 1
            continue

        observed_ok += 1

        always(
            rr.sum_balances == bank.INITIAL_TOTAL,
            "bank.read_only.sum_balances_equals_initial_total",
            {
                "expected": bank.INITIAL_TOTAL,
                "actual": rr.sum_balances,
                "read_host": host,
                "rows": [(r.id, r.balance) for r in rr.rows],
            },
        )

        neg = bank.first_negative(rr.rows)
        always(
            neg is None,
            "bank.read_only.balance_non_negative",
            {
                "first_negative_id": (neg.id if neg else None),
                "first_negative_balance": (neg.balance if neg else None),
                "read_host": host,
            },
        )

    # Confirm the read path actually returned rows during this run; required
    # so the Always assertions above don't satisfy vacuously when every
    # batch happens to land on a partitioned host.
    sometimes(
        observed_ok > 0,
        "bank.read_only.observed_consistent_read",
        {"ok": observed_ok, "fail": observed_failure},
    )
    return 0


if __name__ == "__main__":
    sys.exit(driver())
