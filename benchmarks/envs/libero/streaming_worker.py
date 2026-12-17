from __future__ import annotations

import os

os.environ.setdefault("__GL_SHADER_DISK_CACHE_PATH", f"/tmp/nvidia-glcache-{os.getuid()}")

import argparse
import functools
import re
import sys
import time
import traceback
from contextlib import contextmanager
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any

import numpy as np
import torch
from PIL import Image

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from benchmarks.sim.libero.controller import MotionController

CAMERAS = ("agentview", "wrist")
OBS_KEY_BY_CAMERA = {"agentview": "agentview_image", "wrist": "robot0_eye_in_hand_image"}
SIM_CAMERA_BY_NAME = {"agentview": "agentview", "wrist": "robot0_eye_in_hand"}
MIRRORED_SIDE = {"left": "right", "right": "left"}
MAX_STEP_BY_SUITE = {"libero_spatial": 220, "libero_object": 280, "libero_goal": 300, "libero_10": 520}
SEED = 7
STABILIZATION_STEP_N = 10
STABILIZATION_ACTION = np.array([0.0, 0.0, 0.0, 0.0, 0.0, 0.0, -1.0], dtype=np.float64)
HOLD_ACTION = np.array([0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float64)


class _StreamingLiberoSession:
    def __init__(self) -> None:
        self._scene_cls = self._bind_rendering()
        self._benchmarks: dict[str, Any] = {}
        self.scene: Any = None
        self.observation: dict[str, np.ndarray] | None = None
        self.controller: MotionController | None = None
        self.action_id: str | None = None
        self.action_steps: int = 0
        self.total_steps: int = 0
        self.sim_steps: int = 0
        self.max_steps: int = 300
        self.frame_size: int = 512
        self.autonomous_hz: float = 0.0
        self.next_step_deadline: float | None = None
        self.instruction: str = ""
        self.done: bool = False
        self._pending_executed: int = 0
        self._pending_reward: float = 0.0
        self._latched_phase: str | None = None
        self._end_reason: str | None = None
        self._last_frame_sim_steps: int = 0
        self._render_cache: dict[tuple, Any] = {}

    @staticmethod
    def _bind_rendering():
        os.environ["MUJOCO_GL"] = "egl"
        os.environ["EGL_PLATFORM"] = "device"
        os.environ["PYOPENGL_PLATFORM"] = "egl"
        os.environ["CUDA_VISIBLE_DEVICES"] = ""
        os.makedirs(os.environ["XDG_RUNTIME_DIR"], exist_ok=True)
        os.environ["MUJOCO_EGL_DEVICE_ID"] = "0"

        import mujoco
        import robosuite.utils.binding_utils
        from libero.libero.envs import OffScreenRenderEnv

        return OffScreenRenderEnv

    @staticmethod
    @contextmanager
    def _permissive_torch_load():
        orig = torch.load

        @functools.wraps(orig)
        def _load(*args, **kwargs):
            kwargs.setdefault("weights_only", False)
            return orig(*args, **kwargs)

        torch.load = _load
        try:
            yield
        finally:
            torch.load = orig

    def _noop_render(
        self,
        width=None,
        height=None,
        *,
        camera_name=None,
        depth=False,
        mode="offscreen",
        device_id=-1,
        segmentation=False,
    ):
        h, w = height or 1, width or 1
        key = (h, w, depth)
        res = self._render_cache.get(key)
        if res is None:
            frame = np.zeros((h, w, 3), dtype=np.uint8)
            res = (frame, np.zeros((h, w), dtype=np.float32)) if depth else frame
            self._render_cache[key] = res
        return res

    @contextmanager
    def _no_render(self):
        sim = self.scene.sim
        orig = sim.render
        sim.render = self._noop_render
        try:
            yield
        finally:
            sim.render = orig

    def _get_benchmark(self, suite: str):
        bench = self._benchmarks.get(suite)
        if bench is None:
            from libero.libero.benchmark import get_benchmark_dict

            bench = self._benchmarks[suite] = get_benchmark_dict()[suite]()
        return bench

    def _render_frames(self) -> list[Image.Image]:
        assert self.scene is not None
        sim = self.scene.sim
        size = self.frame_size
        frames: list[Image.Image] = []
        for cam in CAMERAS:
            raw = sim.render(
                camera_name=SIM_CAMERA_BY_NAME[cam],
                width=size,
                height=size,
                depth=False,
            )
            frames.append(Image.fromarray(np.ascontiguousarray(raw[::-1, ::-1], dtype=np.uint8)))
        return frames

    def is_autonomous_active(self) -> bool:
        return (
            self.scene is not None
            and not self.done
            and self.autonomous_hz > 0.0
            and self.next_step_deadline is not None
        )

    def open(
        self,
        env_args: dict[str, Any],
        *,
        frame_size: int = 512,
        max_steps: int | None = None,
        autonomous_hz: float = 0.0,
        continuous_session: bool = False,
    ) -> dict[str, Any]:
        self.close_scene()
        suite = str(env_args["suite"])
        task_id = int(env_args["task_id"])
        trial_id = int(env_args["trial_id"])
        self.frame_size = int(frame_size)
        self.continuous_session = bool(continuous_session)
        default_steps = 100_000 if self.continuous_session else MAX_STEP_BY_SUITE[suite]
        self.max_steps = int(max_steps) if max_steps is not None else default_steps
        self.autonomous_hz = max(0.0, float(autonomous_hz))

        bench = self._get_benchmark(suite)
        bddl_file = bench.get_task_bddl_file_path(task_id)
        with self._permissive_torch_load():
            init_state = bench.get_task_init_states(task_id)[trial_id]

        self.scene = self._scene_cls(
            bddl_file_name=bddl_file,
            camera_heights=self.frame_size,
            camera_widths=self.frame_size,
            horizon=100_000,
            hard_reset=False,
        )
        self.scene.seed(SEED)
        self.scene.reset()
        self.scene.set_init_state(init_state)

        with self._no_render():
            for _ in range(STABILIZATION_STEP_N - 1):
                self.observation, _, _, _ = self.scene.step(STABILIZATION_ACTION)
        self.observation, _, _, _ = self.scene.step(STABILIZATION_ACTION)

        self.controller = None
        self.action_id = None
        self.action_steps = 0
        self.total_steps = 0
        self.sim_steps = 0
        self.done = False
        self._goal_reached = False
        self._pending_executed = 0
        self._pending_reward = 0.0
        self._latched_phase = None
        self._end_reason = None
        self._last_frame_sim_steps = 0
        self.next_step_deadline = (
            time.monotonic() + (1.0 / self.autonomous_hz) if self.autonomous_hz > 0.0 else None
        )
        self.instruction = re.sub(
            r"\b(left|right)\b",
            lambda m: MIRRORED_SIDE[m.group(1)],
            str(bench.get_task(task_id).language),
        )

        frames = [
            Image.fromarray(
                np.ascontiguousarray(self.observation[OBS_KEY_BY_CAMERA[cam]][::-1, ::-1], dtype=np.uint8)
            )
            for cam in CAMERAS
        ]
        return {
            "images": frames,
            "state": MotionController.state(self.scene, self.observation),
            "instruction": self.instruction,
            "action_id": None,
            "action_phase": "idle",
            "done": False,
            "reward": 0.0,
            "executed_delta": 0,
            "total_steps": 0,
            "sim_steps": 0,
            "env_end_reason": None,
        }

    def set_action(self, action: dict[str, dict[str, float]], action_id: str | None) -> dict[str, Any]:
        if self.scene is None or self.observation is None:
            raise RuntimeError("set_action called before open")
        preempted = self.controller is not None
        self.controller = MotionController(self.scene, self.observation, action)
        self.action_id = action_id
        self.action_steps = 0
        self._latched_phase = None
        if self.autonomous_hz > 0.0 and not self.done:
            now = time.monotonic()
            dt = 1.0 / self.autonomous_hz
            if self.next_step_deadline is None or self.next_step_deadline > now + dt:
                self.next_step_deadline = now + dt
        return {
            "preempted": preempted,
            "action_id": action_id,
            "total_steps": self.total_steps,
            "sim_steps": self.sim_steps,
        }

    def preempt(self) -> dict[str, Any]:
        had = self.controller is not None
        prev_id = self.action_id
        self.controller = None
        self.action_id = None
        self.action_steps = 0
        self._latched_phase = None
        return {
            "preempted": had,
            "action_id": prev_id,
            "total_steps": self.total_steps,
            "sim_steps": self.sim_steps,
        }

    def step_one_tick(self, *, advance_when_idle: bool = True) -> str | None:
        if self.scene is None or self.observation is None or self.done:
            return "done" if self.done else None

        if self.total_steps >= self.max_steps:
            self.done = True
            self._end_reason = "step_limit"
            self._latched_phase = "done"
            self.controller = None
            return "done"

        with self._no_render():
            if self.controller is not None:
                native_action = np.concatenate(
                    [self.controller._arm_offsets(), [self.controller._grip_direction()]]
                )
                obs, reward, done, _ = self.scene.step(native_action)
                self.observation = obs
                self.controller.observation = obs
                self.total_steps += 1
                self.sim_steps += 1
                self.action_steps += 1
                self._pending_executed += 1
                self._pending_reward += float(reward)

                if done:
                    if reward > 0.0 or self._pending_reward > 0.0:
                        self._goal_reached = True
                    if not getattr(self, "continuous_session", False):
                        self.done = True
                        self._end_reason = "success" if (reward > 0.0 or self._pending_reward > 0.0) else "done"
                        self._latched_phase = "done"
                        self.controller = None
                        return "done"

                outcome = self.controller._step_outcome()
                if outcome is not None:
                    self._latched_phase = outcome
                    self.controller = None
                    if self.total_steps >= self.max_steps:
                        self.done = True
                        self._end_reason = "step_limit"
                        self._latched_phase = "done"
                        return "done"
                    return outcome

                if self.action_steps >= MotionController.MAX_ACTION_STEP_N:
                    self._latched_phase = "stopped"
                    self.controller = None
                    if self.total_steps >= self.max_steps:
                        self.done = True
                        self._end_reason = "step_limit"
                        self._latched_phase = "done"
                        return "done"
                    return "stopped"

                if self.total_steps >= self.max_steps:
                    self.done = True
                    self._end_reason = "step_limit"
                    self._latched_phase = "done"
                    self.controller = None
                    return "done"
                return None

            if not advance_when_idle:
                return None

            obs, reward, done, _ = self.scene.step(HOLD_ACTION)
            self.observation = obs
            self.sim_steps += 1
            self._pending_reward += float(reward)
            if done:
                if reward > 0.0 or self._pending_reward > 0.0:
                    self._goal_reached = True
                if not getattr(self, "continuous_session", False):
                    self.done = True
                    self._end_reason = "success" if (reward > 0.0 or self._pending_reward > 0.0) else "done"
                    self._latched_phase = "done"
                    return "done"
            return None

    def advance_autonomous_until(self, now: float, *, max_catchup_steps: int = 12) -> int:
        if not self.is_autonomous_active():
            return 0
        assert self.next_step_deadline is not None
        dt = 1.0 / self.autonomous_hz
        stepped = 0
        while not self.done and now >= self.next_step_deadline and stepped < max_catchup_steps:
            self.step_one_tick(advance_when_idle=True)
            self.next_step_deadline += dt
            stepped += 1
        if self.next_step_deadline is not None and (now - self.next_step_deadline) > dt * 2.0:
            self.next_step_deadline = now + dt
        return stepped

    def tick(self, n_steps: int, *, advance_when_idle: bool = True) -> dict[str, Any]:
        if self.scene is None or self.observation is None:
            raise RuntimeError("tick called before open")

        if not self.done:
            if self.autonomous_hz > 0.0:
                self.advance_autonomous_until(time.monotonic())
                if not self.done and self.sim_steps == self._last_frame_sim_steps:
                    for _ in range(max(1, int(n_steps))):
                        if not advance_when_idle and self.controller is None:
                            break
                        ev = self.step_one_tick(advance_when_idle=advance_when_idle)
                        if ev is not None or self.done:
                            break
                    self.next_step_deadline = time.monotonic() + (1.0 / self.autonomous_hz)
            else:
                for _ in range(max(1, int(n_steps))):
                    if not advance_when_idle and self.controller is None:
                        break
                    ev = self.step_one_tick(advance_when_idle=advance_when_idle)
                    if ev is not None or self.done:
                        break

        if self.done:
            phase = "done"
            self._latched_phase = None
        elif self._latched_phase is not None:
            phase = self._latched_phase
            self._latched_phase = None
        elif self.controller is not None:
            phase = "executing"
        else:
            phase = "idle"

        executed = self._pending_executed
        reward_total = self._pending_reward
        self._pending_executed = 0
        self._pending_reward = 0.0
        self._last_frame_sim_steps = self.sim_steps

        frames = self._render_frames()
        return {
            "images": frames,
            "state": MotionController.state(self.scene, self.observation),
            "instruction": self.instruction,
            "action_id": self.action_id,
            "action_phase": phase,
            "done": self.done,
            "reward": reward_total,
            "executed_delta": executed,
            "total_steps": self.total_steps,
            "sim_steps": self.sim_steps,
            "env_end_reason": self._end_reason,
            "goal_reached": getattr(self, "_goal_reached", False),
        }

    def close_scene(self) -> None:
        if self.scene is not None:
            self.scene.close()
            self.scene = None
        self.observation = None
        self.controller = None
        self.next_step_deadline = None


def serve(conn: Connection) -> None:
    session = _StreamingLiberoSession()
    conn.send("ready")
    try:
        while True:
            if session.is_autonomous_active():
                now = time.monotonic()
                if session.next_step_deadline is not None and now >= session.next_step_deadline:
                    session.advance_autonomous_until(now)
                    now = time.monotonic()
                if session.is_autonomous_active() and session.next_step_deadline is not None:
                    wait_s = max(0.0, session.next_step_deadline - now)
                    if not conn.poll(wait_s):
                        session.advance_autonomous_until(time.monotonic())
                        continue

            try:
                req = conn.recv()
            except EOFError:
                break
            try:
                op = req["op"]
                if op == "open":
                    reply = session.open(
                        req["env_args"],
                        frame_size=int(req.get("frame_size", 512)),
                        max_steps=req.get("max_steps"),
                        autonomous_hz=float(req.get("autonomous_hz", 0.0)),
                        continuous_session=bool(req.get("continuous_session", False)),
                    )
                elif op == "set_action":
                    reply = session.set_action(req["action"], req.get("action_id"))
                elif op == "preempt":
                    reply = session.preempt()
                elif op == "tick":
                    reply = session.tick(
                        int(req.get("n_steps", 4)),
                        advance_when_idle=bool(req.get("advance_when_idle", True)),
                    )
                elif op == "close":
                    session.close_scene()
                    reply = {"ok": True}
                else:
                    reply = {"error": f"Unknown op: {op!r}"}
            except Exception:
                reply = {"error": traceback.format_exc()}
            conn.send(reply)
    finally:
        session.close_scene()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fd", type=int, required=True)
    args = parser.parse_args()
    serve(Connection(args.fd))


if __name__ == "__main__":
    main()
