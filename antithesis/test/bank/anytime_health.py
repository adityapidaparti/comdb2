#!/usr/bin/env python3
"""Anytime cluster availability probe (bank template).

Antithesis re-dispatches `anytime_*` commands continuously, including during
active fault injection (partition / kill / clock skew). A `select 1` failure
under fault is *expected* — it just means we hit a partitioned or restarting
node. Return 0 in either case so Antithesis's per-command exit-code property
(`Always: Commands finish with zero exit code`) doesn't fire on transient
unavailability we already model as faults.

The `Reachable` assertion fires only when the cluster genuinely answers,
which is the useful signal — we still want to know the cluster *did*
respond at some point.
"""

from __future__ import annotations

import sys

from comdb2_workload.cdb2 import cdb2sql

from antithesis.assertions import reachable


def main() -> int:
    r = cdb2sql("select 1", timeout_secs=4.0)
    if r.ok:
        reachable(
            "anytime.bank_cluster_responds_to_select_1",
            {"stdout": r.stdout.strip()},
        )
    # Always exit 0 — failure here is fault-induced and not a workload bug.
    return 0


if __name__ == "__main__":
    sys.exit(main())
