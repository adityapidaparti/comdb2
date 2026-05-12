"""Comdb2 client wrapper for the Antithesis workload drivers.

Built on Bloomberg's `python-comdb2` (https://github.com/bloomberg/python-comdb2),
which is a Cython binding over libcdb2api. We use the DB-API 2.0 surface
(`comdb2.dbapi2`) for transaction-aware code and the lower-level `comdb2.cdb2`
handle directly when we need per-statement effects mid-transaction.

The previous version of this module shelled out to `cdb2sql` over subprocess
and parsed `[stmt] rc N` status lines; that was 300+ lines of custom protocol
handling for what is now a few dozen lines of real client API.

Three things this module provides:

  - `connect(host=...)` — context-managed Connection that auto-closes.
  - `query(host, sql, params=None)` — one-shot helper that opens a
    connection, runs a single statement, returns rows + ok/errstr.
  - `cdb2sql(sql, host=...)` — compatibility shim with a `CDB2Result` shape
    matching the old subprocess wrapper, so simple test commands
    (`select 1`, `select count(*) from accounts`, multi-statement seed
    batches) keep working without per-callsite changes.

`is_retriable(exc)` classifies an exception against the four documented
retriable error substrings (the comdb2 catalog property
`verify-error-rc-in-retriable-set` and tests/tools/linearizable/jepsen).
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Iterable, Iterator, List, Optional, Sequence

import comdb2.dbapi2 as dbapi2


DBNAME = os.environ.get("COMDB2_DBNAME", "testdb")
DEFAULT_HOST = os.environ.get("COMDB2_HOST", "m1")

# Documented retriable error substrings (workload-spec.md and
# tests/tools/linearizable/jepsen/src/comdb2/core.clj).
RETRIABLE_PATTERNS = (
    "not serializable",
    "unable to update record rc = 4",
    "selectv constraints",
    "Maximum number of retries done.",
    "not durable",
)


def is_retriable(exc: BaseException) -> bool:
    msg = str(exc)
    return any(p in msg for p in RETRIABLE_PATTERNS)


@dataclass
class CDB2Result:
    """Backwards-compatible result shape for the old `cdb2sql()` callers."""
    ok: bool
    stdout: str
    stderr: str
    returncode: int
    rows: List[Sequence] = field(default_factory=list)

    @property
    def errstr(self) -> str:
        return self.stderr.strip() or self.stdout.strip()

    @property
    def is_retriable(self) -> bool:
        return any(p in self.errstr for p in RETRIABLE_PATTERNS)


@contextmanager
def connect(
    host: str = DEFAULT_HOST,
    *,
    dbname: str = DBNAME,
    autocommit: bool = True,
) -> Iterator["dbapi2.Connection"]:
    """Yield a python-comdb2 Connection bound to a single node.

    `autocommit=True` means each statement commits on its own *unless* the
    caller explicitly issues `BEGIN` / `COMMIT` / `ROLLBACK` SQL. We keep
    autocommit on so SET statements (which comdb2 rejects inside a txn)
    can run before BEGIN and the BEGIN / multi-statement / COMMIT pattern
    matches the existing SQL strings without surprise.
    """
    conn = dbapi2.connect(dbname, host=host, autocommit=autocommit)
    try:
        yield conn
    finally:
        try:
            conn.close()
        except Exception:
            pass


def query(
    sql: str,
    *,
    host: str = DEFAULT_HOST,
    params: Optional[Sequence] = None,
    dbname: str = DBNAME,
) -> CDB2Result:
    """Execute one SQL statement and capture rows + ok/errstr.

    Use this for ad-hoc reads. For multi-statement batches use `cdb2sql()`
    or open an explicit `connect()` block.
    """
    rows: List[Sequence] = []
    try:
        with connect(host, dbname=dbname, autocommit=True) as conn:
            cur = conn.cursor()
            if params is None:
                cur.execute(sql)
            else:
                cur.execute(sql, params)
            try:
                rows = list(cur.fetchall())
            except dbapi2.InterfaceError:
                # Statement returned no result set (DML / SET / BEGIN / etc.)
                pass
        stdout = _rows_to_tabs(rows)
        return CDB2Result(ok=True, stdout=stdout, stderr="", returncode=0, rows=rows)
    except Exception as exc:
        return CDB2Result(ok=False, stdout="", stderr=str(exc), returncode=-1)


def cdb2sql(
    sql: str,
    *,
    host: str = DEFAULT_HOST,
    dbname: str = DBNAME,
    timeout_secs: float = 10.0,  # accepted for backwards compatibility; ignored
    tabs: bool = True,           # accepted for backwards compatibility; ignored
) -> CDB2Result:
    """Run one or more `;`-separated statements; mimic old subprocess shape.

    Multi-statement batches (set hasql on; set transaction serializable;
    begin; ...; commit) are dispatched in order on a single Connection so
    the SET statements stick and the BEGIN/COMMIT bracket the DML.

    The `timeout_secs` and `tabs` keyword args are accepted for source
    compatibility with the old wrapper but are no-ops -- python-comdb2
    handles its own timing internally and we serialize result rows to
    tab-separated text in `_rows_to_tabs` regardless.
    """
    statements = [s.strip() for s in sql.split(";") if s.strip()]
    if not statements:
        return CDB2Result(ok=True, stdout="", stderr="", returncode=0)

    out_lines: List[str] = []
    all_rows: List[Sequence] = []
    try:
        with connect(host, dbname=dbname, autocommit=True) as conn:
            cur = conn.cursor()
            for stmt in statements:
                cur.execute(stmt)
                try:
                    rows = list(cur.fetchall())
                except dbapi2.InterfaceError:
                    rows = []
                if rows:
                    all_rows.extend(rows)
                    out_lines.append(_rows_to_tabs(rows))
        return CDB2Result(
            ok=True,
            stdout="\n".join(filter(None, out_lines)),
            stderr="",
            returncode=0,
            rows=all_rows,
        )
    except Exception as exc:
        return CDB2Result(
            ok=False,
            stdout="\n".join(filter(None, out_lines)),
            stderr=str(exc),
            returncode=-1,
            rows=all_rows,
        )


def _rows_to_tabs(rows: Iterable[Sequence]) -> str:
    return "\n".join("\t".join(_cell(c) for c in row) for row in rows)


def _cell(value) -> str:
    if value is None:
        return "NULL"
    return str(value)


def parse_int_rows(stdout: str) -> List[List[int]]:
    """Parse tab-separated integer rows from a previously serialized result.

    Used by callers that consumed `cdb2sql().stdout` rather than `.rows`.
    Newer code should read `.rows` directly.
    """
    out: List[List[int]] = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append([int(part) for part in line.split("\t") if part])
        except ValueError:
            continue
    return out
