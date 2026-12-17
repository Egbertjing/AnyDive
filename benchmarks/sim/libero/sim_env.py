from __future__ import annotations

import os

os.environ.setdefault("__GL_SHADER_DISK_CACHE_PATH", f"/tmp/nvidia-glcache-{os.getuid()}")

import functools
import logging
import re
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import numpy as np
import torch
from PIL import Image

from benchmarks.sim.libero.controller import MotionController
from benchmarks.sim.env import StatelessEnv
from benchmarks.sim.process import SimulatorProcess
from benchmarks.sim.schemas import EnvResult, ServerContext


logger = logging.getLogger(__name__)


class LiberoSimEnv(StatelessEnv):
    ACTION_DIM = 7
    FRAME_SIZE = 512
    MIRRORED_SIDE_BY_SIDE = {"left": "right", "right": "left"}
    MAX_STEP_N_BY_SUITE = {"libero_spatial": 220, "libero_object": 280, "libero_goal": 300, "libero_10": 520}
    SEED = 7
    TRIALS_PER_TASK = 50
    STABILIZATION_STEP_N = 10
    STABILIZATION_ACTION = np.array([0.0, 0.0, 0.0, 0.0, 0.0, 0.0, -1.0])
    RENDER_THREAD_N = 4
    SINGLE_THREAD_VARIABLES = {
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "NUMEXPR_NUM_THREADS": "1",
    }
    OBSERVATION_KEY_BY_CAMERA = {"agentview": "agentview_image", "wrist": "robot0_eye_in_hand_image"}
    SLOT_RESOURCE = "libero"
    SERVER_RESOURCES = {"num_cpus": 1, "resources": {SLOT_RESOURCE: 1}}
    START_TIMEOUT_S = 600.0
    SCHEMA = MotionController.SCHEMA
    CAMERAS = ("agentview", "wrist")
    ENVIRONMENT_PROMPT = Path(__file__).with_name("environment_prompt.md").read_text().strip()
    ROLLOUT_TIMEOUT_S = 180.0

    _benchmark_by_suite: dict[str, Any] = {}

    def __init__(self, suite: str, task_id: int, trial_id: int) -> None:
        if suite not in self.MAX_STEP_N_BY_SUITE:
            raise ValueError(f"unknown suite {suite!r}; known: {sorted(self.MAX_STEP_N_BY_SUITE)}")
        assert 0 <= int(trial_id) < self.TRIALS_PER_TASK, (
            f"trial {trial_id} out of range (0..{self.TRIALS_PER_TASK - 1})"
        )

        self.suite = suite
        self.task_id = int(task_id)
        self.trial_id = int(trial_id)

        self.scene: Any = None
        self._render_cache: dict[tuple, Any] = {}

        self._scene_cls = self._bind_rendering()

    @classmethod
    def server_n(cls, config: dict[str, Any], cluster_resources: dict[str, float]) -> int:
        slot_n = int(cluster_resources.get(cls.SLOT_RESOURCE, 0))
        if slot_n == 0:
            raise RuntimeError(
                f"no machine of the Ray cluster offers the resource {cls.SLOT_RESOURCE}: scripts/start_ray_node.sh "
                "gives a rollout machine LIBERO_SERVERS_PER_NODE of it, a server each"
            )

        return slot_n

    @classmethod
    def setup_env(cls, context: ServerContext) -> tuple[list[SimulatorProcess], int]:
        mesa_dir = os.environ["LIBERO_MESA_DIR"]
        variables = {
            **os.environ,
            **cls.SINGLE_THREAD_VARIABLES,
            "LD_LIBRARY_PATH": f"{mesa_dir}/lib"
            + (os.pathsep + os.environ["LD_LIBRARY_PATH"] if os.environ.get("LD_LIBRARY_PATH") else ""),
            "__EGL_VENDOR_LIBRARY_FILENAMES": f"{mesa_dir}/share/glvnd/egl_vendor.d/50_mesa.json",
            "LIBGL_DRIVERS_PATH": f"{mesa_dir}/lib/dri",
            "GALLIUM_DRIVER": "llvmpipe",
            "LIBGL_ALWAYS_SOFTWARE": "1",
            "LP_NUM_THREADS": str(cls.RENDER_THREAD_N),
            "XDG_RUNTIME_DIR": os.path.join(os.environ.get("TMPDIR", "/tmp"), f"xdg_{os.environ.get('USER') or 'root'}"),
            "CUDA_VISIBLE_DEVICES": "",
        }

        process = SimulatorProcess(
            "sim", cls, os.environ["LIBERO_PYTHON"], [], variables, SimulatorProcess.REPO_ROOT, context.log_dir
        )

        return [process], 1

    @classmethod
    def task_name(cls, env_args: dict[str, Any]) -> str:
        return f"{env_args['suite']}/task_{env_args['task_id']}"

    def rollout(self, history: list[list[float]], action: dict[str, Any] | None) -> EnvResult:
        max_step_n = self.MAX_STEP_N_BY_SUITE[self.suite]
        history = np.asarray(history, dtype=np.float64).reshape(-1, self.ACTION_DIM)
        if len(history) > max_step_n:
            raise ValueError(f"{len(history)} history actions exceed the {self.suite} budget of {max_step_n} steps")

        try:
            observation = self._open_scene()

            for native_action in history:
                observation = self._step(native_action)

            actions: list[list[float]] = []
            rewards: list[float] = []
            outcome = None
            done = len(history) >= max_step_n
            if action is not None and not done:
                with self._no_render():
                    observation, actions, rewards, done, outcome = MotionController(
                        self.scene, observation, action
                    ).move(max_step_n - len(history))

            result: EnvResult = {
                "images": None,
                "state": MotionController.state(self.scene, observation),
                "actions": actions,
                "rewards": rewards,
                "done": done,
                "executed": len(actions),
                "outcome": outcome,
                "instruction": re.sub(
                    r"\b(left|right)\b",
                    lambda match: self.MIRRORED_SIDE_BY_SIDE[match.group(1)],
                    str(self._benchmark().get_task(self.task_id).language),
                ),
            }
            if not done:
                if len(history) or actions:
                    observation = self.scene.env._get_observations(force_update=True)

                result["images"] = [
                    Image.fromarray(
                        np.ascontiguousarray(
                            observation[self.OBSERVATION_KEY_BY_CAMERA[camera]][::-1, ::-1], dtype=np.uint8
                        )
                    )
                    for camera in self.CAMERAS
                ]
        finally:
            self._close_scene()

        return result

    def _bind_rendering(self):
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

    def _open_scene(self) -> dict[str, np.ndarray]:
        self._close_scene()

        bddl_file = self._benchmark().get_task_bddl_file_path(self.task_id)
        with self._permissive_torch_load():
            init_state = self._benchmark().get_task_init_states(self.task_id)[self.trial_id]

        self.scene = self._scene_cls(
            bddl_file_name=bddl_file, camera_heights=self.FRAME_SIZE, camera_widths=self.FRAME_SIZE, hard_reset=False
        )

        self.scene.seed(self.SEED)
        self.scene.reset()
        self.scene.set_init_state(init_state)

        for _ in range(self.STABILIZATION_STEP_N - 1):
            self._step(self.STABILIZATION_ACTION)
        observation, _, _, _ = self.scene.step(self.STABILIZATION_ACTION)

        return observation

    @staticmethod
    @contextmanager
    def _permissive_torch_load():
        torch_load = torch.load

        @functools.wraps(torch_load)
        def permissive_load(*args, **kwargs):
            kwargs.setdefault("weights_only", False)
            return torch_load(*args, **kwargs)

        torch.load = permissive_load

        try:
            yield
        finally:
            torch.load = torch_load

    def _step(self, native_action: np.ndarray) -> dict[str, np.ndarray]:
        with self._no_render():
            observation, _, _, _ = self.scene.step(native_action)

        return observation

    def _close_scene(self) -> None:
        if self.scene is not None:
            self.scene.close()
            self.scene = None

    @contextmanager
    def _no_render(self):
        sim = self.scene.sim
        render = sim.render
        sim.render = self._noop_render

        try:
            yield
        finally:
            sim.render = render

    def _benchmark(self):
        benchmark = self._benchmark_by_suite.get(self.suite)
        if benchmark is None:
            from libero.libero.benchmark import get_benchmark_dict

            benchmark = self._benchmark_by_suite[self.suite] = get_benchmark_dict()[self.suite]()
            logger.info("LiberoSimEnv: suite %s, %d tasks", self.suite, benchmark.n_tasks)

        return benchmark

    def _noop_render(
        self,
        width: int | None = None,
        height: int | None = None,
        *,
        camera_name: str | None = None,
        depth: bool = False,
        mode: str = "offscreen",
        device_id: int = -1,
        segmentation: bool = False,
    ) -> np.ndarray | tuple[np.ndarray, np.ndarray]:
        h, w = height or 1, width or 1
        key = (h, w, depth)

        result = self._render_cache.get(key)
        if result is None:
            frame = np.zeros((h, w, 3), dtype=np.uint8)
            result = (frame, np.zeros((h, w), dtype=np.float32)) if depth else frame
            self._render_cache[key] = result

        return result
