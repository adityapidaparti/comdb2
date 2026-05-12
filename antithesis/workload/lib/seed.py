"""One-shot table seeding for the bank and register workloads.

Both workload containers race to seed the same tables on startup. Treat any
race-induced failure ("duplicate", "verify error", "not serializable", "wait
for cluster", "Maximum number of retries done.") as benign as long as the
final post-condition holds: the row count matches expectations.
"""

from __future__ import annotations

import time
from typing import Iterable

from .cdb2 import cdb2sql, query


BANK_SCHEMA = """create table if not exists accounts {
    schema { int id int balance }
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


def seed_bank(num_accounts: int = 10, initial_balance: int = 100) -> bool:
    r = cdb2sql(BANK_SCHEMA, timeout_secs=20.0)
    if not r.ok and "already exists" not in r.errstr.lower():
        return False
    for i in range(num_accounts):
        ins = cdb2sql(
            f"insert into accounts (id, balance) values ({i}, {initial_balance})",
            timeout_secs=10.0,
        )
        if not ins.ok and not _benign(ins.errstr):
            return False
    # Exact-content postcondition: ids 0..num_accounts-1, every balance ==
    # initial_balance. A row-count-only check would let stale or malformed
    # rows leak through and surface as workload-invariant failures with
    # misleading attribution.
    expected = [(i, initial_balance) for i in range(num_accounts)]
    deadline = time.monotonic() + 30.0
    while time.monotonic() < deadline:
        r = query("select id, balance from accounts order by id")
        if r.ok and len(r.rows) == num_accounts:
            actual = [(int(row[0]), int(row[1])) for row in r.rows]
            if actual == expected:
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
