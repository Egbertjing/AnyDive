#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd -P)
REPO_ROOT=$(cd "$SCRIPT_DIR/../../.." && pwd -P)

MODE=${1:-eval}
JOB_ID=${2:?Usage: $0 <eval|libero> <JOB_ID>}
WORK_DIR=${WORK_DIR:-${ANYDIVE_WORK_DIR:-$REPO_ROOT/.rua_work}}
EXEC_CMD=${JBC_EXEC_CMD:-"python3 $WORK_DIR/bin/jbc_exec.py $JOB_ID"}
LOG_DIR="$WORK_DIR/runs/ray_logs_${MODE}"
mkdir -p "$LOG_DIR"

echo "[1/4] Stopping existing Ray processes on $JOB_ID..."
for suffix in worker-2 worker-1 worker-0 master-0; do
  $EXEC_CMD "${JOB_ID}-${suffix}" "ray stop --force || $WORK_DIR/envs/verl/bin/ray stop --force || true" >/dev/null 2>&1 || true
done

echo "[2/4] Starting Ray head (libero) on ${JOB_ID}-master-0..."
HEAD_IP=$($EXEC_CMD "${JOB_ID}-master-0" "hostname -I | awk '{print \$1}'" | tail -n 1 | tr -d '\r')
$EXEC_CMD "${JOB_ID}-master-0" \
  "setsid env USER=root WORK_DIR=$WORK_DIR bash $SCRIPT_DIR/start_sim_ray_node.sh libero > $LOG_DIR/head_master-0.log 2>&1 < /dev/null & sleep 5"

echo "[3/4] Joining worker-0..2 -> ${HEAD_IP}:6379..."
for suffix in worker-0 worker-1 worker-2; do
  $EXEC_CMD "${JOB_ID}-${suffix}" \
    "setsid env USER=root WORK_DIR=$WORK_DIR bash $SCRIPT_DIR/start_sim_ray_node.sh libero ${HEAD_IP}:6379 > $LOG_DIR/worker_${suffix}.log 2>&1 < /dev/null & sleep 2" || true
done

echo "[4/4] Cluster ready: RAY_ADDRESS=${HEAD_IP}:6379"
