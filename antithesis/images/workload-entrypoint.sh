#!/usr/bin/env bash
# Workload container entrypoint.
#
# Waits for the comdb2 cluster to be reachable. The bank container seeds
# the register table here (one container does it to avoid two workloads
# racing CREATE TABLE — the schema-change losers can leave peer nodes
# unable to open the table file and FATAL-exit). Bank tables are seeded
# by `bank/first_seed.py`, a `first_` test command that Antithesis runs
# once per timeline after setup_complete and before any drivers.
#
# After seeding, every workload container exec's a long-running idle loop.
# Antithesis dispatches test commands from /opt/antithesis/test/v1/ as
# parallel composers; we don't start anything else here.
#
# setup_complete is emitted by cluster-entrypoint.sh on the bootstrap node
# only after master+coherent — not here.

set -euo pipefail

DBNAME="${COMDB2_DBNAME:-testdb}"
COMDB2_HOST="${COMDB2_HOST:-m1}"
WAIT_SECS="${COMDB2_WAIT_SECS:-300}"

echo "[workload] waiting for cluster (${COMDB2_HOST}, db=${DBNAME}) to come up (timeout ${WAIT_SECS}s)..."

deadline=$((SECONDS + WAIT_SECS))
while (( SECONDS < deadline )); do
    if cdb2sql --tabs "${DBNAME}" "@${COMDB2_HOST}" "select 1" >/dev/null 2>&1; then
        echo "[workload] cluster is reachable"
        break
    fi
    sleep 2
done

if ! cdb2sql --tabs "${DBNAME}" "@${COMDB2_HOST}" "select 1" >/dev/null 2>&1; then
    echo "[workload] timed out waiting for cluster" >&2
    exit 1
fi

if [[ "${HOSTNAME}" == "bank" ]]; then
    echo "[workload] seeding register table..."
    if python3 /opt/antithesis/test/v1/register/helper_seed.py; then
        echo "[workload] register seed ok"
    else
        echo "[workload] register seed reported a problem (continuing anyway; workload-side checks will surface it)" >&2
    fi
fi

echo "[workload] ready; idling. Antithesis will run test commands from /opt/antithesis/test/v1/ after the bootstrap server signals setup_complete."
exec tail -f /dev/null
