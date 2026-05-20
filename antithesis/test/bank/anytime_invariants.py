#!/usr/bin/env python3
"""Continuous bank-invariant probe.

`anytime_` runs concurrent with drivers and during the quiet windows
that precede `eventually_`. Each invocation picks a random host and
reads (counter + accounts) atomically; if the read succeeds we fire the
two safety assertions. Reads that fail under fault are silent -- the
parallel drivers and other anytime instances will sample again.

This is the *sole* site for the money-conservation and no-overdraft
checks during the driving phase. The transfer driver is intentionally
silent so the workload can run at maximum throughput; the recovery
command (`eventually_recovery.py`) re-checks these same two invariants
on the post-fault stabilized state, since anytime stops dispatching
once eventually starts.
"""

from __future__ import annotations

import sys

from antithesis.assertions import always

from comdb2_workload import bank, rand


READS_PER_INVOCATION = 3
TIMEOUT_SECS = 4.0


def main() -> int:
    for _ in range(READS_PER_INVOCATION):
        host = rand.choice(bank.all_hosts())
        snap = bank.read_state(host=host, timeout_secs=TIMEOUT_SECS)
        if not snap.ok or snap.counter <= 0:
            # Transient -- pre-seed or fault-induced. Skip silently.
            continue

        always(
            snap.sum_balances == snap.expected_total,
            "bank_total_balance_conserved",
            {
                "host": host,
                "counter": snap.counter,
                "expected_total": snap.expected_total,
                "actual_total": snap.sum_balances,
                "accounts": [(r.id, r.balance) for r in snap.accounts],
            },
        )

        neg = bank.first_negative(snap.accounts)
        always(
            neg is None,
            "bank_no_negative_balances",
            {
                "host": host,
                "counter": snap.counter,
                "first_negative_id": (neg.id if neg else None),
                "first_negative_balance": (neg.balance if neg else None),
            },
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
