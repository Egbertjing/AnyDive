#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd -P)
REPO_ROOT=$(cd "$SCRIPT_DIR/../../.." && pwd -P)

ROLE=${1:?Usage: $0 <head|libero|robodojo> [head_ip:6379]}
HEAD_ADDRESS=${2:-}

export USER=${USER:-$(id -un 2>/dev/null || echo root)}
export WORK_DIR=${WORK_DIR:-${ANYDIVE_WORK_DIR:-$REPO_ROOT/.rua_work}}
WORK_DIR=$(cd "$WORK_DIR" && pwd -P)

LOCAL_DIR=${LOCAL_DIR:-/var/tmp/${USER}/anydive_rua}
mkdir -p -m 700 "$LOCAL_DIR"
export RAY_TMPDIR=${RAY_TMPDIR:-$LOCAL_DIR/ray}
mkdir -p "$RAY_TMPDIR"

PORT=${PORT:-6379}
RAY_BIN=${RAY_BIN:-}
if [ -z "$RAY_BIN" ]; then
  if [ "$ROLE" = "robodojo" ] && [ -x "$WORK_DIR/envs/robodojo/bin/ray" ]; then
    RAY_BIN="$WORK_DIR/envs/robodojo/bin/ray"
  elif [ -x "$WORK_DIR/envs/verl/bin/ray" ]; then
    RAY_BIN="$WORK_DIR/envs/verl/bin/ray"
  elif [ -x "$WORK_DIR/envs/robodojo/bin/ray" ]; then
    RAY_BIN="$WORK_DIR/envs/robodojo/bin/ray"
  else
    RAY_BIN=$(command -v ray)
  fi
fi

GPU_N=0
if command -v nvidia-smi >/dev/null; then
  GPU_N=$(nvidia-smi -L 2>/dev/null | wc -l || echo 0)
fi

RAY_PYTHONPATH="$REPO_ROOT/benchmarks/sim/sitecustomize:$REPO_ROOT"
export PYTHONNOUSERSITE=1 PYTHONUNBUFFERED=1
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1

case "$ROLE" in
  head)
    NUM_CPUS=${NUM_CPUS:-32}
    OBJECT_STORE_GB=${OBJECT_STORE_GB:-16}
    RESOURCES="{\"rollout\": $GPU_N}"
    ;;
  libero)
    NUM_CPUS=${NUM_CPUS:-64}
    LIBERO_SERVERS_PER_NODE=${LIBERO_SERVERS_PER_NODE:-32}
    OBJECT_STORE_GB=${OBJECT_STORE_GB:-16}
    export LIBERO_PYTHON=${LIBERO_PYTHON:-$WORK_DIR/envs/libero/bin/python}
    export LIBERO_MESA_DIR=${LIBERO_MESA_DIR:-$WORK_DIR/envs/mesa}
    export LIBERO_CONFIG_PATH=${LIBERO_CONFIG_PATH:-$WORK_DIR/envs/libero/etc/libero}
    RESOURCES="{\"rollout\": $GPU_N, \"libero\": $LIBERO_SERVERS_PER_NODE}"
    ;;
  robodojo)
    : "${HEAD_ADDRESS:?robodojo worker requires <head_ip>:6379 as second argument}"
    SIM_RUNTIME_DIR=$(readlink -f "${SIM_RUNTIME_DIR:-$WORK_DIR/robodojo_runtime}")
    export ROBODOJO_ROOT=$(readlink -f "${ROBODOJO_ROOT:-$SIM_RUNTIME_DIR/RoboDojo}")
    export ROBODOJO_KIT_EXTS_DIR=${ROBODOJO_KIT_EXTS_DIR:-$SIM_RUNTIME_DIR/kit_exts}
    export OMNI_CONFIG_PATH=${OMNI_CONFIG_PATH:-$SIM_RUNTIME_DIR/omni_config}
    export ROBODOJO_LOCAL_DIR=${ROBODOJO_LOCAL_DIR:-/dev/shm/anydive_robodojo_sim}
    export CUDA_HOME=${CUDA_HOME:-/usr/local/cuda}
    export PATH=/usr/local/bin:$PATH
    export VK_ICD_FILENAMES=${VK_ICD_FILENAMES:-/etc/vulkan/icd.d/nvidia_icd.json}
    export VK_DRIVER_FILES=${VK_DRIVER_FILES:-/etc/vulkan/icd.d/nvidia_icd.json}
    mkdir -p "$ROBODOJO_LOCAL_DIR"
    NUM_CPUS=0
    OBJECT_STORE_GB=${OBJECT_STORE_GB:-8}
    RESOURCES="{\"robodojo\": $GPU_N}"
    ;;
  *)
    echo "Unknown role: $ROLE (expected head | libero | robodojo)" >&2
    exit 1
    ;;
esac

CONNECT_ARGS=(--head --port="$PORT" --include-dashboard=false)
if [ -n "$HEAD_ADDRESS" ]; then
  CONNECT_ARGS=(--address="$HEAD_ADDRESS")
fi

PYTHONPATH=$RAY_PYTHONPATH exec "$RAY_BIN" start --block --disable-usage-stats \
  --num-cpus="$NUM_CPUS" \
  --num-gpus="$GPU_N" \
  --resources="$RESOURCES" \
  --temp-dir="$RAY_TMPDIR" \
  --object-store-memory=$((OBJECT_STORE_GB << 30)) \
  "${CONNECT_ARGS[@]}"
