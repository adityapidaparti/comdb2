"""One-shot table seeding for the bank and register workloads.

`seed_bank` creates two tables -- `accounts` and `counter` -- and inserts
the initial set of accounts plus the counter row. The counter row holds
`totalAccountsEverCreated`, monotonically increasing; the bank sum
invariant is `sum(accounts.balance) == counter.value * initial_balance`.

Both workload containers race to seed the same tables on startup. Treat
any race-induced failure ("duplicate", "verify error", "not
serializable", "Maximum number of retries done.") as benign as long as
the final post-condition holds: counter is at least num_accounts and the
sum invariant matches.
"""

from __future__ import annotations

import time
from typing import Iterable

from .bank import INITIAL_ACCOUNT_COUNT, INITIAL_BALANCE
from .cdb2 import cdb2sql, query


BANK_ACCOUNTS_SCHEMA = """create table if not exists accounts {
    schema { int id int balance }
    keys   { "id" = id }
}"""

BANK_COUNTER_SCHEMA = """create table if not exists counter {
    schema { int id int value }
    keys   { "id" = id }
}"""

REGISTER_SCHEMA = """create table if not exists register {
    schema {
        int      id
        int      val      null=yes
        longlong uid      null=yes
    }
    keys { "id" = id }
}"""


_BENIGN_INSERT_ERRS: Iterable[str] = (
    "duplicate",
    "verify error",
    "not serializable",
    "unable to update record",
    "selectv constraints",
    "maximum number of retries done",
)


def _benign(errstr: str) -> bool:
    es = errstr.lower()
    return any(p in es for p in _BENIGN_INSERT_ERRS)


def seed_bank(
    num_accounts: int = INITIAL_ACCOUNT_COUNT,
    initial_balance: int = INITIAL_BALANCE,
) -> bool:
    """Create accounts + counter tables, then seed the initial state.

    Idempotent: re-running after a successful seed is a no-op because the
    INSERT statements will dup-key against the existing rows (benign), and
    the counter is only initialized when it's missing.
    """
    r = cdb2sql(BANK_ACCOUNTS_SCHEMA, timeout_secs=20.0)
    if not r.ok and "already exists" not in r.errstr.lower():
        return False
    r = cdb2sql(BANK_COUNTER_SCHEMA, timeout_secs=20.0)
    if not r.ok and "already exists" not in r.errstr.lower():
        return False

    for i in range(num_accounts):
        ins = cdb2sql(
            f"insert into accounts (id, balance) values ({i}, {initial_balance})",
            timeout_secs=10.0,
        )
        if not ins.ok and not _benign(ins.errstr):
            return False

    # Counter row is inserted at num_accounts. If the row already exists
    # (re-seed after restart), the INSERT is a benign duplicate.
    ins = cdb2sql(
        f"insert into counter (id, value) values (0, {num_accounts})",
        timeout_secs=10.0,
    )
    if not ins.ok and not _benign(ins.errstr):
        return False

    expected_accounts = [(i, initial_balance) for i in range(num_accounts)]
    deadline = time.monotonic() + 30.0
    while time.monotonic() < deadline:
        ra = query("select id, balance from accounts order by id")
        rc = query("select value from counter where id = 0")
        if (
            ra.ok
            and rc.ok
            and len(ra.rows) >= num_accounts
            and len(rc.rows) == 1
        ):
            counter_val = int(rc.rows[0][0])
            sum_balances = sum(int(row[1]) for row in ra.rows)
            initial_seeded = [(int(row[0]), int(row[1])) for row in ra.rows[:num_accounts]]
            # Postcondition: ids 0..num_accounts-1 present at initial_balance,
            # counter >= num_accounts, sum invariant holds against counter.
            if (
                initial_seeded == expected_accounts
                and counter_val >= num_accounts
                and sum_balances == counter_val * initial_balance
            ):
                return True
        time.sleep(0.5)
    return False


def seed_register(num_keys: int = 10) -> bool:
    r = cdb2sql(REGISTER_SCHEMA, timeout_secs=20.0)
    if not r.ok and "already exists" not in r.errstr.lower():
        return False
    for i in range(num_keys):
        ins = cdb2sql(
            f"insert into register (id, val, uid) values ({i}, NULL, NULL)",
            timeout_secs=10.0,
        )
        if not ins.ok and not _benign(ins.errstr):
            return False
    # Exact-content postcondition: ids 0..num_keys-1, val and uid both NULL.
    expected = [(i, None, None) for i in range(num_keys)]
    deadline = time.monotonic() + 30.0
    while time.monotonic() < deadline:
        r = query("select id, val, uid from register order by id")
        if r.ok and len(r.rows) == num_keys:
            actual = [(int(row[0]), row[1], row[2]) for row in r.rows]
            if actual == expected:
                return True
        time.sleep(0.5)
    return False
