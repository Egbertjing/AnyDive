from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Protocol

from benchmarks.core.env import BenchmarkEnv, EnvSessionError
from benchmarks.core.schema import (
    CameraFrame,
    ClockMode,
    EnvEvent,
    EnvSpec,
    EpisodeSpec,
    Observation,
)
from benchmarks.envs.sim_bridge import (
    LocalSubprocessBackend,
    RayPoolBackend,
    SimRuntimePaths,
    build_libero_subprocess_env,
)

LIBERO_ACTION_SCHEMA: dict[str, tuple[str, ...]] = {
    "arm": ("x", "y", "z", "roll", "pitch", "yaw"),
    "gripper": ("width",),
}
LIBERO_CAMERAS: tuple[str, ...] = ("agentview", "wrist")
LIBERO_CONTROL_HZ = 20.0
LIBERO_MAX_STEPS_BY_SUITE: dict[str, int] = {
    "libero_spatial": 220,
    "libero_object": 280,
    "libero_goal": 300,
    "libero_10": 520,
}
LIBERO_HOLD_NATIVE_ACTION: list[float] = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]

LIBERO_ENVIRONMENT_PROMPT = """\
- agentview: a fixed camera; the robot's base is at the top of its image, +x points toward the bottom of the image and +y toward its left.
- wrist: a camera on the gripper; with the gripper pointing straight down at yaw 0, +x points toward the top of its image and +y toward its right.
- the episode ends by itself as soon as the task is done: while observations keep coming, the task is not done yet."""

LIBERO_SPEC = EnvSpec(
    name="libero",
    version="rua-v1",
    domain="rua",
    env_class="benchmarks.sim.libero.sim_env.LiberoSimEnv",
    cameras=LIBERO_CAMERAS,
    action_schema=LIBERO_ACTION_SCHEMA,
    environment_prompt=LIBERO_ENVIRONMENT_PROMPT,
    control_hz=LIBERO_CONTROL_HZ,
    stateful=False,
    supported_clocks=(ClockMode.PAUSED, ClockMode.VIRTUAL),
    image_size=(512, 512),
    data_source_key="suite",
)

LIBERO_CONFIGS_DIR = Path(__file__).with_name("configs")


class LiberoRolloutBackend(Protocol):
    async def rollout(
        self,
        env_args: dict[str, Any],
        history: list[list[float]],
        action: dict[str, dict[str, float]] | None,
    ) -> dict[str, Any]: ...

    async def close(self) -> None: ...


class _LocalLiberoBackend:
    def __init__(
        self,
        *,
        paths: SimRuntimePaths,
        log_dir: str | Path | None = None,
        start_timeout_s: float = 600.0,
        rollout_timeout_s: float = 180.0,
    ) -> None:
        self._proc = LocalSubprocessBackend(
            env_class_path=LIBERO_SPEC.env_class,
            python_executable=paths.libero_python,
            env_vars=build_libero_subprocess_env(paths),
            cwd=paths.repo_root,
            log_dir=log_dir,
            start_timeout_s=start_timeout_s,
            call_timeout_s=rollout_timeout_s,
        )

    async def rollout(
        self,
        env_args: dict[str, Any],
        history: list[list[float]],
        action: dict[str, dict[str, float]] | None,
    ) -> dict[str, Any]:
        return await self._proc.call(
            {"env_args": env_args, "history": history, "action": action}
        )

    async def close(self) -> None:
        await self._proc.close()


class _RayLiberoBackend:
    def __init__(self, *, paths: SimRuntimePaths, ray_address: str | None = None) -> None:
        self._ray = RayPoolBackend(
            env_class_path=LIBERO_SPEC.env_class,
            stateful=False,
            repo_root=paths.repo_root,
            ray_address=ray_address,
        )

    async def rollout(
        self,
        env_args: dict[str, Any],
        history: list[list[float]],
        action: dict[str, dict[str, float]] | None,
    ) -> dict[str, Any]:
        client = self._ray._ensure_client()
        return await client._rollout(env_args, history, action)

    async def close(self) -> None:
        return None


class LiberoBenchmarkEnv(BenchmarkEnv):
    def __init__(
        self,
        *,
        backend: str | LiberoRolloutBackend = "local",
        work_dir: str | Path | None = None,
        ray_address: str | None = None,
        log_dir: str | Path | None = None,
        keep_process_alive: bool = True,
        virtual_max_steps_scale: float = 1.0,
    ) -> None:
        self._paths = SimRuntimePaths.resolve(work_dir)
        self._keep_process_alive = keep_process_alive
        self._virtual_max_steps_scale = virtual_max_steps_scale

        if isinstance(backend, str):
            if backend == "local":
                self._backend: LiberoRolloutBackend = _LocalLiberoBackend(
                    paths=self._paths, log_dir=log_dir
                )
            elif backend == "ray":
                self._backend = _RayLiberoBackend(paths=self._paths, ray_address=ray_address)
            else:
                raise ValueError(f"Unknown LIBERO backend {backend!r}; expected 'local' or 'ray'")
            self._owns_backend = True
        else:
            self._backend = backend
            self._owns_backend = False

        self._episode: EpisodeSpec | None = None
        self._clock_mode = ClockMode.PAUSED
        self._history: list[list[float]] = []
        self._t_sim = 0.0
        self._instruction = ""
        self._last_state: dict[str, dict[str, float]] | None = None
        self._max_steps = 300
        self._wall_open = 0.0

    @property
    def spec(self) -> EnvSpec:
        return LIBERO_SPEC

    @property
    def history(self) -> list[list[float]]:
        return list(self._history)

    async def open(
        self,
        episode: EpisodeSpec,
        *,
        clock_mode: ClockMode = ClockMode.PAUSED,
    ) -> Observation:
        if clock_mode not in self.spec.supported_clocks:
            raise ValueError(f"LIBERO does not support clock_mode={clock_mode.value!r}")

        suite = str(episode.env_args["suite"])
        if suite not in LIBERO_MAX_STEPS_BY_SUITE:
            raise ValueError(
                f"Unknown LIBERO suite {suite!r}; expected one of {sorted(LIBERO_MAX_STEPS_BY_SUITE)}"
            )

        self._episode = episode
        self._clock_mode = clock_mode
        self._history = []
        self._t_sim = 0.0
        self._wall_open = time.monotonic()
        self._max_steps = LIBERO_MAX_STEPS_BY_SUITE[suite]

        raw = await self._backend.rollout(dict(episode.env_args), [], None)
        self._instruction = str(raw["instruction"])
        self._last_state = raw.get("state")
        return self._to_observation(raw)

    async def step(self, action: dict[str, dict[str, float]]) -> Observation:
        if self._episode is None:
            raise EnvSessionError("LiberoBenchmarkEnv.step() called before open()")

        raw = await self._backend.rollout(dict(self._episode.env_args), list(self._history), action)
        native_actions = [list(a) for a in raw.get("actions", [])]
        self._history.extend(native_actions)
        self._t_sim = len(self._history) / LIBERO_CONTROL_HZ
        self._last_state = raw.get("state")
        return self._to_observation(raw)

    async def advance_clock(self, delta_s: float) -> Observation | None:
        if self._episode is None or self._clock_mode != ClockMode.VIRTUAL or delta_s <= 0.0:
            return None

        n_hold = int(round(delta_s * LIBERO_CONTROL_HZ))
        if n_hold <= 0:
            return None

        remaining = max(0, self._max_steps - len(self._history))
        actual_hold = min(n_hold, remaining)
        hold_actions = [list(LIBERO_HOLD_NATIVE_ACTION) for _ in range(actual_hold)]
        self._history.extend(hold_actions)
        self._t_sim = len(self._history) / LIBERO_CONTROL_HZ

        budget_exhausted = len(self._history) >= self._max_steps
        return Observation(
            t_sim=self._t_sim,
            t_wall=time.monotonic() - self._wall_open,
            state=self._last_state,
            frames=None,
            instruction=self._instruction,
            done=budget_exhausted,
            executed_steps=actual_hold,
            actions=hold_actions,
            rewards=[0.0] * actual_hold,
            outcome="budget" if budget_exhausted else "clock_hold",
            env_end_reason="time_limit" if budget_exhausted else None,
        )

    async def inject_event(self, event: EnvEvent) -> None:
        if event.kind == "instruction_update" and "instruction" in event.payload:
            self._instruction = str(event.payload["instruction"])

    async def close(self) -> None:
        self._episode = None
        self._history = []
        if self._owns_backend and not self._keep_process_alive:
            await self._backend.close()

    async def shutdown(self) -> None:
        self._episode = None
        self._history = []
        if self._owns_backend:
            await self._backend.close()

    def _to_observation(self, raw: dict[str, Any]) -> Observation:
        images = raw.get("images")
        frames: list[CameraFrame] | None = None
        if images is not None:
            frames = []
            for cam_name, img in zip(LIBERO_CAMERAS, images):
                size = getattr(img, "size", None)
                frames.append(
                    CameraFrame(
                        name=cam_name,
                        image=img,
                        width=size[0] if size else 512,
                        height=size[1] if size else 512,
                    )
                )
        done = bool(raw.get("done", False))
        rewards = [float(r) for r in raw.get("rewards", [])]
        outcome = raw.get("outcome")
        env_end_reason = None
        if done:
            if sum(rewards) > 0.0:
                env_end_reason = "success"
            elif outcome == "budget":
                env_end_reason = "step_limit"
            else:
                env_end_reason = outcome or "done"

        return Observation(
            t_sim=self._t_sim,
            t_wall=time.monotonic() - self._wall_open,
            state=raw.get("state"),
            frames=frames,
            instruction=self._instruction or str(raw.get("instruction", "")),
            done=done,
            executed_steps=int(raw.get("executed", len(raw.get("actions", [])))),
            actions=[list(a) for a in raw.get("actions", [])],
            rewards=rewards,
            outcome=outcome,
            env_end_reason=env_end_reason,
        )
