#!/usr/bin/env python3
"""Self-contained HTTP-Pickle RPC bridge for RoboDojo inside an `nvidia/isaac-sim:5.1.0` container.

Uses AnyDive's built-in `benchmarks.sim` runtime
so any client machine can run `AnyDive` evaluations or streaming RUA sessions over HTTP
(`--robodojo-bridge-url http://<isaac-host>:18766`) without setting up a multi-node Ray cluster.

Usage inside an initialized Isaac Sim 5.1 container:
    export WORK_DIR=/path/to/work_dir
    export ROBODOJO_ROOT=$WORK_DIR/robodojo_runtime/RoboDojo
    export ROBODOJO_KIT_EXTS_DIR=$WORK_DIR/robodojo_runtime/kit_exts
    export OMNI_CONFIG_PATH=$WORK_DIR/robodojo_runtime/omni_config
    export ROBODOJO_LOCAL_DIR=/dev/shm/anydive_robodojo_sim
    export CUDA_HOME=/usr/local/cuda
    python3 benchmarks/deploy/robodojo/robodojo_http_bridge.py --port 18766 --gpu 0
"""
from __future__ import annotations

import argparse
import os
import pickle
import queue
import shutil
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from benchmarks.sim.robodojo.apps import RoboDojoApps
from benchmarks.sim.robodojo.sim_env import RoboDojoSimEnv
from benchmarks.sim.robodojo.mps import MPSDaemon
from benchmarks.sim.env import StatefulEnv
from benchmarks.sim.process import SimulatorProcess
from benchmarks.sim.schemas import ServerContext


def _configure_defaults() -> Path:
    os.environ.setdefault("USER", "root")
    work_dir = Path(os.environ.get("WORK_DIR") or os.environ.get("ANYDIVE_WORK_DIR") or (REPO_ROOT / ".rua_work")).resolve()
    sim_rt = Path(os.environ.get("SIM_RUNTIME_DIR") or (work_dir / "robodojo_runtime")).resolve()
    os.environ.setdefault("ROBODOJO_ROOT", str(sim_rt / "RoboDojo"))
    os.environ.setdefault("ROBODOJO_KIT_EXTS_DIR", str(sim_rt / "kit_exts"))
    os.environ.setdefault("OMNI_CONFIG_PATH", str(sim_rt / "omni_config"))
    os.environ.setdefault("ROBODOJO_LOCAL_DIR", "/dev/shm/anydive_robodojo_sim")
    os.environ.setdefault("CUDA_HOME", "/usr/local/cuda")
    os.environ.setdefault("VK_ICD_FILENAMES", "/etc/vulkan/icd.d/nvidia_icd.json")
    os.environ.setdefault("VK_DRIVER_FILES", "/etc/vulkan/icd.d/nvidia_icd.json")
    return work_dir


class BridgeState:
    def __init__(self, *, gpu_id: int = 0, reuse_warm: bool = False, log_dir: Path) -> None:
        self.gpu_id = gpu_id
        self.reuse_warm = reuse_warm
        self.log_dir = log_dir
        self.cmd_q: queue.Queue[tuple[str, Any, queue.Queue[Any]]] = queue.Queue()
        self.closed = False
        self._worker = threading.Thread(target=self._loop, name="isaac-app-owner", daemon=True)
        self._worker.start()
        reply_q: queue.Queue[Any] = queue.Queue()
        self.cmd_q.put(("init", None, reply_q))
        ok, err = reply_q.get()
        if not ok:
            raise RuntimeError(err)

    def _build_or_reuse_app(self) -> tuple[RoboDojoApps, Path, SimulatorProcess]:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        ctx = ServerContext(
            {"apps_per_gpu": 1},
            self.log_dir,
            [self.gpu_id],
            lambda msg: print(f"[robodojo-bridge] {msg}", flush=True),
        )
        rd_apps = RoboDojoApps(ctx)
        template = rd_apps.local_dir / "template"
        if self.reuse_warm and template.exists() and rd_apps.no_inotify_library_path.exists():
            print(f"[robodojo-bridge] Reusing warmed Kit template at {template}", flush=True)
            app_name = f"{rd_apps.host}-g{self.gpu_id}-a0"
            app_dir = rd_apps.local_dir / app_name
            shutil.rmtree(app_dir, ignore_errors=True)
            shutil.copytree(template, app_dir, symlinks=True)
            label = f"{rd_apps.host}-g{self.gpu_id}-0"
            mps_dir = rd_apps.local_dir / "mps" / label
            shutil.rmtree(mps_dir, ignore_errors=True)
            mps_daemon = MPSDaemon(
                mps_dir,
                self.log_dir / f"mps-{label}.log",
                rd_apps.gpu_uuid_by_index[self.gpu_id],
            )
            mps_daemon.start()
            app = SimulatorProcess(
                app_name,
                RoboDojoSimEnv,
                str(rd_apps.EXEC_ISAAC_PYTHON_PATH),
                rd_apps.context_args(self.gpu_id, app_dir),
                rd_apps.variables(self.gpu_id, app_dir, mps_daemon),
                rd_apps.robodojo_root,
                self.log_dir,
            )
            return rd_apps, template, app

        print("[robodojo-bridge] Initializing 1-GPU RoboDojoApps (full warm-up)...", flush=True)
        apps, _ = rd_apps.setup_apps()
        return rd_apps, template, apps[0]

    def _restart_from_template(self, rd_apps: RoboDojoApps, template: Path, app: SimulatorProcess) -> None:
        try:
            app.close()
            app.wait_or_kill(20.0)
        except Exception:
            pass
        app_name = f"{rd_apps.host}-g{self.gpu_id}-a0"
        app_dir = rd_apps.local_dir / app_name
        shutil.rmtree(app_dir, ignore_errors=True)
        shutil.copytree(template, app_dir, symlinks=True)
        app.start()
        if not app.wait_ready(RoboDojoSimEnv.START_TIMEOUT_S):
            raise RuntimeError(f"Isaac Sim App restart failed; see {app.log_path}")

    def _loop(self) -> None:
        rd_apps: RoboDojoApps | None = None
        template: Path | None = None
        app: SimulatorProcess | None = None
        episode_opened = False

        while True:
            kind, payload, reply_q = self.cmd_q.get()
            try:
                if kind == "init":
                    t0 = time.monotonic()
                    rd_apps, template, app = self._build_or_reuse_app()
                    app.start()
                    if not app.wait_ready(RoboDojoSimEnv.START_TIMEOUT_S):
                        raise RuntimeError(f"Isaac Sim App failed to become ready; see {app.log_path}")
                    episode_opened = False
                    print(f"[robodojo-bridge] READY in {time.monotonic() - t0:.1f}s!", flush=True)
                    reply_q.put((True, None))
                elif kind == "reset":
                    t0 = time.monotonic()
                    if app is not None and rd_apps is not None and template is not None:
                        self._restart_from_template(rd_apps, template, app)
                    episode_opened = False
                    print(f"[robodojo-bridge] RESET & READY in {time.monotonic() - t0:.1f}s", flush=True)
                    reply_q.put((True, b"RESET_OK"))
                elif kind == "call":
                    assert app is not None and rd_apps is not None and template is not None
                    req = pickle.loads(payload)
                    op = req.get("op")
                    if op == StatefulEnv.OPEN_OP and episode_opened:
                        self._restart_from_template(rd_apps, template, app)
                    timeout = RoboDojoSimEnv.OPEN_TIMEOUT_S if op == StatefulEnv.OPEN_OP else RoboDojoSimEnv.STEP_TIMEOUT_S
                    if op == StatefulEnv.OPEN_OP:
                        episode_opened = True
                    raw = app.call(req, timeout)
                    reply_q.put((True, raw))
                elif kind == "close":
                    if app is not None and not self.closed:
                        self.closed = True
                        try:
                            app.close()
                            app.wait_or_kill(20.0)
                        except Exception:
                            pass
                    reply_q.put((True, None))
                    return
            except Exception as exc:
                reply_q.put((False, f"{type(exc).__name__}: {exc}"))

    def call_raw(self, req_bytes: bytes) -> bytes:
        rq: queue.Queue[Any] = queue.Queue()
        self.cmd_q.put(("call", req_bytes, rq))
        ok, val = rq.get()
        return val if ok else pickle.dumps({"error": val})

    def reset(self) -> bytes:
        rq: queue.Queue[Any] = queue.Queue()
        self.cmd_q.put(("reset", None, rq))
        ok, val = rq.get()
        if not ok:
            raise RuntimeError(val)
        return val

    def close(self) -> None:
        if self.closed:
            return
        rq: queue.Queue[Any] = queue.Queue()
        self.cmd_q.put(("close", None, rq))
        rq.get()


def main() -> None:
    work_dir = _configure_defaults()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=18766)
    ap.add_argument("--gpu", type=int, default=0)
    ap.add_argument("--reuse-warm", action="store_true", help="Reuse warmed Kit template in ROBODOJO_LOCAL_DIR")
    ap.add_argument("--log-dir", default="", help="Directory for Kit & MPS logs")
    args = ap.parse_args()

    log_dir = (
        Path(args.log_dir)
        if args.log_dir
        else (work_dir / "runs" / "robodojo_http_bridge_logs" if work_dir.exists() else Path(tempfile.mkdtemp()))
    )
    state = BridgeState(gpu_id=args.gpu, reuse_warm=args.reuse_warm, log_dir=log_dir)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *a: Any) -> None:
            return

        def do_GET(self) -> None:
            if self.path == "/health":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"OK")
            else:
                self.send_response(404)
                self.end_headers()

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length) if length > 0 else b""
            if self.path == "/call":
                out = state.call_raw(body)
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
            elif self.path == "/reset":
                out = state.reset()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(out)
            elif self.path == "/shutdown":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"SHUTTING_DOWN")
                threading.Thread(target=lambda: (state.close(), server.shutdown()), daemon=True).start()
            else:
                self.send_response(404)
                self.end_headers()

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"[robodojo-bridge] Listening on http://{args.host}:{args.port} (GPU {args.gpu})", flush=True)
    try:
        server.serve_forever()
    finally:
        state.close()


if __name__ == "__main__":
    main()
