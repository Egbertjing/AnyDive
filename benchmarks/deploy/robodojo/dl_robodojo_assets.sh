#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd -P)
source "$SCRIPT_DIR/../common.sh"

SIM_RUNTIME_DIR=${SIM_RUNTIME_DIR:-$WORK_DIR/robodojo_runtime}
ROBODOJO=${ROBODOJO_ROOT:-$SIM_RUNTIME_DIR/RoboDojo}
ASSET_SOURCE=${ASSET_SOURCE:-modelscope}
STAGE_TMP=${STAGE_TMP:-/tmp/anydive_robodojo_assets}

install_uv
mkdir -p "$ROBODOJO/Assets" "$STAGE_TMP"

if [ "$ASSET_SOURCE" = "hf" ]; then
  echo "[1/3] Downloading RoboDojo Assets/** from Hugging Face Hub..."
  HF_HOME=$WORK_DIR/cache/hf "$WORK_DIR/bin/uvx" --from "huggingface_hub>=0.34,<1.0" \
    hf download --repo-type dataset RoboDojo-Benchmark/RoboDojo \
    --include "Assets/**" --local-dir "$STAGE_TMP" --max-workers 16
else
  echo "[1/3] Downloading RoboDojo Assets/** via ModelScope CDN..."
  "$WORK_DIR/bin/uvx" --from modelscope python -c "
from modelscope.hub.snapshot_download import dataset_snapshot_download
out = dataset_snapshot_download(
    dataset_id='RoboDojo-Benchmark/RoboDojo',
    allow_patterns=['Assets/**'],
    local_dir='$STAGE_TMP',
    max_workers=16,
)
print('Downloaded to:', out)
"
fi

echo "[2/3] Syncing Assets -> $ROBODOJO/Assets ..."
cp -a "$STAGE_TMP/Assets/." "$ROBODOJO/Assets/"
rm -rf "$STAGE_TMP"
for d in Robots Object Material Eval_Layout; do
  test -d "$ROBODOJO/Assets/$d" || { echo "Missing expected directory: $ROBODOJO/Assets/$d" >&2; exit 1; }
done

echo "[3/3] Updating RoboDojo embodiment CuRobo YAML paths..."
PY_BIN="$ENVS/robodojo/bin/python"
[ -x "$PY_BIN" ] || PY_BIN="python3"
(cd "$ROBODOJO" && "$PY_BIN" utils/update_embodiment_config_path.py)
echo "ROBODOJO_ASSETS_READY=$ROBODOJO/Assets"
