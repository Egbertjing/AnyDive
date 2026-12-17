from __future__ import annotations

import asyncio
import os
import pickle
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from multiprocessing import Pipe
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any

from benchmarks.core.env import EnvSessionError, EpisodeLostError

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_WORK_DIR = REPO_ROOT / ".rua_work"


@dataclass(frozen=True)
class SimRuntimePaths:
    repo_root: Path
    work_dir: Path

    @classmethod
    def resolve(
        cls,
        work_dir: str | Path | None = None,
        repo_root: str | Path | None = None,
    ) -> SimRuntimePaths:
        rr = Path(repo_root or REPO_ROOT)
        wd = Path(work_dir or os.environ.get("ANYDIVE_WORK_DIR") or os.environ.get("WORK_DIR") or DEFAULT_WORK_DIR)
        return cls(repo_root=rr, work_dir=wd)

    @property
    def libero_python(self) -> Path:
        return Path(os.environ.get("LIBERO_PYTHON") or (self.work_dir / "envs" / "libero" / "bin" / "python"))

    @property
    def libero_mesa_dir(self) -> Path:
        return Path(os.environ.get("LIBERO_MESA_DIR") or (self.work_dir / "envs" / "mesa"))

    @property
    def libero_config_path(self) -> Path:
        return Path(os.environ.get("LIBERO_CONFIG_PATH") or (self.work_dir / "envs" / "libero" / "etc" / "libero"))

    @property
    def robodojo_root(self) -> Path:
        return Path(os.environ.get("ROBODOJO_ROOT") or (self.work_dir / "robodojo_runtime" / "RoboDojo"))

    @property
    def robodojo_omni_config(self) -> Path:
        return Path(os.environ.get("OMNI_CONFIG_PATH") or (self.work_dir / "robodojo_runtime" / "omni_config"))


def build_libero_subprocess_env(paths: SimRuntimePaths) -> dict[str, str]:
    mesa_dir = paths.libero_mesa_dir
    user = os.environ.get("USER") or "root"
    tmpdir = os.environ.get("TMPDIR", "/tmp")
    xdg_dir = os.path.join(tmpdir, f"xdg_{user}")
    os.makedirs(xdg_dir, exist_ok=True)

    existing_ld = os.environ.get("LD_LIBRARY_PATH", "")
    ld_path = f"{mesa_dir}/lib" + (f"{os.pathsep}{existing_ld}" if existing_ld else "")

    existing_pp = os.environ.get("PYTHONPATH", "")
    py_path = str(paths.repo_root) + (f"{os.pathsep}{existing_pp}" if existing_pp else "")

    return {
        **os.environ,
        "USER": user,
        "PYTHONPATH": py_path,
        "LIBERO_PYTHON": str(paths.libero_python),
        "LIBERO_MESA_DIR": str(mesa_dir),
        "LIBERO_CONFIG_PATH": str(paths.libero_config_path),
        "LD_LIBRARY_PATH": ld_path,
        "__EGL_VENDOR_LIBRARY_FILENAMES": f"{mesa_dir}/share/glvnd/egl_vendor.d/50_mesa.json",
        "LIBGL_DRIVERS_PATH": f"{mesa_dir}/lib/dri",
        "GALLIUM_DRIVER": "llvmpipe",
        "LIBGL_ALWAYS_SOFTWARE": "1",
        "LP_NUM_THREADS": os.environ.get("LP_NUM_THREADS", "4"),
        "XDG_RUNTIME_DIR": xdg_dir,
        "CUDA_VISIBLE_DEVICES": "",
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "NUMEXPR_NUM_THREADS": "1",
        "__GL_SHADER_DISK_CACHE_PATH": f"/tmp/nvidia-glcache-{os.getuid()}",
    }


class LocalSubprocessBackend:
    def __init__(
        self,
        *,
        env_class_path: str,
        python_executable: str | Path,
        env_vars: dict[str, str],
        cwd: str | Path,
        context_args: list[str] | None = None,
        log_dir: str | Path | None = None,
        start_timeout_s: float = 600.0,
        call_timeout_s: float = 180.0,
    ) -> None:
        self.env_class_path = env_class_path
        self.python_executable = str(python_executable)
        self.env_vars = dict(env_vars)
        self.cwd = str(cwd)
        self.context_args = list(context_args or [])
        self.log_dir = Path(log_dir) if log_dir else Path(tempfile.mkdtemp(prefix="anydive_rua_sim_"))
        self.start_timeout_s = start_timeout_s
        self.call_timeout_s = call_timeout_s

        self._popen: subprocess.Popen[bytes] | None = None
        self._conn: Connection | None = None
        self._log_path: Path | None = None
        self._start_n = 0
        self._lock = asyncio.Lock()

    @property
    def log_path(self) -> Path | None:
        return self._log_path

    def _ensure_started_sync(self) -> None:
        if self._popen is not None and self._popen.poll() is None and self._conn is not None:
            return
        self._stop_sync()
        if not Path(self.python_executable).exists():
            raise FileNotFoundError(
                f"Simulator Python not found at {self.python_executable!r}. "
                "Run `bash benchmarks/deploy/libero/install_libero.sh` (or set WORK_DIR / LIBERO_PYTHON)."
            )

        self.log_dir.mkdir(parents=True, exist_ok=True)
        self._start_n += 1
        self._log_path = self.log_dir / f"sim-{self._start_n}.log"
        conn, child_end = Pipe()

        cmd = [
            self.python_executable,
            "-u",
            "-m",
            "benchmarks.sim.process",
            "--env",
            self.env_class_path,
            "--fd",
            str(child_end.fileno()),
            "--",
            *self.context_args,
        ]
        with self._log_path.open("ab") as log_file:
            self._popen = subprocess.Popen(
                cmd,
                cwd=self.cwd,
                env=self.env_vars,
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                pass_fds=(child_end.fileno(),),
                start_new_session=True,
            )
        child_end.close()
        self._conn = conn

        if not conn.poll(self.start_timeout_s):
            self._stop_sync()
            raise TimeoutError(
                f"Simulator {self.env_class_path} did not become ready within {self.start_timeout_s:.0f}s; "
                f"see {self._log_path}"
            )
        try:
            ready = conn.recv_bytes()
        except EOFError as exc:
            self._stop_sync()
            tail = _tail_log(self._log_path)
            raise EnvSessionError(
                f"Simulator {self.env_class_path} exited during startup (see {self._log_path}):\n{tail}"
            ) from exc
        if pickle.loads(ready) != "ready":
            self._stop_sync()
            raise EnvSessionError(f"Unexpected ready handshake from {self.env_class_path}")

    def _call_sync(self, request: dict[str, Any], *, timeout_s: float | None = None) -> dict[str, Any]:
        self._ensure_started_sync()
        assert self._conn is not None
        timeout = timeout_s if timeout_s is not None else self.call_timeout_s
        try:
            self._conn.send(request)
            if not self._conn.poll(timeout):
                self._stop_sync()
                raise EpisodeLostError(
                    f"Simulator {self.env_class_path} timed out after {timeout:.0f}s; see {self._log_path}"
                )
            raw = self._conn.recv_bytes()
        except (EOFError, OSError) as exc:
            self._stop_sync()
            raise EpisodeLostError(
                f"Simulator {self.env_class_path} closed pipe ({type(exc).__name__}); see {self._log_path}"
            ) from exc

        result = pickle.loads(raw)
        if isinstance(result, dict) and "error" in result:
            raise EnvSessionError(f"{result['error']}\n(simulator log: {self._log_path})")
        return result

    def _stop_sync(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except OSError:
                pass
            self._conn = None
        if self._popen is not None:
            try:
                self._popen.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(self._popen.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                try:
                    self._popen.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    pass
            self._popen = None

    async def call(self, request: dict[str, Any], *, timeout_s: float | None = None) -> dict[str, Any]:
        async with self._lock:
            return await asyncio.to_thread(self._call_sync, request, timeout_s=timeout_s)

    async def restart(self) -> None:
        async with self._lock:
            await asyncio.to_thread(self._stop_sync)

    async def close(self) -> None:
        await self.restart()


class RayPoolBackend:
    def __init__(
        self,
        *,
        env_class_path: str,
        stateful: bool,
        repo_root: str | Path | None = None,
        ray_address: str | None = None,
    ) -> None:
        self.env_class_path = env_class_path
        self.stateful = stateful
        self.repo_root = Path(repo_root or REPO_ROOT)
        self.ray_address = ray_address or os.environ.get("RAY_ADDRESS")
        self._client: Any = None

    def _ensure_client(self) -> Any:
        if self._client is not None:
            return self._client
        if str(self.repo_root) not in sys.path:
            sys.path.insert(0, str(self.repo_root))
        try:
            import pkgutil
            import ray
        except ImportError as exc:
            raise RuntimeError("Ray is required for --backend ray.") from exc

        from benchmarks.sim.client import StatefulClient, StatelessClient

        if not ray.is_initialized():
            ray.init(address=self.ray_address or "auto", ignore_reinit_error=True)

        env_cls = pkgutil.resolve_name(self.env_class_path)
        self._client = StatefulClient(env_cls) if self.stateful else StatelessClient(env_cls)
        return self._client

    async def open(self, uid: str, env_args: dict[str, Any]) -> dict[str, Any]:
        from benchmarks.sim.env import EpisodeLost

        client = self._ensure_client()
        try:
            return await client.open(uid, env_args)
        except EpisodeLost as exc:
            raise EpisodeLostError(str(exc)) from exc

    async def step(self, uid: str, action: dict[str, dict[str, float]]) -> dict[str, Any]:
        from benchmarks.sim.env import EpisodeLost

        client = self._ensure_client()
        try:
            return await client.step(uid, action)
        except EpisodeLost as exc:
            raise EpisodeLostError(str(exc)) from exc

    async def close_episode(self, uid: str) -> None:
        if self._client is not None:
            await self._client.close(uid)


def _tail_log(path: Path | None, max_lines: int = 30) -> str:
    if path is None or not path.exists():
        return "<no log file>"
    lines = path.read_text(errors="replace").splitlines()
    return "\n".join(lines[-max_lines:])
