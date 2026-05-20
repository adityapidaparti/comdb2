"""Bank workload helpers: dynamic accounts with create/delete/transfer.

Schema is two SQL tables:

    accounts(id INT PRIMARY KEY, balance INT)
    counter(id INT PRIMARY KEY, value INT)  -- one row, id=0

The single counter row holds `totalAccountsEverCreated`, which is
monotonically increasing (append-only). The bank's safety invariant is:

    sum(accounts.balance) == counter.value * INITIAL_BALANCE

This holds because:
  - create_account: atomically bumps counter += 1 AND inserts one account
    with balance INITIAL_BALANCE. Both sides shift by INITIAL_BALANCE.
  - delete_account: in one txn, transfers the source balance to a
    recipient (zero-sum), then deletes the source row. Sum and counter
    unchanged.
  - transfer: zero-sum, counter unchanged.

The non-negative invariant `balance >= 0` is enforced by the transfer's
case-when UPDATE with a source-has-funds subquery in the WHERE clause.

f-strings are used in the SQL builders so the bound integers (account
ids, amounts) are visible inline. Every interpolated value comes from
deterministic randomness inside the driver -- there is no external input
on this path -- so SQL-injection risk is zero. If a future change makes
any of these values originate outside the workload, switch to bound
parameters before merging.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from .cdb2 import connect, is_retriable


INITIAL_ACCOUNT_COUNT = 10
INITIAL_BALANCE = 1000
MAX_TRANSFER = 10
MAX_DYNAMIC_ACCOUNTS = 100  # cap on accounts created beyond the initial set


@dataclass(frozen=True)
class AccountRow:
    id: int
    balance: int


@dataclass
class Snapshot:
    """Atomic snapshot of the bank state on one host."""

    counter: int
    accounts: List[AccountRow]
    ok: bool
    errstr: str = ""
    retriable: bool = False

    @property
    def sum_balances(self) -> int:
        return sum(r.balance for r in self.accounts)

    @property
    def expected_total(self) -> int:
        return self.counter * INITIAL_BALANCE

    @property
    def min_balance(self) -> int:
        return min((r.balance for r in self.accounts), default=0)


@dataclass
class OpResult:
    ok: bool
    skipped: bool = False
    rejected_insufficient: bool = False
    retriable: bool = False
    errstr: str = ""
    op: str = ""
    details: dict = field(default_factory=dict)


def all_hosts() -> Tuple[str, ...]:
    """Hostnames of the 5 cluster nodes (matches docker-compose.yaml)."""
    return ("m1", "m2", "m3", "m4", "m5")


def read_state(host: str, timeout_secs: float = 10.0) -> Snapshot:
    """Read counter + all accounts in one SERIALIZABLE transaction."""
    accounts: List[AccountRow] = []
    counter = 0
    try:
        with connect(host, autocommit=True) as conn:
            cur = conn.cursor()
            cur.execute("set hasql on")
            cur.execute("set transaction serializable")
            cur.execute("begin")
            cur.execute("select value from counter where id = 0")
            row = cur.fetchone()
            counter = int(row[0]) if row else 0
            cur.execute("select id, balance from accounts order by id")
            accounts = [AccountRow(id=int(r[0]), balance=int(r[1])) for r in cur.fetchall()]
            cur.execute("commit")
        return Snapshot(counter=counter, accounts=accounts, ok=True)
    except Exception as exc:
        return Snapshot(
            counter=counter,
            accounts=accounts,
            ok=False,
            errstr=str(exc),
            retriable=is_retriable(exc),
        )


def transfer(host: str, src: int, dst: int, amount: int) -> OpResult:
    """SERIALIZABLE transfer of `amount` from src to dst.

    Single case-when UPDATE: either both rows update or neither does. The
    WHERE subquery rejects the transfer when src cannot fund it, which
    also handles src/dst being deleted (the subquery returns nothing,
    `>= amount` is false). rowcount==0 means the guard rejected.
    """
    if src == dst:
        return OpResult(ok=False, skipped=True, op="transfer", errstr="src == dst")
    sql = f"""
        update accounts
        set balance = case
            when id = {src} then balance - {amount}
            when id = {dst} then balance + {amount}
            else balance
        end
        where id in ({src}, {dst})
        and (select balance from accounts where id = {src}) >= {amount}
    """
    try:
        with connect(host, autocommit=True) as conn:
            cur = conn.cursor()
            cur.execute("set hasql on")
            cur.execute("set transaction serializable")
            cur.execute("begin")
            cur.execute(sql)
            rejected = (cur.rowcount or 0) == 0
            cur.execute("commit")
        return OpResult(
            ok=True,
            rejected_insufficient=rejected,
            op="transfer",
            details={"src": src, "dst": dst, "amount": amount},
        )
    except Exception as exc:
        return OpResult(
            ok=False,
            retriable=is_retriable(exc),
            errstr=str(exc),
            op="transfer",
            details={"src": src, "dst": dst, "amount": amount},
        )


def create_account(host: str) -> OpResult:
    """SERIALIZABLE atomic create: bump counter, insert new account."""
    try:
        with connect(host, autocommit=True) as conn:
            cur = conn.cursor()
            cur.execute("set hasql on")
            cur.execute("set transaction serializable")
            cur.execute("begin")
            cur.execute("select value from counter where id = 0")
            row = cur.fetchone()
            new_id = int(row[0]) if row else 0
            if new_id >= INITIAL_ACCOUNT_COUNT + MAX_DYNAMIC_ACCOUNTS:
                cur.execute("commit")
                return OpResult(ok=True, skipped=True, op="create", details={"cap": new_id})
            next_counter = new_id + 1
            cur.execute(f"update counter set value = {next_counter} where id = 0")
            cur.execute(
                f"insert into accounts (id, balance) values ({new_id}, {INITIAL_BALANCE})"
            )
            cur.execute("commit")
        return OpResult(ok=True, op="create", details={"id": new_id})
    except Exception as exc:
        return OpResult(
            ok=False,
            retriable=is_retriable(exc),
            errstr=str(exc),
            op="create",
        )


def delete_account(host: str, src: int, recipient: int) -> OpResult:
    """SERIALIZABLE atomic delete: drain src into recipient, then delete src.

    Skips if either id has no row (already deleted). The counter is *not*
    decremented -- that's load-bearing for the sum invariant
    `sum == counter * INITIAL_BALANCE`.
    """
    if src == recipient:
        return OpResult(ok=False, skipped=True, op="delete", errstr="src == recipient")
    try:
        with connect(host, autocommit=True) as conn:
            cur = conn.cursor()
            cur.execute("set hasql on")
            cur.execute("set transaction serializable")
            cur.execute("begin")
            cur.execute(f"select balance from accounts where id = {src}")
            src_row = cur.fetchone()
            cur.execute(f"select balance from accounts where id = {recipient}")
            rcp_row = cur.fetchone()
            if src_row is None or rcp_row is None:
                cur.execute("commit")
                return OpResult(
                    ok=True,
                    skipped=True,
                    op="delete",
                    details={"src": src, "recipient": recipient, "src_missing": src_row is None, "recipient_missing": rcp_row is None},
                )
            src_balance = int(src_row[0])
            rcp_balance = int(rcp_row[0])
            new_rcp_balance = rcp_balance + src_balance
            cur.execute(
                f"update accounts set balance = {new_rcp_balance} where id = {recipient}"
            )
            cur.execute(f"delete from accounts where id = {src}")
            cur.execute("commit")
        return OpResult(
            ok=True,
            op="delete",
            details={"src": src, "recipient": recipient, "drained": src_balance},
        )
    except Exception as exc:
        return OpResult(
            ok=False,
            retriable=is_retriable(exc),
            errstr=str(exc),
            op="delete",
            details={"src": src, "recipient": recipient},
        )


def first_negative(accounts: List[AccountRow]) -> Optional[AccountRow]:
    for r in accounts:
        if r.balance < 0:
            return r
    return None
