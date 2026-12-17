#!/bin/bash
set -e
ISAAC=${ISAAC_SIM_ROOT:-/isaac-sim}
export CARB_APP_PATH=$ISAAC/kit ISAAC_PATH=$ISAAC EXP_PATH=$ISAAC/apps
set +u
source "$ISAAC/setup_python_env.sh"
export RESOURCE_NAME=IsaacSim LD_PRELOAD="$ISAAC/kit/libcarb.so${LD_PRELOAD:+ $LD_PRELOAD}"
exec "${PYTHONEXE:-$ISAAC/kit/python/bin/python3}" "$@"
