← [back to index](../README.md)

# 02. Replicant non-rowlocks SERIAL apply missing `update_shadows_beforecommit`

## The bug

Under SERIALIZABLE isolation on a comdb2 cluster, the replicant non-rowlocks SERIAL apply path in [`__rep_process_txn_int`](../../berkdb/rep/rep_record.c) (`berkdb/rep/rep_record.c`) **never calls** `update_shadows_beforecommit`. Every other apply path (master non-rowlocks, master+replicant rowlocks, dist-txn recovery) does. The consequence: HASQL+SERIALIZABLE reads on replicants can return torn rowsets — half a transfer visible, the other half not. `bank.balance_non_negative` stays clean (durable state is correct), but the read-side sum invariants fire.

`update_shadows_beforecommit` (`bdb/bdb_osqllog.c:2318`) parses a just-committed txn's log and inserts a `bdb_osql_log_t` undo entry into `trn_repo` so registered SERIALIZABLE/SNAPISOL shadow trans can roll back post-snapshot writes. The undo log records *are* replicated (`add_snapisol_logging` (`bdb/ll.c:225+`) runs on the master), but the replicant applies the regop and pages without inserting the undo into `trn_repo`. A shadow trans with `snapy_commit_lsn = L`, scanning a page now at `L+k`, sets `need_update_shadows=1` at `bdb/cursor_ll.c:1430-1443`. With no undo entry available, the read falls through to post-commit page state. If two rows of the same transfer are scanned across this boundary the rowset is torn.

## The fix

Net SUT diff is **~145 lines across 7 files**.

1. **[`berkdb/rep/rep_record.c`](../../berkdb/rep/rep_record.c) — add the missing call on both apply paths.** In `__rep_process_txn_int` (serial path) and `__rep_process_txn_concurrent_int` / `processor_thd` (concurrent path), after the regop args are parsed, call `update_shadows_beforecommit` with the txn's logical previous LSN. Guard on `!gbl_rowlocks && !master && !dist_commit && rectype ∈ {DB___txn_regop, DB___txn_regop_gen, DB___txn_regop_gen_endianize}`. Publish the undo under `trn_repo_mtx` and advance `set_commit_context` while still holding the lock — this closes the reader-publish race where a new shadow trans could capture the just-advanced commit LSN before the undo entry exists.

2. **[`bdb/rep.c`](../../bdb/rep.c) + [`bdb/bdb_int.h`](../../bdb/bdb_int.h) + [`bdb/bdb_api.h`](../../bdb/bdb_api.h) + [`bdb/bdbglue.h`](../../bdb/bdbglue.h) — apply-complete LSN tracker.** Add `gbl_last_applied_lsn` (plus its mutex) and `bdb_advance_last_applied_lsn(lsn)` / `bdb_get_last_applied_lsn(*lsn)`. `__rep_set_last_locked` (`berkdb/rep/rep_util.c:1119-1127`) — which feeds `bdb_get_myseqnum` — advances **before** Phase 2 page apply, so it can't be the fence. Call `bdb_advance_last_applied_lsn` instead **after** the Phase 2 dispatch loop completes (`rep_record.c` end of serial path + `processor_thd`).

3. **[`bdb/bdb_osqltrn.c`](../../bdb/bdb_osqltrn.c) — reader-admission fence.** In `bdb_osql_trn_register`, after capturing `snapy_commit_lsn` under `trn_repo_mtx`, poll `gbl_last_applied_lsn` for up to 500ms waiting for it to catch the captured LSN. On timeout, return `BDBERR_NOT_DURABLE` (workload retries). Bypass the fence when `gbl_last_applied_lsn` is still the zero sentinel `{0,0}` (fresh cluster — no Phase 2 has run, so nothing to be inconsistent with). Hold `trn_repo_mtx` for the duration of the poll: releasing it during the wait re-introduces a race where apply-path commits land between snap capture and reader registration, breaking `bank.read_only` (verified empirically — dropping the lock regressed `read_only` from 0 fails to ~0.6-0.9%).

`bdb_osql_trn_register` also already does a durable-LSN handshake against the master. The fence additionally checks `max(snapy_commit_lsn, arg_lsn)` where `arg_lsn` is the master's durable LSN. In practice for this workload this doesn't materially change behavior (`arg_lsn` rarely exceeds the local published commit context), but it's the more conservative bound and costs nothing.

## A/B verification (30m × 1 per arm, `honey-whale` tenant, basic_test webhook)

| Arm | `bank.sum_balances_equals_initial_total` (transfer-readback) | `bank.read_only.sum_balances_equals_initial_total` | `bank.anytime.sum_balances_equals_initial_total` | `bank.eventually.sum_balances_equals_initial_total` |
|---|---|---|---|---|
| Control | 96 / 24,569 (0.391%) | 82 / 18,827 (0.434%) | clean | — |
| Variant | 80 / 10,311 (0.776%) | **0 / 8,917 ✓** | **0 / 3,513 ✓** | **0 / 516 ✓** |

`bank.read_only`, `bank.anytime`, and `bank.eventually` sum invariants are **closed** by the fence. `bank.balance_non_negative` stays clean across all variants.

**Transfer-readback remains the residual.** In absolute terms the variant is comparable to control (80 vs 96 fails), but per-rate it's worse (0.78% vs 0.39%) because the fence's `NOT_DURABLE` returns under fault injection collapse passing throughput by ~60% and the workload's retries land in different schedule windows. The structural cause is that `set_commit_context` publishes the new commit LSN *before* Phase 2 page apply completes locally; the fence delays the reader past Phase 2 but the master's `request_durable_lsn_from_master` can still report a target LSN whose underlying pages haven't yet been touched on this peer when the fence loop starts. An earlier iteration attempted to defer `set_commit_context` past Phase 2 — it broke cluster init (purge thread, replication coordination, and the setup_complete handshake all depend on the current ordering), so this remains unfixed without a deeper protocol restructuring.

## Reports

| Arm | Run name | Run ID |
|---|---|---|
| Control (30m) | `comdb2-hunt2-control` | `v5iRwax0dzB4PNBU5z79VXNN` |
| Variant (30m) | `comdb2-hunt2-iter10-confirm-30m` | `4TieAFU29zodUXjEVKP-hXPa` |

Search the run names on the `honey-whale` tenant runs page.

## Caveats

- Only matters with `gbl_serializable=1` (or `gbl_snapisol=1`) and `gbl_rowlocks=0`. Comdb2's defaults are all `=0`, so this affects the "linearizable mode" code path (`tests/tools/linearizable/linearizable.lrl`), not vanilla defaults.
- 30m × 1 per arm has high run-to-run variance — a separate 15m run on the same images came back with 0 transfer-readback failures across 9,291 passes; the 30m re-run returned 80/10,311. The "true" rate is somewhere in the 0.4–0.8% range and is dominated by Antithesis-schedule variance.
- No upstream `bloomberg/comdb2` PR exists. Found by Antithesis fault injection on a non-default config; not yet reproduced against stock Jepsen.
