from __future__ import annotations

import asyncio
import os
import pickle
import time
import urllib.request
from pathlib import Path
from typing import Any, Protocol

from benchmarks.core.env import BenchmarkEnv, EnvSessionError, EpisodeLostError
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
)

ROBODOJO_ACTION_SCHEMA: dict[str, tuple[str, ...]] = {
    "left_arm": ("x", "y", "z", "roll", "pitch", "yaw"),
    "right_arm": ("x", "y", "z", "roll", "pitch", "yaw"),
    "left_gripper": ("width",),
    "right_gripper": ("width",),
}
ROBODOJO_CAMERAS: tuple[str, ...] = ("head", "left_wrist", "right_wrist")
ROBODOJO_CONTROL_HZ = 25.0
ROBODOJO_ZERO_ACTION: dict[str, dict[str, float]] = {
    part: {qty: 0.0 for qty in quantities}
    for part, quantities in ROBODOJO_ACTION_SCHEMA.items()
}

ROBODOJO_ENVIRONMENT_PROMPT = """\
Robot and frame:
- left_arm and right_arm share one frame. The origin is midway between the two arms' bases, at the height they are mounted at; +x points forward, +y to the robot's left, +z up.
- left_arm works on the +y side, right_arm on the -y side.

Gripper orientation:
- Both grippers start pointing forward (roll -1.57, pitch 0, yaw 1.57).
- To grasp from above, first turn the gripper to point down: from the start, a roll change of +1.57 points it straight down.
- Pointing down, yaw turns the gripper about the vertical: at yaw 1.57 its fingers sit on its left and right and pinch along y; at yaw 0 they sit in front and behind and pinch along x.

Cameras:
- head: fixed above the robot, looking forward and down. Up in the image is +x (farther from the robot), left is +y.
- left_wrist, right_wrist: one on each gripper, looking along its fingers, which show at the left and right edges of the image. With the gripper pointing straight down at yaw 1.57, up in the image is +x and left is +y.

Ending:
- The episode ends by itself as soon as the task is done: while observations keep coming, the task is not done yet.
- Unless the task is to end up holding something, it is done only once both arms are back near the values they started with.

Answer format:
- Every action lists all four parts with every quantity; write 0 for whatever should not change. For example, this action only lowers the right gripper by 5 and closes it:
```json
{"left_arm": {"x": 0, "y": 0, "z": 0, "roll": 0, "pitch": 0, "yaw": 0}, "right_arm": {"x": 0, "y": 0, "z": -5, "roll": 0, "pitch": 0, "yaw": 0}, "left_gripper": {"width": 0}, "right_gripper": {"width": -1}}
```"""

ROBODOJO_SPEC = EnvSpec(
    name="robodojo",
    version="rua-v1",
    domain="rua",
    env_class="benchmarks.sim.robodojo.sim_env.RoboDojoSimEnv",
    cameras=ROBODOJO_CAMERAS,
    action_schema=ROBODOJO_ACTION_SCHEMA,
    environment_prompt=ROBODOJO_ENVIRONMENT_PROMPT,
    control_hz=ROBODOJO_CONTROL_HZ,
    stateful=True,
    supported_clocks=(ClockMode.PAUSED, ClockMode.VIRTUAL, ClockMode.WALLCLOCK),
    image_size=(640, 480),
    data_source_key="task_name",
)

ROBODOJO_CONFIGS_DIR = Path(__file__).with_name("configs")


class RoboDojoStatefulBackend(Protocol):
    async def open(self, uid: str, env_args: dict[str, Any]) -> dict[str, Any]: ...

    async def step(self, uid: str, action: dict[str, dict[str, float]]) -> dict[str, Any]: ...

    async def close_episode(self, uid: str) -> None: ...


class _HttpRoboDojoBackend:
    def __init__(self, *, bridge_url: str) -> None:
        self._base_url = bridge_url.rstrip("/")
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _post_sync(self, path: str, payload: bytes, timeout_s: float) -> dict[str, Any]:
        req = urllib.request.Request(
            f"{self._base_url}{path}",
            data=payload,
            method="POST",
            headers={"Content-Type": "application/octet-stream"},
        )
        try:
            with self._opener.open(req, timeout=timeout_s) as resp:
                raw = resp.read()
        except Exception as exc:
            raise EpisodeLostError(f"RoboDojo HTTP bridge ({self._base_url}{path}) failed: {exc}") from exc
        reply = pickle.loads(raw)
        if isinstance(reply, dict) and "error" in reply:
            err = str(reply["error"])
            if "EpisodeLost" in err or "PhysX" in err or "UnStable" in err:
                raise EpisodeLostError(err)
            raise EnvSessionError(f"RoboDojo bridge error: {err}")
        return reply

    async def open(self, uid: str, env_args: dict[str, Any]) -> dict[str, Any]:
        payload = pickle.dumps({"op": "open", "env_args": env_args})
        return await asyncio.to_thread(self._post_sync, "/call", payload, 680.0)

    async def step(self, uid: str, action: dict[str, dict[str, float]]) -> dict[str, Any]:
        payload = pickle.dumps({"op": "step", "action": action})
        return await asyncio.to_thread(self._post_sync, "/call", payload, 280.0)

    async def close_episode(self, uid: str) -> None:
        return None


class _LocalIsaacRoboDojoBackend:
    def __init__(
        self,
        *,
        paths: SimRuntimePaths,
        log_dir: str | Path | None = None,
        isaac_python: str | Path | None = None,
        gpu_id: int = 0,
    ) -> None:
        exec_script = paths.repo_root / "benchmarks" / "sim" / "robodojo" / "exec_isaac_python.sh"
        python_bin = Path(isaac_python or os.environ.get("ISAAC_PYTHON") or "/isaac-sim/kit/python/bin/python3")
        env_vars = {
            **os.environ,
            "USER": os.environ.get("USER") or "root",
            "PYTHONPATH": str(paths.repo_root),
            "ROBODOJO_ROOT": str(paths.robodojo_root),
            "OMNI_CONFIG_PATH": str(paths.robodojo_omni_config),
            "CUDA_VISIBLE_DEVICES": str(gpu_id),
            "VK_ICD_FILENAMES": os.environ.get("VK_ICD_FILENAMES", "/etc/vulkan/icd.d/nvidia_icd.json"),
            "VK_DRIVER_FILES": os.environ.get("VK_DRIVER_FILES", "/etc/vulkan/icd.d/nvidia_icd.json"),
        }
        self._proc = LocalSubprocessBackend(
            env_class_path=ROBODOJO_SPEC.env_class,
            python_executable=exec_script if exec_script.exists() else python_bin,
            env_vars=env_vars,
            cwd=paths.repo_root,
            log_dir=log_dir,
            start_timeout_s=1800.0,
            call_timeout_s=660.0,
        )

    async def open(self, uid: str, env_args: dict[str, Any]) -> dict[str, Any]:
        return await self._proc.call({"op": "open", "env_args": env_args}, timeout_s=660.0)

    async def step(self, uid: str, action: dict[str, dict[str, float]]) -> dict[str, Any]:
        return await self._proc.call({"op": "step", "action": action}, timeout_s=260.0)

    async def close_episode(self, uid: str) -> None:
        await self._proc.restart()


class RoboDojoBenchmarkEnv(BenchmarkEnv):
    def __init__(
        self,
        *,
        backend: str | RoboDojoStatefulBackend = "ray",
        work_dir: str | Path | None = None,
        ray_address: str | None = None,
        bridge_url: str | None = None,
        log_dir: str | Path | None = None,
        step_physx_on_virtual_clock: bool = False,
    ) -> None:
        self._paths = SimRuntimePaths.resolve(work_dir)
        self._step_physx_on_virtual_clock = step_physx_on_virtual_clock
        resolved_bridge_url = bridge_url or os.environ.get("ROBODOJO_BRIDGE_URL")

        if isinstance(backend, str):
            effective_backend = "http" if (backend == "ray" and resolved_bridge_url and not ray_address) else backend
            if effective_backend == "http":
                if not resolved_bridge_url:
                    raise ValueError(
                        "RoboDojo --backend http requires --robodojo-bridge-url or ROBODOJO_BRIDGE_URL "
                        "(see benchmarks/deploy/robodojo/robodojo_http_bridge.py)."
                    )
                self._backend: RoboDojoStatefulBackend = _HttpRoboDojoBackend(bridge_url=resolved_bridge_url)
            elif effective_backend == "ray":
                self._backend = RayPoolBackend(
                    env_class_path=ROBODOJO_SPEC.env_class,
                    stateful=True,
                    repo_root=self._paths.repo_root,
                    ray_address=ray_address,
                )
            elif effective_backend == "local":
                self._backend = _LocalIsaacRoboDojoBackend(paths=self._paths, log_dir=log_dir)
            else:
                raise ValueError(
                    f"Unknown RoboDojo backend {backend!r}; expected 'ray', 'http', or 'local'"
                )
        else:
            self._backend = backend

        self._episode: EpisodeSpec | None = None
        self._clock_mode = ClockMode.PAUSED
        self._t_sim = 0.0
        self._instruction = ""
        self._last_state: dict[str, dict[str, float]] | None = None
        self._wall_open = 0.0

    @property
    def spec(self) -> EnvSpec:
        return ROBODOJO_SPEC

    async def open(
        self,
        episode: EpisodeSpec,
        *,
        clock_mode: ClockMode = ClockMode.PAUSED,
    ) -> Observation:
        if clock_mode not in self.spec.supported_clocks:
            raise ValueError(f"RoboDojo does not support clock_mode={clock_mode.value!r}")

        self._episode = episode
        self._clock_mode = clock_mode
        self._t_sim = 0.0
        self._wall_open = time.monotonic()

        raw = await self._backend.open(episode.uid, dict(episode.env_args))
        self._instruction = str(raw["instruction"])
        self._last_state = raw.get("state")
        return self._to_observation(raw)

    async def step(self, action: dict[str, dict[str, float]]) -> Observation:
        if self._episode is None:
            raise EnvSessionError("RoboDojoBenchmarkEnv.step() called before open()")

        raw = await self._backend.step(self._episode.uid, action)
        executed = int(raw.get("executed", len(raw.get("actions", []))))
        self._t_sim += max(1, executed) / ROBODOJO_CONTROL_HZ
        self._last_state = raw.get("state")
        return self._to_observation(raw)

    async def advance_clock(self, delta_s: float) -> Observation | None:
        if self._episode is None or self._clock_mode != ClockMode.VIRTUAL or delta_s <= 0.0:
            return None

        self._t_sim += delta_s
        if self._step_physx_on_virtual_clock:
            raw = await self._backend.step(self._episode.uid, ROBODOJO_ZERO_ACTION)
            self._last_state = raw.get("state")
            return self._to_observation(raw)

        return Observation(
            t_sim=self._t_sim,
            t_wall=time.monotonic() - self._wall_open,
            state=self._last_state,
            frames=None,
            instruction=self._instruction,
            done=False,
            executed_steps=0,
            actions=[],
            rewards=[],
            outcome="clock_hold",
        )

    async def inject_event(self, event: EnvEvent) -> None:
        if event.kind == "instruction_update" and "instruction" in event.payload:
            self._instruction = str(event.payload["instruction"])

    async def close(self) -> None:
        if self._episode is not None:
            uid = self._episode.uid
            self._episode = None
            await self._backend.close_episode(uid)

    def _to_observation(self, raw: dict[str, Any]) -> Observation:
        images = raw.get("images")
        frames: list[CameraFrame] | None = None
        if images is not None:
            frames = []
            for cam_name, img in zip(ROBODOJO_CAMERAS, images):
                size = getattr(img, "size", None)
                frames.append(
                    CameraFrame(
                        name=cam_name,
                        image=img,
                        width=size[0] if size else 640,
                        height=size[1] if size else 480,
                    )
                )
        return Observation(
            t_sim=self._t_sim,
            t_wall=time.monotonic() - self._wall_open,
            state=raw.get("state"),
            frames=frames,
            instruction=self._instruction or str(raw.get("instruction", "")),
            done=bool(raw.get("done", False)),
            executed_steps=int(raw.get("executed", len(raw.get("actions", [])))),
            actions=list(raw.get("actions", [])),
            rewards=[float(r) for r in raw.get("rewards", [])],
            outcome=raw.get("outcome"),
            env_end_reason=raw.get("env_end_reason"),
        )
