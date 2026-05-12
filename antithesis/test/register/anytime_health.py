#!/usr/bin/env python3
"""Anytime cluster availability probe (register template; mirror of bank's)."""

from __future__ import annotations

import sys

from comdb2_workload.cdb2 import cdb2sql

from antithesis.assertions import reachable


def main() -> int:
    r = cdb2sql("select 1", timeout_secs=4.0)
    if r.ok:
        reachable(
            "anytime.register_cluster_responds_to_select_1",
            {"stdout": r.stdout.strip()},
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
