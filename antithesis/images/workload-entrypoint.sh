#!/usr/bin/env bash
# Workload container entrypoint.
#
# Waits for the comdb2 cluster to be reachable. The bank container also
# creates and seeds the bank + register tables (one container does it to
# avoid two workloads racing CREATE TABLE — the schema-change losers can
# leave peer nodes unable to open the table file and FATAL-exit).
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
    echo "[workload] seeding bank + register tables..."
    if python3 /opt/antithesis/test/v1/bank/helper_seed.py; then
        echo "[workload] seed ok"
    else
        echo "[workload] seed reported a problem (continuing anyway; workload-side checks will surface it)" >&2
    fi
fi

echo "[workload] ready; idling. Antithesis will run test commands from /opt/antithesis/test/v1/ after the bootstrap server signals setup_complete."
exec tail -f /dev/null
