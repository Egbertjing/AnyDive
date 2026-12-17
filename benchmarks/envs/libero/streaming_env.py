from __future__ import annotations

import asyncio
import os
import pickle
import signal
import subprocess
import tempfile
import time
from multiprocessing import Pipe
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any, Protocol

from benchmarks.core.env import EnvSessionError, EpisodeLostError
from benchmarks.core.schema import (
    ActionStatus,
    CameraFrame,
    ClockMode,
    EnvEvent,
    EnvSpec,
    EpisodeSpec,
    Observation,
)
from benchmarks.core.streaming import StreamingBenchmarkEnv, VideoFramePacket
from benchmarks.envs.libero.env import (
    LIBERO_ACTION_SCHEMA,
    LIBERO_CAMERAS,
    LIBERO_CONTROL_HZ,
    LIBERO_ENVIRONMENT_PROMPT,
    LIBERO_MAX_STEPS_BY_SUITE,
)
from benchmarks.envs.sim_bridge import SimRuntimePaths, build_libero_subprocess_env

STREAMING_LIBERO_SPEC = EnvSpec(
    name="libero_streaming",
    version="anydive-stream-v1",
    domain="rua",
    env_class="benchmarks.sim.libero.sim_env.LiberoSimEnv",
    cameras=LIBERO_CAMERAS,
    action_schema=LIBERO_ACTION_SCHEMA,
    environment_prompt=LIBERO_ENVIRONMENT_PROMPT,
    control_hz=LIBERO_CONTROL_HZ,
    stateful=True,
    supported_clocks=(ClockMode.PAUSED, ClockMode.VIRTUAL, ClockMode.WALLCLOCK),
    image_size=(512, 512),
    data_source_key="suite",
)

_WORKER_SCRIPT = Path(__file__).with_name("streaming_worker.py")


class StreamingWorkerBackend(Protocol):
    async def call(self, request: dict[str, Any], *, timeout_s: float | None = None) -> dict[str, Any]: ...
    async def close(self) -> None: ...


class _LocalStreamingWorkerProcess:
    def __init__(
        self,
        *,
        paths: SimRuntimePaths,
        log_dir: str | Path | None = None,
        start_timeout_s: float = 600.0,
        call_timeout_s: float = 120.0,
    ) -> None:
        self._paths = paths
        self._log_dir = Path(log_dir) if log_dir else Path(tempfile.mkdtemp(prefix="anydive_libero_stream_"))
        self._start_timeout_s = start_timeout_s
        self._call_timeout_s = call_timeout_s
        self._popen: subprocess.Popen[bytes] | None = None
        self._conn: Connection | None = None
        self._log_path: Path | None = None
        self._lock = asyncio.Lock()

    def _ensure_started_sync(self) -> None:
        if self._popen is not None and self._popen.poll() is None and self._conn is not None:
            return
        self._stop_sync()
        py = self._paths.libero_python
        if not py.exists():
            raise FileNotFoundError(f"LIBERO Python not found at {py!r}")
        self._log_dir.mkdir(parents=True, exist_ok=True)
        self._log_path = self._log_dir / "streaming_worker.log"
        conn, child_end = Pipe()
        env_vars = build_libero_subprocess_env(self._paths)
        with self._log_path.open("ab") as lf:
            self._popen = subprocess.Popen(
                [str(py), "-u", str(_WORKER_SCRIPT), "--fd", str(child_end.fileno())],
                cwd=str(self._paths.repo_root),
                env=env_vars,
                stdin=subprocess.DEVNULL,
                stdout=lf,
                stderr=subprocess.STDOUT,
                pass_fds=(child_end.fileno(),),
                start_new_session=True,
            )
        child_end.close()
        self._conn = conn
        if not conn.poll(self._start_timeout_s):
            self._stop_sync()
            raise TimeoutError(f"Streaming LIBERO worker timed out on startup; see {self._log_path}")
        try:
            ready = pickle.loads(conn.recv_bytes())
        except EOFError as exc:
            self._stop_sync()
            raise EnvSessionError(f"Streaming LIBERO worker died on startup; see {self._log_path}") from exc
        if ready != "ready":
            self._stop_sync()
            raise EnvSessionError(f"Unexpected handshake from streaming worker: {ready!r}")

    def _call_sync(self, request: dict[str, Any], timeout_s: float | None = None) -> dict[str, Any]:
        self._ensure_started_sync()
        assert self._conn is not None
        t = timeout_s if timeout_s is not None else self._call_timeout_s
        try:
            self._conn.send(request)
            if not self._conn.poll(t):
                self._stop_sync()
                raise EpisodeLostError(f"Streaming LIBERO worker timed out ({t:.0f}s)")
            reply = pickle.loads(self._conn.recv_bytes())
        except (EOFError, OSError) as exc:
            self._stop_sync()
            raise EpisodeLostError(f"Streaming LIBERO worker pipe broken: {exc}") from exc
        if isinstance(reply, dict) and "error" in reply:
            raise EnvSessionError(f"{reply['error']}\n(log: {self._log_path})")
        return reply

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
            return await asyncio.to_thread(self._call_sync, request, timeout_s)

    async def close(self) -> None:
        async with self._lock:
            await asyncio.to_thread(self._stop_sync)


class StatefulStreamingLiberoEnv(StreamingBenchmarkEnv):
    def __init__(
        self,
        *,
        backend: StreamingWorkerBackend | None = None,
        work_dir: str | Path | None = None,
        log_dir: str | Path | None = None,
        frame_size: int = 512,
        max_steps_override: int | None = None,
        keep_process_alive: bool = True,
        continuous_session: bool = False,
    ) -> None:
        self._paths = SimRuntimePaths.resolve(work_dir)
        self._backend: StreamingWorkerBackend = backend or _LocalStreamingWorkerProcess(
            paths=self._paths, log_dir=log_dir
        )
        self._owns_backend = backend is None
        self._frame_size = frame_size
        self._max_steps_override = max_steps_override
        self._keep_process_alive = keep_process_alive
        self._continuous_session = continuous_session

        self._episode: EpisodeSpec | None = None
        self._clock_mode = ClockMode.WALLCLOCK
        self._stream_hz = 5.0
        self._chunk_steps = 4
        self._seq = 0
        self._wall_open = 0.0
        self._instruction = ""
        self._action_counter = 0

    @property
    def spec(self) -> EnvSpec:
        return STREAMING_LIBERO_SPEC

    async def start_stream(
        self,
        episode: EpisodeSpec,
        *,
        stream_hz: float = 5.0,
        clock_mode: ClockMode = ClockMode.WALLCLOCK,
    ) -> VideoFramePacket:
        suite = str(episode.env_args["suite"])
        if suite not in LIBERO_MAX_STEPS_BY_SUITE:
            raise ValueError(f"Unknown LIBERO suite {suite!r}")

        self._episode = episode
        self._clock_mode = clock_mode
        self._stream_hz = max(0.5, min(LIBERO_CONTROL_HZ, float(stream_hz)))
        self._chunk_steps = max(1, int(round(LIBERO_CONTROL_HZ / self._stream_hz)))
        self._seq = 0
        self._wall_open = time.monotonic()

        max_steps = (
            self._max_steps_override
            if self._max_steps_override is not None
            else (100_000 if self._continuous_session else LIBERO_MAX_STEPS_BY_SUITE[suite])
        )

        raw = await self._backend.call(
            {
                "op": "open",
                "env_args": dict(episode.env_args),
                "frame_size": self._frame_size,
                "max_steps": max_steps,
                "autonomous_hz": LIBERO_CONTROL_HZ if clock_mode == ClockMode.WALLCLOCK else 0.0,
                "continuous_session": self._continuous_session,
            }
        )
        self._instruction = str(raw["instruction"])
        return self._to_packet(raw)

    async def submit_action(
        self,
        action: dict[str, dict[str, float]],
        *,
        action_id: str | None = None,
        preempt: bool = True,
    ) -> ActionStatus:
        if self._episode is None:
            raise EnvSessionError("submit_action called before start_stream/open")
        self._action_counter += 1
        aid = action_id or f"act-{self._action_counter}"
        reply = await self._backend.call(
            {"op": "set_action", "action": action, "action_id": aid}
        )
        return ActionStatus(
            action_id=aid,
            status="preempted" if (preempt and reply.get("preempted")) else "started",
            t_sim=reply.get("sim_steps", reply.get("total_steps", 0)) / LIBERO_CONTROL_HZ,
        )

    async def preempt_action(self) -> ActionStatus:
        reply = await self._backend.call({"op": "preempt"})
        return ActionStatus(
            action_id=str(reply.get("action_id") or ""),
            status="preempted" if reply.get("preempted") else "completed",
            t_sim=reply.get("sim_steps", reply.get("total_steps", 0)) / LIBERO_CONTROL_HZ,
        )

    async def tick_frame(self) -> VideoFramePacket:
        if self._episode is None:
            raise EnvSessionError("tick_frame called before start_stream/open")
        raw = await self._backend.call(
            {
                "op": "tick",
                "n_steps": self._chunk_steps,
                "advance_when_idle": self._clock_mode != ClockMode.PAUSED,
            }
        )
        return self._to_packet(raw)

    async def inject_event(self, event: EnvEvent) -> None:
        if event.kind == "instruction_update" and "instruction" in event.payload:
            self._instruction = str(event.payload["instruction"])
        elif event.kind in ("pause", "stop"):
            await self.preempt_action()

    async def open(self, episode: EpisodeSpec, *, clock_mode: ClockMode = ClockMode.PAUSED) -> Observation:
        pkt = await self.start_stream(episode, stream_hz=5.0, clock_mode=clock_mode)
        return self._packet_to_obs(pkt)

    async def step(self, action: dict[str, dict[str, float]]) -> Observation:
        await self.submit_action(action, preempt=True)
        total_exec = 0
        total_reward = 0.0
        pkt: VideoFramePacket | None = None
        while True:
            pkt = await self.tick_frame()
            total_exec += pkt.executed_steps_delta
            total_reward += pkt.reward
            if pkt.done or pkt.action_phase in ("reached", "stopped", "preempted", "done"):
                break
        assert pkt is not None
        return Observation(
            t_sim=pkt.t_sim,
            t_wall=pkt.t_wall,
            state=pkt.state,
            frames=None if pkt.done else pkt.frames,
            instruction=pkt.instruction,
            done=pkt.done,
            executed_steps=total_exec,
            actions=[],
            rewards=[total_reward],
            outcome=pkt.action_phase,
            env_end_reason=pkt.env_end_reason,
        )

    async def cancel(self) -> ActionStatus | None:
        return await self.preempt_action()

    async def close(self) -> None:
        if self._episode is not None:
            self._episode = None
            try:
                await self._backend.call({"op": "close"})
            except Exception:
                pass
        if self._owns_backend and not self._keep_process_alive:
            await self._backend.close()

    async def shutdown(self) -> None:
        await self.close()
        if self._owns_backend:
            await self._backend.close()

    def _to_packet(self, raw: dict[str, Any]) -> VideoFramePacket:
        self._seq += 1
        images = raw.get("images") or []
        frames = [
            CameraFrame(
                name=cam,
                image=img,
                width=getattr(img, "size", (self._frame_size, self._frame_size))[0],
                height=getattr(img, "size", (self._frame_size, self._frame_size))[1],
            )
            for cam, img in zip(LIBERO_CAMERAS, images)
        ]
        total_steps = int(raw.get("total_steps", 0))
        sim_steps = int(raw.get("sim_steps", total_steps))
        return VideoFramePacket(
            seq=self._seq,
            t_sim=sim_steps / LIBERO_CONTROL_HZ,
            t_wall=time.monotonic() - self._wall_open,
            frames=frames,
            state=raw.get("state"),
            instruction=self._instruction or str(raw.get("instruction", "")),
            action_id=raw.get("action_id"),
            action_phase=str(raw.get("action_phase", "idle")),
            done=bool(raw.get("done", False)),
            reward=float(raw.get("reward", 0.0)),
            executed_steps_delta=int(raw.get("executed_delta", 0)),
            total_steps=total_steps,
            env_end_reason=raw.get("env_end_reason"),
            extra={
                "sim_steps": sim_steps,
                "goal_reached": bool(raw.get("goal_reached", False)),
            },
        )

    @staticmethod
    def _packet_to_obs(pkt: VideoFramePacket) -> Observation:
        return Observation(
            t_sim=pkt.t_sim,
            t_wall=pkt.t_wall,
            state=pkt.state,
            frames=None if pkt.done else pkt.frames,
            instruction=pkt.instruction,
            done=pkt.done,
            executed_steps=pkt.executed_steps_delta,
            rewards=[pkt.reward] if pkt.reward else [],
            outcome=pkt.action_phase,
            env_end_reason=pkt.env_end_reason,
        )
