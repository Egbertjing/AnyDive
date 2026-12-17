#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd -P)
source "$SCRIPT_DIR/../common.sh"

WITH_ASSETS=0
SKIP_WHEELHOUSE=0
for arg in "$@"; do
  case "$arg" in
    --with-assets) WITH_ASSETS=1 ;;
    --skip-wheelhouse) SKIP_WHEELHOUSE=1 ;;
    *) echo "Unknown flag: $arg (supported: --with-assets, --skip-wheelhouse)" >&2; exit 1 ;;
  esac
done

SIM_RUNTIME_DIR=${SIM_RUNTIME_DIR:-$WORK_DIR/robodojo_runtime}
ROBODOJO=$SIM_RUNTIME_DIR/RoboDojo
ROBODOJO_ENV=$ENVS/robodojo
mkdir -p "$SIM_RUNTIME_DIR"/{kit_exts,wheelhouse}

require_tools curl tar sha256sum git readlink
install_uv

echo "[1/6] Creating RoboDojo Ray worker environment ($ROBODOJO_ENV, Python $ROBODOJO_PYTHON_VERSION)..."
create_environment "$ROBODOJO_ENV" "$ROBODOJO_PYTHON_VERSION"
"$WORK_DIR/bin/uv" pip install --python "$ROBODOJO_ENV/bin/python" \
  --constraint "$SCRIPT_DIR/ray_constraints.txt" ray numpy pyyaml

echo "[2/6] Cloning RoboDojo ($ROBODOJO_COMMIT) with submodules (IsaacLab, curobo, XPolicyLab)..."
if [ ! -d "$ROBODOJO/.git" ]; then
  git clone --recurse-submodules "$ROBODOJO_URL" "$ROBODOJO"
fi
git -C "$ROBODOJO" fetch -q origin "$ROBODOJO_COMMIT" || true
git -C "$ROBODOJO" checkout -q "$ROBODOJO_COMMIT"
git -C "$ROBODOJO" submodule update --init --recursive

echo "[3/6] Provisioning offline GCC 13 + Ninja + CUDA 12.8 NVRTC toolchain (for CuRobo JIT & libno_inotify.so)..."
TC=$SIM_RUNTIME_DIR/toolchain
if [ ! -x "$TC/bin/x86_64-conda-linux-gnu-gcc" ] && [ "$MACHINE_TYPE" = "x86_64" ]; then
  install_micromamba
  HOME=$WORK_DIR/cache/micromamba XDG_CACHE_HOME=$WORK_DIR/cache/micromamba/.cache \
    "$MICROMAMBA" create --no-rc -y -p "$TC" \
      -c nvidia/label/cuda-12.8.0 -c conda-forge \
      gcc_linux-64=13 gxx_linux-64=13 ninja \
      cuda-nvcc cuda-cudart-dev cuda-cccl_linux-64 libcublas-dev libcusolver-dev libcusparse-dev cuda-nvrtc-dev
  ln -sf x86_64-conda-linux-gnu-gcc "$TC/bin/gcc"
  ln -sf x86_64-conda-linux-gnu-g++ "$TC/bin/g++"
fi

echo "[4/6] Fetching Kit 107.3 offline extension (isaacsim.asset.importer.urdf == 2.4.31) & S3 Omniverse MDLs..."
WORK_DIR="$WORK_DIR" ROBODOJO_KIT_EXTS_DIR="$SIM_RUNTIME_DIR/kit_exts" \
  "$ROBODOJO_ENV/bin/python" "$SCRIPT_DIR/fetch_kit_ext.py" isaacsim.asset.importer.urdf 2.4.31
WORK_DIR="$WORK_DIR" SIM_RUNTIME_DIR="$SIM_RUNTIME_DIR" \
  "$ROBODOJO_ENV/bin/python" "$SCRIPT_DIR/stage_robodojo_remote_assets.py"

if [ "$SKIP_WHEELHOUSE" -eq 0 ]; then
  echo "[5/6] Pre-downloading cp311 offline wheels for Isaac Sim 5.1 (/isaac-sim/kit/python)..."
  WH=$SIM_RUNTIME_DIR/wheelhouse
  cp -a "$SCRIPT_DIR/isaac_cp311_constraints.txt" "$WH/constraints.txt"
  TMP_VENV=/tmp/anydive_py311_dl_env
  [ -x "$TMP_VENV/bin/python" ] || "$WORK_DIR/bin/uv" venv --python 3.11.13 "$TMP_VENV" --seed
  PIP_INDEX_ARGS=()
  [ -n "${PIP_INDEX_URL:-}" ] && PIP_INDEX_ARGS=(-i "$PIP_INDEX_URL")
  "$TMP_VENV/bin/python" -m pip wheel --wheel-dir "$WH" "${PIP_INDEX_ARGS[@]}" \
    --constraint "$WH/constraints.txt" \
    "warp-lang==1.11.0" "omegaconf>=2.3" "hydra-core>=1.3" "huggingface_hub>=0.34,<1.0" \
    "transforms3d" "open3d" "msgpack-numpy" "scikit-learn" "onnx>=1.18,<1.22" \
    "prettytable==3.3.0" "hidapi==0.14.0.post2" "gymnasium==1.2.1" "pyglet<2" \
    "transformers==4.57.6" "einops" "flatdict==4.0.0" "protobuf>=4.25.8,!=5.26.0" \
    "tensorboard" "h5py" "importlib_resources" "numpy-quaternion" "tqdm" \
    "yourdfpy>=0.0.53" "cuda-core[cu12]>=0.7" "pybind11" "wheel==0.45.1"
  "$TMP_VENV/bin/python" -m pip wheel --wheel-dir "$WH" "${PIP_INDEX_ARGS[@]}" --no-deps "viser==0.2.23"
fi

if [ -n "${NVIDIA_GRAPHICS_VERSION:-}" ] && [ "$MACHINE_TYPE" = "x86_64" ]; then
  echo "[5b/6] Extracting NVIDIA $NVIDIA_GRAPHICS_VERSION user-space RTX/Vulkan/OptiX graphics libraries..."
  GDIR=$SIM_RUNTIME_DIR/nvidia-graphics/$NVIDIA_GRAPHICS_VERSION
  if [ ! -f "$GDIR/nvidia_icd.json" ]; then
    RUN_TMP=$(mktemp -d)
    trap 'rm -rf "$RUN_TMP"' EXIT
    RUNFILE=NVIDIA-Linux-x86_64-$NVIDIA_GRAPHICS_VERSION.run
    curl -fsSL -o "$RUN_TMP/$RUNFILE" "$NVIDIA_DRIVERS_URL/$NVIDIA_GRAPHICS_VERSION/$RUNFILE"
    sh "$RUN_TMP/$RUNFILE" --extract-only --target "$RUN_TMP/driver" >/dev/null
    mkdir -p "$GDIR"
    for lib in libGLX_nvidia libEGL_nvidia libnvidia-glcore libnvidia-eglcore libnvidia-glsi libnvidia-tls \
               libnvidia-rtcore libnvidia-glvkspirv libnvidia-gpucomp libnvoptix libnvidia-ngx; do
      cp "$RUN_TMP/driver/$lib.so.$NVIDIA_GRAPHICS_VERSION" "$GDIR/"
    done
    cp "$RUN_TMP/driver/libnvidia-api.so.1" "$RUN_TMP/driver/nvoptix.bin" "$GDIR/"
    sed 's/__NV_VK_ICD__/libGLX_nvidia.so.0/' "$RUN_TMP/driver/nvidia_icd.json" > "$GDIR/nvidia_icd.json"
  fi
fi

if [ "$WITH_ASSETS" -eq 1 ]; then
  echo "[6/6] Downloading 41.3 GB RoboDojo 3D Assets..."
  WORK_DIR="$WORK_DIR" SIM_RUNTIME_DIR="$SIM_RUNTIME_DIR" bash "$SCRIPT_DIR/dl_robodojo_assets.sh"
else
  echo "[6/6] Skipping 41.3 GB 3D Assets (run 'WORK_DIR=$WORK_DIR bash $SCRIPT_DIR/dl_robodojo_assets.sh' when ready)."
fi

echo "ROBODOJO_HOST_RUNTIME_READY SIM_RUNTIME_DIR=$SIM_RUNTIME_DIR"
