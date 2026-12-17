#!/usr/bin/env python3
from __future__ import annotations

import concurrent.futures
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

REPO_ROOT = Path(__file__).resolve().parents[3]
WORK_DIR = Path(os.environ.get("WORK_DIR") or os.environ.get("ANYDIVE_WORK_DIR") or (REPO_ROOT / ".rua_work")).resolve()
SIM_RUNTIME_DIR = Path(os.environ.get("SIM_RUNTIME_DIR") or (WORK_DIR / "robodojo_runtime")).resolve()
CONTENT_ROOT = SIM_RUNTIME_DIR / "omni_content" / "omniverse-content-production"
OMNI_CONFIG_FILE = SIM_RUNTIME_DIR / "omni_config" / "omniverse.toml"

SEED_URLS = [
    "http://omniverse-content-production.s3-us-west-2.amazonaws.com/Materials/Base/Metals/Aluminum_Anodized.mdl",
    "http://omniverse-content-production.s3-us-west-2.amazonaws.com/Materials/Base/Metals/Aluminum_Cast.mdl",
    "http://omniverse-content-production.s3-us-west-2.amazonaws.com/Materials/Base/Plastics/Plastic_ABS.mdl",
    "https://omniverse-content-production.s3.us-west-2.amazonaws.com/Materials/2023_1/Base/Metals/Aluminum_Anodized.mdl",
    "https://omniverse-content-production.s3.us-west-2.amazonaws.com/Materials/2023_1/Base/Metals/Aluminum_Cast.mdl",
    "https://omniverse-content-production.s3.us-west-2.amazonaws.com/Materials/2023_1/Base/Plastics/Plastic_ABS.mdl",
]

TEXTURE_PATTERN = re.compile(rb'texture_2d\(\s*"([^"]+)"')
REL_IMPORT_PATTERN = re.compile(rb"import\s+\.::([A-Za-z0-9_]+)")
QUOTED_MDL_PATTERN = re.compile(rb'"([^"]+\.mdl)"')


def _to_https(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme == "http":
        parts = parts._replace(scheme="https")
    return urlunsplit(parts)


def download_file(url: str, dest: Path) -> bytes:
    dl_url = _to_https(url)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and dest.stat().st_size > 0:
        return dest.read_bytes()
    partial = dest.with_name(dest.name + ".partial")
    subprocess.run(
        ["curl", "-fsSL", "--retry", "4", "--connect-timeout", "20", "-o", str(partial), dl_url],
        check=True,
    )
    partial.rename(dest)
    return dest.read_bytes()


def main() -> None:
    CONTENT_ROOT.mkdir(parents=True, exist_ok=True)
    (CONTENT_ROOT / "Assets" / "Isaac" / "5.1" / "Isaac").mkdir(parents=True, exist_ok=True)

    mdl_queue = list(SEED_URLS)
    seen: set[str] = set()
    asset_urls: list[tuple[str, Path]] = []
    fetched: int = 0

    while mdl_queue:
        url = mdl_queue.pop(0)
        rel_path = urlsplit(url).path.lstrip("/")
        if rel_path in seen:
            continue
        seen.add(rel_path)
        dest = CONTENT_ROOT / rel_path
        data = download_file(url, dest)
        fetched += 1

        if rel_path.endswith(".mdl"):
            for ref in TEXTURE_PATTERN.findall(data):
                ref_s = ref.decode("utf-8")
                if ref_s:
                    next_url = urljoin(url, ref_s)
                    next_rel = urlsplit(next_url).path.lstrip("/")
                    if next_rel not in seen:
                        seen.add(next_rel)
                        asset_urls.append((next_url, CONTENT_ROOT / next_rel))
            for mod in REL_IMPORT_PATTERN.findall(data):
                mdl_queue.append(urljoin(url, f"./{mod.decode('utf-8')}.mdl"))
            for qmdl in QUOTED_MDL_PATTERN.findall(data):
                qmdl_s = qmdl.decode("utf-8")
                if qmdl_s.startswith((".", "/")):
                    mdl_queue.append(urljoin(url, qmdl_s))

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        for fut in concurrent.futures.as_completed([pool.submit(download_file, u, d) for u, d in asset_urls]):
            fut.result()
            fetched += 1

    target_uri = f"file://{CONTENT_ROOT}/"
    toml_content = (
        "[aliases]\n"
        f'"http://omniverse-content-production.s3-us-west-2.amazonaws.com/" = "{target_uri}"\n'
        f'"https://omniverse-content-production.s3-us-west-2.amazonaws.com/" = "{target_uri}"\n'
        f'"http://omniverse-content-production.s3.us-west-2.amazonaws.com/" = "{target_uri}"\n'
        f'"https://omniverse-content-production.s3.us-west-2.amazonaws.com/" = "{target_uri}"\n'
    )
    OMNI_CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    OMNI_CONFIG_FILE.write_text(toml_content, encoding="utf-8")
    print(f"Staged {fetched} Omniverse S3 files -> {OMNI_CONFIG_FILE}", flush=True)


if __name__ == "__main__":
    main()
