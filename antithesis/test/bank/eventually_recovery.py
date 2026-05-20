#!/usr/bin/env python3
"""Eventually-true terminal check for the bank workload.

`eventually_` runs with all faults paused and is terminal -- the
timeline branch will not resume after this exits. Two questions get
answered:

  1. Did the cluster recover? -- the settle loop waits for any host to
     return a coherent snapshot. If the window expires, fire
     `bank_cluster_failed_to_recover` as a liveness violation.

  2. Is the post-recovery state correct? -- once a host settles, we
     re-check the two safety invariants on the settled snapshot, then
     poll every node until they all return the identical
     (counter, accounts) tuple (`bank_all_nodes_agree`).

The two safety invariants here -- `bank_recovery_total_balance_conserved`
and `bank_recovery_no_negative_balances` -- are *the same predicates* as
`bank_total_balance_conserved` / `bank_no_negative_balances` from
`anytime_invariants.py`. They are reported as separate Antithesis
properties on purpose, so the triage report distinguishes a violation
that happened during the fault-active workload from one that happened
during the post-fault recovery transition. Anytime stops dispatching
new commands the moment `eventually_` starts, so without these
re-checks a recovery-transition violation could slip past.
"""

from __future__ import annotations

import sys
import time
from typing import Dict, List, Tuple

from antithesis.assertions import always, unreachable

from comdb2_workload import bank


SETTLE_TIMEOUT_SECS = 90
CONVERGENCE_TIMEOUT_SECS = 60
POLL_INTERVAL_SECS = 3.0


def _settled_signature(snap: bank.Snapshot) -> Tuple[int, Tuple[Tuple[int, int], ...]]:
    """Stable (counter, sorted-rowset) signature for cross-host comparison."""
    rowset = tuple(sorted((r.id, r.balance) for r in snap.accounts))
    return (snap.counter, rowset)


def main() -> int:
    deadline = time.monotonic() + SETTLE_TIMEOUT_SECS
    settled_host = ""
    settle_snap: bank.Snapshot | None = None
    last_err = ""

    while time.monotonic() < deadline:
        for host in bank.all_hosts():
            snap = bank.read_state(host=host, timeout_secs=10.0)
            if snap.ok and snap.counter > 0:
                settled_host = host
                settle_snap = snap
                break
            last_err = f"{host}: {snap.errstr or 'counter=0 or read failed'}"
        if settle_snap is not None:
            break
        time.sleep(POLL_INTERVAL_SECS)

    if settle_snap is None:
        unreachable(
            "bank_cluster_failed_to_recover",
            {
                "settle_timeout_secs": SETTLE_TIMEOUT_SECS,
                "last_err": last_err,
            },
        )
        return 1

    always(
        settle_snap.sum_balances == settle_snap.expected_total,
        "bank_recovery_total_balance_conserved",
        {
            "host": settled_host,
            "counter": settle_snap.counter,
            "expected_total": settle_snap.expected_total,
            "actual_total": settle_snap.sum_balances,
            "accounts": [(r.id, r.balance) for r in settle_snap.accounts],
        },
    )
    neg = bank.first_negative(settle_snap.accounts)
    always(
        neg is None,
        "bank_recovery_no_negative_balances",
        {
            "host": settled_host,
            "counter": settle_snap.counter,
            "first_negative_id": (neg.id if neg else None),
            "first_negative_balance": (neg.balance if neg else None),
        },
    )

    # All-nodes-converge: poll every host until they agree on (counter, rowset).
    # The full sorted rowset is in the signature, not just sum -- two nodes
    # could agree on sum but disagree on per-row balances, and that's the
    # bug we want to surface here.
    convergence_deadline = time.monotonic() + CONVERGENCE_TIMEOUT_SECS
    converged = False
    last_snapshot: Dict[str, Tuple[int, List[Tuple[int, int]]]] = {}

    while time.monotonic() < convergence_deadline:
        snapshot: Dict[str, Tuple[int, List[Tuple[int, int]]]] = {}
        all_reachable = True
        for host in bank.all_hosts():
            snap = bank.read_state(host=host, timeout_secs=5.0)
            if not snap.ok or snap.counter <= 0:
                all_reachable = False
                snapshot[host] = (0, [])
                continue
            snapshot[host] = (
                snap.counter,
                sorted((r.id, r.balance) for r in snap.accounts),
            )
        last_snapshot = snapshot
        if all_reachable:
            distinct = {(c, tuple(rs)) for (c, rs) in snapshot.values()}
            if len(distinct) == 1:
                converged = True
                break
        time.sleep(POLL_INTERVAL_SECS)

    always(
        converged,
        "bank_all_nodes_agree",
        {
            "snapshot": last_snapshot,
        },
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
