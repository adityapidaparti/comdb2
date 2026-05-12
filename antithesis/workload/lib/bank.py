"""Bank workload helpers used by the parallel drivers.

Mirrors `tests/tools/linearizable/jepsen/src/comdb2/bank.clj`: 10 accounts
seeded at balance 100, transfers in {0..4} between random pairs, sum-of-
balances and non-negative-balance invariants checked on every read.

This module owns the SQL strings and result-shaping. Drivers call these
helpers and emit the SDK assertions. No assertions live here -- keep them
at the test-command layer so each property's call site is unique.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Tuple

import comdb2.dbapi2 as dbapi2

from .cdb2 import connect, is_retriable


NUM_ACCOUNTS = 10
INITIAL_BALANCE = 100
INITIAL_TOTAL = NUM_ACCOUNTS * INITIAL_BALANCE  # 1000


@dataclass(frozen=True)
class AccountRow:
    id: int
    balance: int


@dataclass
class ReadResult:
    rows: List[AccountRow]
    ok: bool
    errstr: str = ""
    retriable: bool = False

    @property
    def sum_balances(self) -> int:
        return sum(r.balance for r in self.rows)

    @property
    def min_balance(self) -> int:
        return min((r.balance for r in self.rows), default=0)

    @property
    def negative_rows(self) -> List[AccountRow]:
        return [r for r in self.rows if r.balance < 0]


@dataclass
class TransferResult:
    ok: bool
    retriable: bool
    errstr: str


def read_accounts(
    *,
    host: str,
    serializable: bool = True,
    timeout_secs: float = 10.0,  # accepted for compat; python-comdb2 handles its own timing
) -> ReadResult:
    """Read all 10 accounts inside one SERIALIZABLE transaction.

    `SET HASQL ON` plus `SET TRANSACTION SERIALIZABLE` -- combined with the
    lrl-side `enable_serial_isolation` and `DURABLE_LSNS 1` -- is the
    linearizable-consistency configuration the bank workload needs to make
    its sum invariant meaningful (see docs/pages/overview/durable.md).
    """
    rows: List[AccountRow] = []
    try:
        with connect(host, autocommit=True) as conn:
            cur = conn.cursor()
            cur.execute("set hasql on")
            if serializable:
                cur.execute("set transaction serializable")
            cur.execute("begin")
            cur.execute("select id, balance from accounts order by id")
            rows = [AccountRow(id=int(r[0]), balance=int(r[1])) for r in cur.fetchall()]
            cur.execute("commit")
        return ReadResult(rows=rows, ok=True)
    except Exception as exc:
        return ReadResult(
            rows=rows, ok=False, errstr=str(exc), retriable=is_retriable(exc)
        )


def transfer(
    *,
    host: str,
    src: int,
    dst: int,
    amount: int,
    timeout_secs: float = 10.0,  # accepted for compat
) -> TransferResult:
    """Atomic SERIALIZABLE transfer of `amount` from src->dst.

    Implemented as a single CASE-WHEN UPDATE: either both src and dst rows
    update (debit + credit), or neither does. The WHERE clause's subquery
    `(select balance from accounts where id = src) >= amount` is the gate
    -- when src would go negative, the WHERE filter rejects both rows and
    the txn commits a no-op. No mid-transaction rowcount inspection
    needed, no risk of credit-without-debit.

    Run #6 used a guarded debit + unguarded credit and hit the
    credit-without-debit bug (sum drifted UP). Run #7 attempted to fix it
    via session-based per-statement rowcount checks but discovered the
    server returns cumulative effects mid-txn (statement_query_effects=0
    default in plugins/newsql/newsql.c), so the credit-side check
    `credit_rows != 1` always tripped and every transfer rolled back.
    The CASE-WHEN approach sidesteps both pitfalls.
    """
    if src == dst:
        return TransferResult(ok=False, retriable=False, errstr="src == dst")

    sql = (
        "update accounts set balance = "
        "case when id = ? then balance - ? "
        "when id = ? then balance + ? else balance end "
        "where id in (?, ?) and "
        "(select balance from accounts where id = ?) >= ?"
    )
    params = [src, amount, dst, amount, src, dst, src, amount]

    try:
        with connect(host, autocommit=True) as conn:
            cur = conn.cursor()
            cur.execute("set hasql on")
            cur.execute("set transaction serializable")
            cur.execute("begin")
            cur.execute(sql, params)
            cur.execute("commit")
        return TransferResult(ok=True, retriable=False, errstr="")
    except Exception as exc:
        return TransferResult(ok=False, retriable=is_retriable(exc), errstr=str(exc))


def first_negative(rows: List[AccountRow]) -> Optional[AccountRow]:
    for r in rows:
        if r.balance < 0:
            return r
    return None


def all_hosts() -> Tuple[str, ...]:
    """Hostnames of the 5 cluster nodes (matches docker-compose.yaml services)."""
    return ("m1", "m2", "m3", "m4", "m5")
