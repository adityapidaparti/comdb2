# Antithesis testing for comdb2

How comdb2 is exercised under Antithesis fault injection, and what we found.

## Harness

| Directory | Contents |
|---|---|
| [`workload/`](workload/) | Bank + register Python drivers (HASQL + SERIALIZABLE). Each driver is one self-contained transaction (transfer, readback, anytime probe, eventually probe). |
| [`test/`](test/) | Antithesis test commands (`parallel_driver_*`, `anytime_*`, `eventually_*`, `helper_*`) wired to the workload library. |
| [`images/`](images/) | `server.Dockerfile` (5-node comdb2 cluster) and `workload.Dockerfile` (Python workload). Plus `cluster-entrypoint.sh` (master+coherent gate before `setup_complete`), `workload-entrypoint.sh` (cluster wait + seed), and `testdb.lrl.template`. |
| [`config/`](config/) | `docker-compose.yaml` that snouty consumes — 5 server nodes + bank + register workload containers. |
| [`core/`](core/) | SUT-side instrumentation header (`antithesis_instrumentation.h`) used by patched server builds. |
| [`scripts/`](scripts/) | Run-status check helpers. |

Run locally:

```bash
docker compose -f config/docker-compose.yaml build
snouty validate config
snouty run --webhook basic_test --config config --duration 15 \
  --source comdb2 --test-name <run-name>
```

See [`AGENTS.md`](AGENTS.md) for the operating contract used by AI agents working in this tree.

## Findings

| # | Title | Status | One-line |
|---|---|---|---|
| [01](findings/01-watchdog-uaf.md) | Watchdog UAF — `string_ref` in `reqlog_long_running_clnt` | **Fixed** | Slow-query logger races sql-engine teardown; `watchdog_thread` SIGABRT at the `string_ref` contract check. |
| [02](findings/02-replicant-shadow-undo.md) | Replicant SERIAL apply missing `update_shadows_beforecommit` | **Partial** | Torn rowsets under HASQL+SERIALIZABLE on replicants. `read_only`/`anytime`/`eventually` invariants closed; transfer-readback residual remains. |

Both findings include the bug, the fix, and 1- or 30-minute A/B verification runs on the `honey-whale` tenant.

## Adding a finding

1. Drop a new `findings/NN-slug.md` modeled on the existing two (summary, fix, A/B table, report URLs, caveats).
2. Add a row to the Findings table above with a one-line description and the status (Fixed / Partial / Open).
3. Land the SUT fix as a separate commit referencing the finding doc.
