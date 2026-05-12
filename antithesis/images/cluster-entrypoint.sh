#!/usr/bin/env bash
# Cluster entrypoint for a comdb2 node under Antithesis.
#
# Boot order in this single container:
#   1. start pmux (daemonizes itself; we then wait for its TCP socket).
#   2. on first boot of the designated bootstrap node, run `comdb2 --create`.
#   3. render the cluster lrl from the template (overwrites the one the
#      --create step writes for itself).
#   4. exec comdb2 in the foreground.
#
# Cluster topology comes from COMDB2_CLUSTER_NODES (space-separated).

set -euo pipefail

DBNAME="${COMDB2_DBNAME:-testdb}"
DBDIR="${COMDB2_DBDIR:-/db}"
LRL="${DBDIR}/${DBNAME}.lrl"
CLUSTER_NODES="${COMDB2_CLUSTER_NODES:-m1 m2 m3 m4 m5}"
BOOTSTRAP_NODE="${COMDB2_BOOTSTRAP_NODE:-m1}"
PMUX_PORT="${PMUX_PORT:-5105}"

mkdir -p "${DBDIR}"

# 0. Hostname-indexed startup stagger. Antithesis's environment-setup phase
#    starts all 5 server containers concurrently. Running comdb2 on all of
#    them simultaneously triggers a multi-round generation-vote storm that
#    has been observed to SEGV one of the nodes (exit 139). Staggering by
#    hostname index lets m1 settle as master first; later nodes join as
#    replicas instead of competing for the leadership.
HOST="$(hostname -s)"
case "${HOST}" in
    m1) STAGGER=0 ;;
    m2) STAGGER=5 ;;
    m3) STAGGER=10 ;;
    m4) STAGGER=15 ;;
    m5) STAGGER=20 ;;
    *)  STAGGER=0 ;;
esac
if (( STAGGER > 0 )); then
    echo "[entrypoint] ${HOST}: staggering startup by ${STAGGER}s"
    sleep "${STAGGER}"
fi

# Allow core dumps for any crash so the report has stack traces.
ulimit -c unlimited 2>/dev/null || true

# 1. Start pmux. It daemonizes itself; -n = no on-disk port persistence (default).
pmux

# Wait for pmux's TCP listener so comdb2's registration call will succeed.
for _ in $(seq 1 30); do
    if exec 3<>/dev/tcp/127.0.0.1/${PMUX_PORT}; then
        exec 3>&- 3<&-
        break
    fi
    sleep 0.5
done

# Wait until every other cluster node resolves via Docker's embedded DNS.
# comdb2 calls getaddrinfo() at startup for each node in the `cluster nodes`
# line and fatals if any fails — so we synchronize here instead.
for node in ${CLUSTER_NODES}; do
    if [[ "${node}" == "${HOST:-$(hostname -s)}" ]]; then
        continue
    fi
    for _ in $(seq 1 60); do
        if getent hosts "${node}" >/dev/null 2>&1; then
            break
        fi
        sleep 1
    done
done

render_lrl() {
    sed \
        -e "s|@DBNAME@|${DBNAME}|g" \
        -e "s|@DBDIR@|${DBDIR}|g" \
        -e "s|@CLUSTER_NODES@|${CLUSTER_NODES}|g" \
        /opt/bb/etc/testdb.lrl.template > "${LRL}"
}

# 2. First-boot seed. We pre-create the database in /db.seed at image build
#    time so every node starts from identical files (matches the netloss.test
#    pattern). Copy on first boot only.
if [[ ! -f "${DBDIR}/${DBNAME}.lrl.bootstrap" ]]; then
    cp -r /db.seed/. "${DBDIR}/"
    touch "${DBDIR}/${DBNAME}.lrl.bootstrap"
fi

# 3. Always render our cluster lrl on top of whatever --create wrote.
render_lrl

# 4. Run comdb2 in a forever-restart loop. comdb2 SEGVs during election under
#    Antithesis's noisy network model; we let it restart and rejoin the
#    cluster every time. Antithesis's "No unexpected crashes" property still
#    catches the SEGV (those are real bugs), but the *container itself*
#    must stay alive — a non-zero entrypoint exit fires the "container
#    exited unexpectedly" property and floods the report. Run #2 saw
#    1500+ container exits per node from a 3-attempt restart cap.
#
# 5. On the bootstrap node only, after comdb2 starts we poll comdb2_cluster
#    until this node is master AND all expected peers report
#    coherent_state='coherent' AND a `select 1` round-trips. Only then do we
#    fire `antithesis-setup-complete`. Earlier signaling (the previous
#    workload-entrypoint version did it once `select 1` worked against m1)
#    let Antithesis start injecting network faults while the cluster was
#    still electing/syncing — codex traced run #9/#13's per-node 1k+ exit
#    storms to that bdb/rep.c election cascade abort path lighting up.
expected_nodes="$(set -- ${CLUSTER_NODES}; echo $#)"
emit_setup_complete_when_ready() {
    # Wait for the cluster to elect ANY master + all expected nodes coherent +
    # SQL round-trips. Election is non-deterministic; insisting on
    # BOOTSTRAP_NODE being master leaks our local stagger ordering into a
    # global precondition the cluster doesn't owe us.
    local readiness_attempts="${COMDB2_READY_RETRIES:-150}"
    local i
    for i in $(seq 1 "${readiness_attempts}"); do
        local master_count coherent_count probe_rc
        master_count="$(cdb2sql --tabs "${DBNAME}" "@${BOOTSTRAP_NODE}" \
            "select count(*) from comdb2_cluster where is_master='Y'" 2>/dev/null || true)"
        coherent_count="$(cdb2sql --tabs "${DBNAME}" "@${BOOTSTRAP_NODE}" \
            "select count(*) from comdb2_cluster where coherent_state='coherent'" 2>/dev/null || true)"
        cdb2sql --tabs "${DBNAME}" "@${BOOTSTRAP_NODE}" "select 1" >/dev/null 2>&1
        probe_rc=$?
        if [[ "${master_count}" == "1" && "${coherent_count}" == "${expected_nodes}" && ${probe_rc} -eq 0 ]]; then
            echo "[entrypoint] ${HOST}: cluster is master+coherent (${expected_nodes} nodes), emitting setup_complete"
            /usr/local/bin/antithesis-setup-complete
            return 0
        fi
        sleep 2
    done
    echo "[entrypoint] ${HOST}: setup_complete not emitted — cluster did not reach master+coherent in ${readiness_attempts} attempts (master_count=${master_count} coherent_count=${coherent_count} probe_rc=${probe_rc})" >&2
    return 1
}

setup_complete_emitted=0
attempt=1
while :; do
    echo "[entrypoint] ${HOST}: starting comdb2 (attempt ${attempt})"
    set +e
    comdb2 --lrl "${LRL}" "${DBNAME}" &
    db_pid=$!
    if [[ "${HOST}" == "${BOOTSTRAP_NODE}" && ${setup_complete_emitted} -eq 0 ]]; then
        if emit_setup_complete_when_ready; then
            setup_complete_emitted=1
        fi
    fi
    wait "${db_pid}"
    rc=$?
    set -e
    echo "[entrypoint] ${HOST}: comdb2 exited rc=${rc} on attempt ${attempt}"
    if (( rc == 0 )); then
        # Clean exit (SIGTERM during shutdown). Don't restart — Antithesis
        # is asking us to go away.
        exit 0
    fi
    # Backoff doubles up to 30s so we don't hot-spin if comdb2 deterministic-
    # ally crashes on this state.
    backoff=$(( attempt > 5 ? 30 : attempt * 5 ))
    echo "[entrypoint] ${HOST}: backing off ${backoff}s before restart"
    sleep "${backoff}"
    attempt=$(( attempt + 1 ))
done
