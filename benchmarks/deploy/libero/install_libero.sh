#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd -P)
source "$SCRIPT_DIR/../common.sh"

LIBERO_ENV=$ENVS/libero
PYTHON=$LIBERO_ENV/bin/python
CONSTRAINTS=$SCRIPT_DIR/constraints.txt
ROBOSUITE_PATCH=$SCRIPT_DIR/robosuite_file_log.patch
CHECKOUT=$WORK_DIR/src/LIBERO
LIBERO_PACKAGE=$CHECKOUT/libero/libero

LIBERO_REQUIREMENTS=(
  numpy pyyaml tqdm psutil requests Pillow imageio imageio-ffmpeg
  torch torchvision pyarrow robosuite termcolor mujoco bddl future
  easydict cloudpickle matplotlib opencv-python gym
)

ensure_patch_tool() {
  if command -v patch >/dev/null; then
    return
  fi
  echo "[libero] System 'patch' binary missing; provisioning from conda-forge..."
  install_micromamba
  HOME=$WORK_DIR/cache/micromamba XDG_CACHE_HOME=$WORK_DIR/cache/micromamba/.cache \
    "$MICROMAMBA" create --no-rc -y -q -p "$ENVS/patch_tool" -c "$CONDA_CHANNEL" patch
  ln -sfn "$ENVS/patch_tool/bin/patch" "$WORK_DIR/bin/patch"
}

install_libero_packages() {
  echo "[1/5] Creating Python $LIBERO_PYTHON_VERSION environment & cloning LIBERO ($LIBERO_COMMIT)..."
  create_environment "$LIBERO_ENV" "$LIBERO_PYTHON_VERSION"
  if [ ! -d "$CHECKOUT/.git" ]; then
    git clone -q "$LIBERO_URL" "$CHECKOUT"
  fi
  git -C "$CHECKOUT" fetch -q origin "$LIBERO_COMMIT" || true
  git -C "$CHECKOUT" checkout -q "$LIBERO_COMMIT"
  echo "      LIBERO checkout: $(git -C "$CHECKOUT" log --oneline -1)"

  "$WORK_DIR/bin/uv" pip install --python "$PYTHON" --torch-backend=cpu --constraint "$CONSTRAINTS" \
    "${LIBERO_REQUIREMENTS[@]}"
  "$WORK_DIR/bin/uv" pip install --python "$PYTHON" --no-deps -e "$CHECKOUT" -C editable_mode=compat
}

patch_robosuite() {
  echo "[2/5] Applying robosuite /tmp/robosuite.log disable patch..."
  ensure_patch_tool
  local inputs site_packages
  inputs=$(cat "$ROBOSUITE_PATCH" <(grep '^robosuite==' "$CONSTRAINTS") | inputs_hash)
  if ! is_made_from "$LIBERO_ENV/.anydive_inputs_robosuite" "$inputs"; then
    "$WORK_DIR/bin/uv" pip install --python "$PYTHON" --no-deps --reinstall-package robosuite \
      --constraint "$CONSTRAINTS" robosuite
    site_packages=$("$PYTHON" -c "import sysconfig; print(sysconfig.get_paths()['purelib'])")
    patch --fuzz=0 --no-backup-if-mismatch --reject-file=- -p1 -d "$site_packages" < "$ROBOSUITE_PATCH"
    echo "$inputs" > "$LIBERO_ENV/.anydive_inputs_robosuite"
  fi
}

install_mesa_and_glib() {
  echo "[3/5] Installing CPU Mesa llvmpipe EGL software renderer & portable GLib runtime..."
  install_conda_prefix "$ENVS/mesa" "$SCRIPT_DIR/mesa_versions.txt" "$SCRIPT_DIR/conda_common_versions.txt"

  if [ ! -e "$ENVS/mesa/lib/libglib-2.0.so.0" ]; then
    install_micromamba
    if [ ! -d "$ENVS/glib_runtime/lib" ]; then
      HOME=$WORK_DIR/cache/micromamba XDG_CACHE_HOME=$WORK_DIR/cache/micromamba/.cache \
        "$MICROMAMBA" create --no-rc -y -q -p "$ENVS/glib_runtime" -c "$CONDA_CHANNEL" libglib pcre2
    fi
    for so in libglib-2.0.so.0 libgthread-2.0.so.0 libgobject-2.0.so.0 libgio-2.0.so.0 libgmodule-2.0.so.0 libpcre2-8.so.0; do
      if [ -e "$ENVS/glib_runtime/lib/$so" ]; then
        ln -sfn "$ENVS/glib_runtime/lib/$so" "$ENVS/mesa/lib/$so"
      fi
    done
  fi
}

write_libero_config() {
  echo "[4/5] Writing environment-local LIBERO config ($LIBERO_ENV/etc/libero/config.yaml)..."
  mkdir -p "$LIBERO_ENV/etc/libero" "$WORK_DIR/datasets/libero"
  cat > "$LIBERO_ENV/etc/libero/config.yaml" <<YAML
benchmark_root: $LIBERO_PACKAGE
bddl_files: $LIBERO_PACKAGE/bddl_files
init_states: $LIBERO_PACKAGE/init_files
datasets: $WORK_DIR/datasets/libero
assets: $LIBERO_PACKAGE/assets
YAML
}

verify_libero_smoke() {
  echo "[5/5] Running 1-episode CPU Mesa initial observation smoke check..."
  USER=${USER:-root} \
    LIBERO_MESA_DIR=$ENVS/mesa \
    LIBERO_PYTHON=$PYTHON \
    LIBERO_CONFIG_PATH=$LIBERO_ENV/etc/libero \
    PYTHONPATH=$REPO_ROOT \
    "$PYTHON" -m benchmarks.sim.checker \
    --tool-config "$REPO_ROOT/benchmarks/sim/libero/configs/tool_config.yaml" \
    --env-args '{"suite": "libero_spatial", "task_id": 0, "trial_id": 0}' \
    --log-dir "$WORK_DIR/runs/install_libero_check"
  echo "LIBERO_INSTALL_OK WORK_DIR=$WORK_DIR"
}

require_tools curl tar sha256sum git
install_uv
install_libero_packages
patch_robosuite
install_mesa_and_glib
write_libero_config
verify_libero_smoke
