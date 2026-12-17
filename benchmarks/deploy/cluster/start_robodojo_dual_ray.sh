#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd -P)
REPO_ROOT=$(cd "$SCRIPT_DIR/../../.." && pwd -P)

EVAL_JOB_ID=${1:?Usage: $0 <EVAL_JOB_ID> <SIM_JOB_ID>}
SIM_JOB_ID=${2:?Usage: $0 <EVAL_JOB_ID> <SIM_JOB_ID>}
WORK_DIR=${WORK_DIR:-${ANYDIVE_WORK_DIR:-$REPO_ROOT/.rua_work}}

EXEC_EVAL="python3 $WORK_DIR/bin/jbc_exec.py $EVAL_JOB_ID ${EVAL_JOB_ID}-master-0"
EXEC_SIM="python3 $WORK_DIR/bin/jbc_exec.py $SIM_JOB_ID ${SIM_JOB_ID}-master-0"
LOG_DIR="$WORK_DIR/runs/ray_logs_robodojo_dual"
mkdir -p "$LOG_DIR"

echo "[1/4] Cleaning previous Ray / MPS processes..."
$EXEC_EVAL "$WORK_DIR/envs/verl/bin/ray stop --force || ray stop --force || true" >/dev/null 2>&1 || true
$EXEC_SIM "$WORK_DIR/envs/robodojo/bin/ray stop --force || true; pkill -f '[n]vidia-cuda-mps-control' || true; rm -rf /dev/shm/anydive_robodojo_sim" >/dev/null 2>&1 || true

echo "[2/4] Starting Ray head on ${EVAL_JOB_ID}-master-0..."
HEAD_IP=$($EXEC_EVAL "hostname -I | awk '{print \$1}'" | tail -n 1 | tr -d '\r')
$EXEC_EVAL \
  "nohup setsid env USER=root WORK_DIR=$WORK_DIR bash $SCRIPT_DIR/start_sim_ray_node.sh head > $LOG_DIR/head.log 2>&1 < /dev/null & sleep 5"

echo "[3/4] Joining ${SIM_JOB_ID}-master-0 as robodojo -> ${HEAD_IP}:6379..."
$EXEC_SIM \
  "nohup setsid env USER=root WORK_DIR=$WORK_DIR bash $SCRIPT_DIR/start_sim_ray_node.sh robodojo ${HEAD_IP}:6379 > $LOG_DIR/worker_robodojo.log 2>&1 < /dev/null & sleep 4"

echo "[4/4] Dual-image cluster ready: RAY_ADDRESS=${HEAD_IP}:6379"
