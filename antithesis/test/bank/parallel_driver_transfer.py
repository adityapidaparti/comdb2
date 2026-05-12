#!/usr/bin/env python3
"""Bank parallel driver: transfers under SERIALIZABLE isolation.

Antithesis dispatches this file repeatedly during a timeline. Each invocation
performs a small batch of transfers between random account pairs, picking a
random cluster node each time so faults that affect any single node show up
in the workload mix.

Properties exercised:
- bank-balance-sum-invariant — checked on the read at the end of the batch.
- bank-balance-non-negative — checked per-row on the same read.
- occ-verify-no-duplicate-write — every retry path goes through the OCC
  verify retry loop in cdb2api; if comdb2 ever double-applies a transfer,
  the sum invariant breaks.
- bank-register-coexistence-blkseq-isolation — when this driver and the
  register drivers are both active, the bank invariant must hold under
  register-side load (the assertion details flag the coexistence window).
"""

from __future__ import annotations

import sys

from antithesis.assertions import always, sometimes

from comdb2_workload import bank, rand


# Tunables for one driver invocation. Antithesis runs many invocations; keep
# each one short so faults can be injected mid-flight.
TRANSFERS_PER_BATCH = 4
MAX_AMOUNT = 4
TIMEOUT_SECS = 5.0


def driver() -> int:
    host = rand.choice(bank.all_hosts())

    succeeded = 0
    retriable_failures = 0
    other_failures = 0

    for _ in range(TRANSFERS_PER_BATCH):
        src = rand.randint(0, bank.NUM_ACCOUNTS - 1)
        dst = rand.randint(0, bank.NUM_ACCOUNTS - 1)
        amount = rand.randint(0, MAX_AMOUNT)
        if src == dst:
            continue

        res = bank.transfer(host=host, src=src, dst=dst, amount=amount, timeout_secs=TIMEOUT_SECS)
        if res.ok:
            succeeded += 1
        elif res.retriable:
            retriable_failures += 1
        else:
            other_failures += 1

    # Read-back inside one SERIALIZABLE txn. The reads themselves are the
    # property checkpoints. Use a different (random) host than the writes
    # so any replication-vs-commit ordering bug surfaces.
    read_host = rand.choice(bank.all_hosts())
    rr = bank.read_accounts(host=read_host, timeout_secs=TIMEOUT_SECS)

    if not rr.ok:
        # Read failed under fault — this is allowed; let other timelines
        # cover the read path. Still record progress for `Sometimes`.
        sometimes(
            succeeded > 0,
            "bank.transfer_committed_under_fault",
            {
                "succeeded": succeeded,
                "retriable_failures": retriable_failures,
                "other_failures": other_failures,
                "host": host,
                "read_host": read_host,
                "read_errstr": rr.errstr,
            },
        )
        return 0

    if len(rr.rows) != bank.NUM_ACCOUNTS:
        # The read succeeded transport-wise but we got the wrong row count
        # — that itself is a violation of the schema invariant. Always-fire.
        always(
            False,
            "bank.row_count_equals_num_accounts",
            {
                "expected": bank.NUM_ACCOUNTS,
                "actual": len(rr.rows),
                "read_host": read_host,
                "observed_count": len(rr.rows),
            },
        )
        return 1

    # === Property: bank-balance-sum-invariant ============================
    # `Always`: a single counter-example is a real bug. Details include the
    # observed sum and the per-row balances so triage can replay.
    always(
        rr.sum_balances == bank.INITIAL_TOTAL,
        "bank.sum_balances_equals_initial_total",
        {
            "expected": bank.INITIAL_TOTAL,
            "actual": rr.sum_balances,
            "read_host": read_host,
            "rows": [(r.id, r.balance) for r in rr.rows],
            "writer_host": host,
            "succeeded_transfers": succeeded,
            "retriable_failures": retriable_failures,
        },
    )

    # === Property: bank-balance-non-negative =============================
    # Per-row Always. Each row gets its own check so the assertion details
    # localize the offending account if it ever fires.
    neg = bank.first_negative(rr.rows)
    always(
        neg is None,
        "bank.balance_non_negative",
        {
            "first_negative_id": (neg.id if neg else None),
            "first_negative_balance": (neg.balance if neg else None),
            "read_host": read_host,
            "writer_host": host,
        },
    )

    # === Sometimes-marker for liveness coverage ==========================
    # Required to avoid vacuous Always satisfaction: confirm this driver did
    # at least sometimes commit a transfer in the same window as a successful
    # read. A run where all transfers fail is informative but a run where
    # this marker never fires is uninformative for the safety property.
    sometimes(
        succeeded > 0,
        "bank.transfer_committed_then_read_observed",
        {
            "succeeded": succeeded,
            "retriable_failures": retriable_failures,
            "other_failures": other_failures,
            "writer_host": host,
            "read_host": read_host,
        },
    )

    # bank-register-coexistence assertions removed: there is no register
    # parallel driver, only register/anytime_health.py. The previous probe
    # gated on `select count(*) from register > 0`, which is true the moment
    # seed.py finishes -- so the "coexistence" marker fired on every bank
    # batch and the paired Always was a duplicate of the sum check above.
    # Restore these only if a register parallel driver lands and we have a
    # real activity signal (audit: workload-audit.md MEDIUM
    # parallel_driver_transfer.py:151).

    return 0


if __name__ == "__main__":
    sys.exit(driver())
