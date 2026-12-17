#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd -P)
REPO_ROOT=$(cd "$SCRIPT_DIR/../../.." && pwd -P)
export WORK_DIR=${WORK_DIR:-${ANYDIVE_WORK_DIR:-$REPO_ROOT/.rua_work}}
export SIM_RUNTIME_DIR=${SIM_RUNTIME_DIR:-$WORK_DIR/robodojo_runtime}
export ROBODOJO=${ROBODOJO_ROOT:-$SIM_RUNTIME_DIR/RoboDojo}
export WH=${WH:-$SIM_RUNTIME_DIR/wheelhouse}
export PIP_USER=0
export PYTHONNOUSERSITE=1

if [ -z "${NVIDIA_GRAPHICS_DIR:-}" ] && command -v nvidia-smi >/dev/null; then
  DRV_VER=$(nvidia-smi --query-gpu=driver_version --format=csv,noheader | head -n 1 | tr -d ' \r')
  if [ -d "$SIM_RUNTIME_DIR/nvidia-graphics/$DRV_VER" ]; then
    export NVIDIA_GRAPHICS_DIR="$SIM_RUNTIME_DIR/nvidia-graphics/$DRV_VER"
  fi
fi

echo "=== [1/4] Configuring GCC wrapper, CUDA 12.8 NVRTC symlink & omniverse.toml ==="
if ! command -v gcc >/dev/null && [ -x "$SIM_RUNTIME_DIR/toolchain/bin/x86_64-conda-linux-gnu-gcc" ]; then
  cat > /usr/local/bin/gcc <<WRAP
#!/usr/bin/env bash
exec "$SIM_RUNTIME_DIR/toolchain/bin/x86_64-conda-linux-gnu-gcc" "\$@"
WRAP
  chmod +x /usr/local/bin/gcc
fi
if [ ! -e /usr/local/cuda/include/nvrtc.h ] && [ -d "$SIM_RUNTIME_DIR/toolchain/targets/x86_64-linux" ]; then
  ln -sfn "$SIM_RUNTIME_DIR/toolchain/targets/x86_64-linux" /usr/local/cuda
fi
if [ -f "$SIM_RUNTIME_DIR/omni_config/omniverse.toml" ]; then
  mkdir -p /root/.nvidia-omniverse/config
  ln -sfn "$SIM_RUNTIME_DIR/omni_config/omniverse.toml" /root/.nvidia-omniverse/config/omniverse.toml
fi

echo "=== [2/4] Ensuring user-space RTX/Vulkan/OptiX graphics libraries ==="
if [ -n "${NVIDIA_GRAPHICS_DIR:-}" ] && [ -d "$NVIDIA_GRAPHICS_DIR" ]; then
  LIBDIR=/usr/lib/$(uname -m)-linux-gnu
  for path in "$NVIDIA_GRAPHICS_DIR"/lib*; do
    [ -e "$LIBDIR/${path##*/}" ] || cp "$path" "$LIBDIR/"
  done
  mkdir -p /etc/vulkan/icd.d /usr/share/nvidia
  [ -e /etc/vulkan/icd.d/nvidia_icd.json ] || cp "$NVIDIA_GRAPHICS_DIR/nvidia_icd.json" /etc/vulkan/icd.d/
  [ -e /usr/share/nvidia/nvoptix.bin ] || cp "$NVIDIA_GRAPHICS_DIR/nvoptix.bin" /usr/share/nvidia/
  ldconfig
fi

echo "=== [3/4] Installing RoboDojo + IsaacLab + CuRobo into /isaac-sim/kit/python ==="
ISAAC=${ISAAC_SIM_ROOT:-/isaac-sim}
set +u
source "$ISAAC/setup_python_env.sh"
set -u
PY="$ISAAC/kit/python/bin/python3"

CONSTRAINTS_FILE="$WH/constraints.txt"
[ -f "$CONSTRAINTS_FILE" ] || CONSTRAINTS_FILE="$SCRIPT_DIR/isaac_cp311_constraints.txt"

PIP_SRC_ARGS=()
if [ -d "$WH" ] && compgen -G "$WH/*.whl" >/dev/null; then
  PIP_SRC_ARGS=(--no-index --find-links "$WH")
fi

"$PY" -m pip install \
  "${PIP_SRC_ARGS[@]}" \
  --constraint "$CONSTRAINTS_FILE" \
  --upgrade-strategy only-if-needed \
  "warp-lang==1.11.0" "omegaconf>=2.3" "hydra-core>=1.3" "huggingface_hub>=0.34,<1.0" \
  "transforms3d" "open3d" "msgpack-numpy" "scikit-learn" "onnx>=1.18,<1.22" \
  "prettytable==3.3.0" "hidapi==0.14.0.post2" "gymnasium==1.2.1" "pyglet<2" \
  "transformers==4.57.6" "einops" "flatdict==4.0.0" "protobuf>=4.25.8,!=5.26.0" \
  "tensorboard" "h5py" "importlib_resources" "numpy-quaternion" "tqdm" \
  "yourdfpy>=0.0.53" "pybind11" "wheel==0.45.1"

"$PY" -m pip install "${PIP_SRC_ARGS[@]}" --no-deps \
  "cuda-core" "cuda-bindings" "cuda-pathfinder" "viser==0.2.23"

for pkg in isaaclab isaaclab_assets isaaclab_tasks isaaclab_mimic isaaclab_rl; do
  "$PY" -m pip install --no-deps --no-build-isolation -e "$ROBODOJO/third_party/IsaacLab/source/$pkg"
done

SETUPTOOLS_SCM_PRETEND_VERSION=0.7.7 "$PY" -m pip install --no-deps --no-build-isolation -e "$ROBODOJO/third_party/curobo"

echo "=== [4/4] Verifying IsaacLab & CuRobo imports ==="
"$PY" - <<'PY'
import torch, numpy, scipy, cv2, warp, omegaconf, hydra, transforms3d, open3d, msgpack_numpy, isaaclab
from isaaclab.app import AppLauncher
from curobo.batch_motion_planner import BatchMotionPlanner, MotionPlannerCfg
from curobo.inverse_kinematics import InverseKinematics, InverseKinematicsCfg
print(f"ISAAC_PYTHON_DEPS_OK torch={torch.__version__} numpy={numpy.__version__} warp={warp.__version__}")
PY
echo "SETUP_ROBODOJO_SIM_POD_DONE"
