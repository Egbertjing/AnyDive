#!/usr/bin/env bash

if ((BASH_VERSINFO[0] * 100 + BASH_VERSINFO[1] < 404)); then
  echo "Installer requires bash >= 4.4 (current: $BASH_VERSION)" >&2
  exit 1
fi

DEPLOY_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
REPO_ROOT=$(cd "$DEPLOY_DIR/../.." && pwd -P)

WORK_DIR=${WORK_DIR:-${ANYDIVE_WORK_DIR:-$REPO_ROOT/.rua_work}}
mkdir -p "$WORK_DIR" "$WORK_DIR"/{bin,cache,datasets,envs,runs,src}
WORK_DIR=$(cd "$WORK_DIR" && pwd -P)
ENVS=$WORK_DIR/envs

UV_VERSION=0.12.24
UV_RELEASES_URL=https://github.com/astral-sh/uv/releases/download
UV_SHA256_aarch64=5231be65f496304623895dacdbf1de8504fec90303684bdf05805aa34414dd21
UV_SHA256_x86_64=b4dfaef47d491a7296981f8374a4595f55dbf84e8937c8ecd2983574d8bb3da6

MICROMAMBA_VERSION=2.9.0
MICROMAMBA_BUILD=0
MICROMAMBA_RELEASES_URL=https://github.com/mamba-org/micromamba-releases/releases/download
MICROMAMBA_SHA256_aarch64=9f93b974adcb4d166996af969b6cd371287d1a3e52733704727884d9b74cb7a7
MICROMAMBA_SHA256_x86_64=366cd9cd8be14df1ab8ed50352a82111082a36686b2d389fdb79a92c3fafb3e3
CONDA_CHANNEL=conda-forge

LIBERO_PYTHON_VERSION=3.10.22
LIBERO_URL=https://github.com/Lifelong-Robot-Learning/LIBERO.git
LIBERO_COMMIT=8f1084e3132a39270c3a13ebe37270a43ece2a01

ROBODOJO_PYTHON_VERSION=3.12.15
ROBODOJO_URL=https://github.com/RoboDojo-Benchmark/RoboDojo.git
ROBODOJO_COMMIT=1c1755931445fa74c4ccf3a6dcd240fc9bf2f85e
NVIDIA_DRIVERS_URL=https://us.download.nvidia.com/XFree86/Linux-x86_64

MACHINE_TYPE=$(uname -m)
if [ "$MACHINE_TYPE" != x86_64 ] && [ "$MACHINE_TYPE" != aarch64 ]; then
  echo "Unsupported architecture: $MACHINE_TYPE (expected x86_64 or aarch64)" >&2
  exit 1
fi

export USER=${USER:-$(id -un 2>/dev/null || echo root)}
export PATH=$WORK_DIR/bin:$PATH
export UV_PYTHON_INSTALL_DIR=$ENVS/uv-python
export UV_CACHE_DIR=$WORK_DIR/cache/uv
export UV_TOOL_DIR=$WORK_DIR/cache/uv_tools
export UV_CREDENTIALS_DIR=$WORK_DIR/cache/uv_credentials
export UV_LOCK_TIMEOUT=3600
export UV_PYTHON_PREFERENCE=only-managed
export UV_NO_CONFIG=1
export PIP_CACHE_DIR=$WORK_DIR/cache/pip
export PIP_DISABLE_PIP_VERSION_CHECK=1

MICROMAMBA=$ENVS/micromamba/bin/micromamba
export MAMBA_ROOT_PREFIX=$ENVS/micromamba/root

require_tools() {
  local tool missing=()
  for tool in "$@"; do
    command -v "$tool" >/dev/null || missing+=("$tool")
  done
  if [ "${#missing[@]}" -gt 0 ]; then
    echo "Missing required system commands on $(hostname): ${missing[*]}" >&2
    exit 1
  fi
}

download_checked() {
  local url=$1 sha256=$2 dest=$3
  mkdir -p "$(dirname "$dest")"
  curl -fsSL --retry 4 --connect-timeout 20 -o "$dest.partial" "$url"
  if ! echo "$sha256  $dest.partial" | sha256sum --check --quiet -; then
    rm -f "$dest.partial"
    echo "SHA-256 mismatch for $url (expected $sha256)" >&2
    exit 1
  fi
  mv "$dest.partial" "$dest"
}

inputs_hash() {
  sha256sum | cut -d ' ' -f 1
}

is_made_from() {
  [ -f "$1" ] && [ "$(< "$1")" = "$2" ]
}

install_uv() {
  local archive=uv-$MACHINE_TYPE-unknown-linux-gnu
  local sha256_name=UV_SHA256_$MACHINE_TYPE
  if [ "$("$WORK_DIR/bin/uv" --version 2>/dev/null | cut -d ' ' -f 2)" != "$UV_VERSION" ]; then
    download_checked "$UV_RELEASES_URL/$UV_VERSION/$archive.tar.gz" "${!sha256_name}" "$WORK_DIR/cache/$archive.tar.gz"
    tar -xzf "$WORK_DIR/cache/$archive.tar.gz" -C "$WORK_DIR/bin" --strip-components=1 "$archive/uv" "$archive/uvx"
    rm -f "$WORK_DIR/cache/$archive.tar.gz"
  fi
  "$WORK_DIR/bin/uv" --version
}

create_environment() {
  local environment=$1 python_version=$2
  local current_ver
  current_ver=$("$environment/bin/python" -c 'import platform; print(platform.python_version())' 2>/dev/null || true)
  if [ "$current_ver" != "$python_version" ]; then
    "$WORK_DIR/bin/uv" venv --clear --python "$python_version" "$environment"
  fi
}

install_micromamba() {
  local platform=linux-64
  [ "$MACHINE_TYPE" = aarch64 ] && platform=linux-aarch64
  local sha256_name=MICROMAMBA_SHA256_$MACHINE_TYPE
  if [ "$("$MICROMAMBA" --version 2>/dev/null)" != "$MICROMAMBA_VERSION" ]; then
    download_checked "$MICROMAMBA_RELEASES_URL/$MICROMAMBA_VERSION-$MICROMAMBA_BUILD/micromamba-$platform" \
      "${!sha256_name}" "$MICROMAMBA"
    chmod +x "$MICROMAMBA"
  fi
}

install_conda_prefix() {
  local prefix=$1
  local mamba_home=$WORK_DIR/cache/micromamba
  local inputs list list_args=()
  shift
  inputs=$(cat "$@" <(echo "$CONDA_CHANNEL $MACHINE_TYPE") | inputs_hash)
  if is_made_from "$prefix/.anydive_inputs" "$inputs"; then
    return
  fi
  for list in "$@"; do
    list_args+=(--file "$list")
  done
  install_micromamba
  rm -rf "$prefix"
  HOME=$mamba_home XDG_CACHE_HOME=$mamba_home/.cache \
    "$MICROMAMBA" create --no-rc -y -q -p "$prefix" -c "$CONDA_CHANNEL" "${list_args[@]}"
  echo "$inputs" > "$prefix/.anydive_inputs"
}
