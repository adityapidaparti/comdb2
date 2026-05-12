← [back to index](../README.md)

# 01. `string_ref` use-after-free in `reqlog_long_running_clnt`

## Overview

A bank-workload run with network fault injection surfaced a `watchdog_thread` SIGABRT (signal 6, process self-abort). Root-caused to a use-after-free race on a refcounted SQL string object — between comdb2's slow-query logger and its SQL execution path. 20-line two-part fix; 1-hour Antithesis A/B verifies it (3× in the unfixed control, 0× in the fixed variant).

## The bug

comdb2 holds every long-running query's SQL text in a `string_ref` (refcounted, `util/string_ref.c`). The watchdog thread runs a periodic *long-request logging* probe (default-on) which walks active client states. Inside [`reqlog_long_running_clnt`](../../db/reqlog.c) (`db/reqlog.c:1991`), the probe loads a raw pointer to `clnt->sql_ref` at `db/reqlog.c:2005`, then waits ~70 lines of duration / fingerprint logic before calling `get_ref` on it at `db/reqlog.c:2075` to take a real reference.

During that gap, comdb2's SQL execution path can free the underlying `string_ref` — two `put_ref`s combine to drive the count to 0: the dispatch's terminating release at `db/sqlinterfaces.c:4901-4905`, and the thread-pool persistent-info release at `util/thdpool.c:804-817` after the worker returns. The probe's later `get_ref` then runs on freed memory, trips the contract-violation check at `util/string_ref.c:77` (which asserts pre-increment refcount must have been > 0), and aborts. Antithesis attributes the SIGABRT to the calling thread, named `watchdog_thread` — even though the abort site is unrelated reference-counting code.

## The fix

Two-part, 20 lines total.

- **Reader-side** ([`db/reqlog.c`](../../db/reqlog.c)) — the canonical fix: hoist `get_ref` to immediately after the pointer load, pinning the `string_ref` alive for the function's lifetime; release at every exit path (5 returns including function end).
- **Writer-side** ([`db/sqlinterfaces.c`](../../db/sqlinterfaces.c)) — defense-in-depth: wrap **every** `put_ref(&clnt->sql_ref)` with the same `clnt->sql_lk` mutex the watchdog probe already holds. Two call sites: the dispatch's terminating release (`sqlinterfaces.c:4901-4905`) and the `cleanup_clnt` teardown (`sqlinterfaces.c:5343-5346`). `sql_lk` was added by Bloomberg in 2022 (commit `b327a4d65`) to protect `clnt->sql` (the raw `char *`) but was never paired with `clnt->sql_ref` operations.

The reader-side hoist closes the ~70-line race window on the observed bug; the writer-side lock pair closes the residual 1-2 instruction load-to-`get_ref` micro-window. The `cleanup_clnt` wrap covers the terminal teardown path — by the time it runs, the client *should* be off any list the watchdog walks, but that's a structural invariant rather than a code-enforced one, so we lock-pair it for the same reason as dispatch. Performance cost is negligible — all three critical sections are microseconds.

## A/B verification

Two 1-hour Antithesis runs, identical workload + harness + fault model, only the binary differs.

| Arm | `watchdog_thread` SIGABRT | Run name | Run ID |
|---|---|---|---|
| Control (no fix) | fires 3× | `exe-dev-comdb2-bank-1h-uafA` | `zEADGuy7kcPhpq5lDzlyxfRW` |
| Variant (combined fix) | silent | `exe-dev-comdb2-bank-1h-uafB` | `qWZelOF6rk_0mX-tBrxsKMp9` |

Search the run names on the `honey-whale` tenant runs page.

Server image digests:
- Control: `aditya-comdb2-server@sha256:39b0a941c7609aa7a7e7654185a033174f5c06469cd7fb0affd128362ae5a58f`
- Variant: `aditya-comdb2-server@sha256:8570b472246a846e4c6ead0489e603093d8e3e540f2ac96c54dc6edccf68dbac`

The remaining `sqlenginepool` SIGABRTs visible in both arms are a separate BDB PANIC bug (downstream of an unclean shutdown leaving a torn log record in BerkeleyDB log replay), untouched by this PR.

Bug is reproducible against upstream `bloomberg/comdb2` HEAD (verified against `588388904`, fetched 2026-05-07) with default config: the watchdog is on by default and long-request logging is on by default. No test-only `lrl` knob in the Antithesis harness manufactures the race.

## Caveats

- 1h × 1 run per arm is informative for "the fix works on the observed bug" but does not isolate which half of the fix is load-bearing. Both halves were independently audited and are mechanistically correct; the combined form is what the verification run validates.
- Symptom is process abort (`SIGABRT` from the contract check); we did not observe silent memory-corruption shapes. In principle a recycled-memory race could pass the refcount check and produce silent corruption, but this was not observed in the runs.

## Why this survived in production

Concurrency bugs of this shape are unusually durable in shipped databases, even ones that have been running production traffic for years. The schedule that triggers it is narrow: a query has to run long enough to cross the slow-log threshold (default 5000ms), the watchdog has to begin its probe in that window, and the dispatch's terminating `put_ref` has to land in the small gap between the watchdog's raw pointer load and its `get_ref` call. The crash attribution is also misleading — the kernel signal record names `watchdog_thread` because that's `pthread_getname_np`'s answer for the dying thread, but the abort site is in `util/string_ref.c`, unrelated to watchdog functionality. Anyone investigating a "watchdog crash" naturally inspects watchdog code and finds nothing wrong. Worst case, the freed `string_ref`'s memory is recycled before the deferred `get_ref` runs; the count check happens to pass on whatever was written into the slot, no abort fires, and the watchdog logs garbage SQL text. In a multi-node HA cluster, a single node restart from a rare unattributed crash like this is below the noise floor at the application layer.
