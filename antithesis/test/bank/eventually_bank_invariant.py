#!/usr/bin/env python3
"""Eventually-true terminal check for the bank workload.

`eventually_` runs with all faults paused and is terminal — the timeline
branch will not resume after this exits. We use it to verify that, once the
system has had a quiet period to stabilize, the bank invariants converge to
the expected state. The retry loop here exists because:

  - Killed nodes are restored when faults stop, but they take time to come
    back coherent.
  - In-flight verify-retries may take a bound to drain.

Properties exercised:
- bank-balance-sum-invariant — terminal observation (after recovery).
- bank-balance-non-negative — terminal observation.
- coherency-lease-read-after-write — final reads on every node should
  agree, since coherency was reached during the quiet period.
"""

from __future__ import annotations

import sys
import time

from antithesis.assertions import always, reachable, sometimes, unreachable

from comdb2_workload import bank


# Settle window is 90s. Generous because Antithesis stops faults but
# containers may still need to elect a master / catch up before reads
# succeed. This was raised to 240 in earlier runs when election-side SEGVs
# (sqlenginepool refcount race; watchdog false-positive aborts) cascaded
# restart loops past the 90s budget. With ea59b87e4 (sqlenginepool refcount
# fix) and 04d97e91f (watchdog tolerance) in tree, 90 should suffice.
# Re-bump if `bank.eventually.cluster_failed_to_settle_within_window`
# reappears in a future run.
SETTLE_TIMEOUT_SECS = 90
POLL_INTERVAL_SECS = 3.0


def main() -> int:
    deadline = time.monotonic() + SETTLE_TIMEOUT_SECS
    last_err: str = ""
    settled = False
    settle_host: str = ""
    settle_rr = None

    # Wait until ANY host reads back NUM_ACCOUNTS rows successfully.
    while time.monotonic() < deadline:
        for host in bank.all_hosts():
            rr = bank.read_accounts(host=host, timeout_secs=10.0)
            if rr.ok and len(rr.rows) == bank.NUM_ACCOUNTS:
                settled = True
                settle_host = host
                settle_rr = rr
                break
            last_err = f"{host}: {rr.errstr or 'wrong row count'}"
        if settled:
            break
        time.sleep(POLL_INTERVAL_SECS)

    reachable(
        "bank.eventually.cluster_settled" if settled else "bank.eventually.cluster_did_not_settle",
        {"host": settle_host, "last_err": last_err},
    )

    if not settled or settle_rr is None:
        # Liveness violation — the cluster did not converge during the quiet
        # window. The settle-failure branch should be unreachable in a
        # healthy run; surface it as `Unreachable` so a single observation
        # is reported as a finding.
        unreachable(
            "bank.eventually.cluster_failed_to_settle_within_window",
            {"settle_timeout_secs": SETTLE_TIMEOUT_SECS, "last_err": last_err},
        )
        return 1

    # Sum invariant after settle.
    always(
        settle_rr.sum_balances == bank.INITIAL_TOTAL,
        "bank.eventually.sum_balances_equals_initial_total",
        {
            "expected": bank.INITIAL_TOTAL,
            "actual": settle_rr.sum_balances,
            "host": settle_host,
            "rows": [(r.id, r.balance) for r in settle_rr.rows],
        },
    )
    neg = bank.first_negative(settle_rr.rows)
    always(
        neg is None,
        "bank.eventually.balance_non_negative",
        {
            "first_negative_id": (neg.id if neg else None),
            "first_negative_balance": (neg.balance if neg else None),
            "host": settle_host,
        },
    )

    # Now confirm all 5 nodes converge — every node, once it serves a read,
    # must report the same state, all read at roughly the same moment.
    #
    # Audit (workload-audit.md MEDIUM eventually_bank_invariant.py:113)
    # flagged the previous "pin first canonical, poll others against it"
    # logic as brittle: the first host's snapshot is frozen, so if other
    # nodes converge to a later valid state (also sum=1000, all >= 0,
    # but a different transfer distribution), they look "divergent"
    # forever. Instead we poll ALL hosts together and check for a moment
    # when every reachable host returns the SAME rowset. As long as
    # sum/non-negative is right, any consistent rowset counts as
    # convergent.
    CONVERGENCE_TIMEOUT_SECS = 60
    convergence_deadline = time.monotonic() + CONVERGENCE_TIMEOUT_SECS
    converged = False
    last_snapshot: dict[str, list[tuple[int, int]]] = {}
    while time.monotonic() < convergence_deadline:
        snapshot: dict[str, list[tuple[int, int]]] = {}
        all_reachable = True
        for host in bank.all_hosts():
            rr = bank.read_accounts(host=host, timeout_secs=5.0)
            if not rr.ok or len(rr.rows) != bank.NUM_ACCOUNTS:
                all_reachable = False
                snapshot[host] = []
                continue
            snapshot[host] = sorted([(r.id, r.balance) for r in rr.rows])
        last_snapshot = snapshot
        if all_reachable:
            distinct = {tuple(rows) for rows in snapshot.values()}
            if len(distinct) == 1:
                converged = True
                break
        time.sleep(POLL_INTERVAL_SECS)

    always(
        converged,
        "bank.eventually.all_nodes_converge",
        {
            "snapshot": last_snapshot,
        },
    )

    return 0


if __name__ == "__main__":
    sys.exit(main())
