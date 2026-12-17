#!/usr/bin/env python3
from __future__ import annotations

import gzip
import io
import json
import os
import sys
import urllib.request
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_WORK_DIR = Path(os.environ.get("WORK_DIR") or os.environ.get("ANYDIVE_WORK_DIR") or (REPO_ROOT / ".rua_work"))
DEFAULT_KIT_EXTS_DIR = Path(
    os.environ.get("ROBODOJO_KIT_EXTS_DIR") or (DEFAULT_WORK_DIR / "robodojo_runtime" / "kit_exts")
)

REGISTRIES = [
    "https://ovextensionsprod.blob.core.windows.net/exts/kit/prod/107/shared",
    "https://ovextensionsprod.blob.core.windows.net/exts/kit/prod/sdk/107.3/69cbf6ad",
]


def fetch_ext(ext_name: str, version: str | None = None, kit_exts_dir: Path = DEFAULT_KIT_EXTS_DIR) -> Path:
    candidates: list[tuple[str, dict]] = []
    for base in REGISTRIES:
        url = f"{base}/v2/packages/{ext_name}.gz"
        try:
            raw = urllib.request.urlopen(url, timeout=20).read()
            txt = gzip.decompress(raw).decode("utf-8")
        except Exception:
            continue
        for line in txt.splitlines():
            if not line.strip():
                continue
            pkg_id, _, rest = line.partition(" ")
            if not rest:
                continue
            meta = json.loads(rest)
            pkg = meta.get("package", {})
            if version and pkg.get("version") != version:
                continue
            target = pkg.get("target") or {}
            plats = target.get("platform") or []
            pys = target.get("python") or []
            kits = target.get("kit") or []
            cfgs = target.get("config") or []
            if plats and "linux-x86_64" not in plats:
                continue
            if pys and "cp311" not in pys:
                continue
            if cfgs and "release" not in cfgs:
                continue
            if kits and not any(str(k).startswith("107.3") for k in kits):
                continue
            candidates.append((pkg_id, pkg))
    if not candidates:
        raise SystemExit(f"No matching linux-x86_64/cp311/107.3 package found for {ext_name} version={version}")
    candidates.sort(key=lambda x: (x[1].get("version", ""), x[0]), reverse=True)
    pkg_id, pkg = candidates[0]
    archive_url = pkg["archivePath"]
    dest = kit_exts_dir / pkg_id
    if (dest / "config" / "extension.toml").is_file():
        print(f"[cached] {pkg_id} -> {dest}", flush=True)
        return dest
    dest.mkdir(parents=True, exist_ok=True)
    print(f"Downloading {pkg_id} from {archive_url} ...", flush=True)
    zbytes = urllib.request.urlopen(archive_url, timeout=60).read()
    with zipfile.ZipFile(io.BytesIO(zbytes)) as zf:
        zf.extractall(dest)
    toml = dest / "config" / "extension.toml"
    assert toml.is_file(), f"Missing {toml} after extraction!"
    print(f"Extracted {pkg_id} ({len(zbytes) / 1e6:.2f} MB) -> {dest}", flush=True)
    return dest


if __name__ == "__main__":
    ext = sys.argv[1] if len(sys.argv) >= 2 else "isaacsim.asset.importer.urdf"
    ver = sys.argv[2] if len(sys.argv) >= 3 else "2.4.31"
    fetch_ext(ext, ver)
