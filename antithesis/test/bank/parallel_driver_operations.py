#!/usr/bin/env python3
"""Bank parallel driver: concurrent create/delete/transfer operations.

Antithesis dispatches this repeatedly during a timeline, with multiple
copies running concurrently. Each invocation issues `OPS_PER_BATCH`
randomly-selected operations, each as its own SERIALIZABLE transaction.
No assertions live here -- this is the workload generator. The invariant
checks fire from `anytime_invariants.py` (continuous) and
`eventually_recovery.py` (post-fault). The driver's only job is to
produce concurrent activity for the fuzzer to explore.

Each op is invariant-preserving by construction:
  - transfer: zero-sum via case-when UPDATE guarded by source-has-funds.
  - create: counter += 1 AND insert account with INITIAL_BALANCE,
    atomically -- both sides of `sum == counter * INITIAL_BALANCE` shift
    by INITIAL_BALANCE.
  - delete: drain source into recipient (zero-sum), then delete source.
    Counter unchanged; sum unchanged.
"""

from __future__ import annotations

import sys

from comdb2_workload import bank, rand


OPS_PER_BATCH = 4
P_CREATE = 0.10
P_DELETE = 0.05
# Cumulative thresholds against a [0, 100) integer roll.
_CREATE_CUTOFF = int(P_CREATE * 100)
_DELETE_CUTOFF = _CREATE_CUTOFF + int(P_DELETE * 100)


def _pick_op() -> str:
    roll = rand.randint(0, 99)
    if roll < _CREATE_CUTOFF:
        return "create"
    if roll < _DELETE_CUTOFF:
        return "delete"
    return "transfer"


def _different_randint(lo: int, hi: int, exclude: int) -> int:
    """Pick an int in [lo, hi) (Python half-open) distinct from `exclude`."""
    if hi - lo <= 1:
        return exclude
    while True:
        n = rand.randint(lo, hi - 1)
        if n != exclude:
            return n


def _do_transfer(host: str, total_accounts: int) -> bank.OpResult:
    if total_accounts < 2:
        return bank.OpResult(ok=True, skipped=True, op="transfer")
    src = rand.randint(0, total_accounts - 1)
    dst = _different_randint(0, total_accounts, exclude=src)
    amount = rand.randint(1, bank.MAX_TRANSFER)
    return bank.transfer(host=host, src=src, dst=dst, amount=amount)


def _do_delete(host: str, total_accounts: int) -> bank.OpResult:
    if total_accounts < 2:
        return bank.OpResult(ok=True, skipped=True, op="delete")
    src = rand.randint(0, total_accounts - 1)
    recipient = _different_randint(0, total_accounts, exclude=src)
    return bank.delete_account(host=host, src=src, recipient=recipient)


def driver() -> int:
    host = rand.choice(bank.all_hosts())

    # One quick read to learn the current account-id range. If this read
    # fails under fault we just skip ops this invocation -- another
    # driver copy will pick up the slack.
    snap = bank.read_state(host=host, timeout_secs=4.0)
    if not snap.ok:
        return 0
    total_accounts = snap.counter
    if total_accounts <= 0:
        # First-seed not yet observable on this host; skip silently.
        return 0

    for _ in range(OPS_PER_BATCH):
        op = _pick_op()
        if op == "create":
            bank.create_account(host=host)
        elif op == "delete":
            _do_delete(host=host, total_accounts=total_accounts)
        else:
            _do_transfer(host=host, total_accounts=total_accounts)
        # Refresh the local view if the counter could have moved. We
        # don't strictly need to -- transient mismatch just means an
        # extra SKIP -- but cheap.
        if op == "create":
            total_accounts += 1
    return 0


if __name__ == "__main__":
    sys.exit(driver())
