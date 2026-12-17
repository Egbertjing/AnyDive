from __future__ import annotations

import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

from benchmarks.sim.robodojo.sim_env import RoboDojoSimEnv
from benchmarks.sim.robodojo.mps import MPSDaemon
from benchmarks.sim.process import SimulatorProcess
from benchmarks.sim.schemas import ServerContext


class RoboDojoApps:
    EXEC_ISAAC_PYTHON_PATH = Path(__file__).resolve().with_name("exec_isaac_python.sh")
    NO_INOTIFY_SOURCE_PATH = Path(__file__).with_name("no_inotify.c")
    DEVICE = "cpu"
    MAX_CONCURRENT_START_N = 8
    KIT_CACHE_DIR_NAME = "kit"
    DIRECTORY_BY_VARIABLE = {
        "XDG_CACHE_HOME": "xdg_cache",
        "CUDA_CACHE_PATH": "cuda",
        "__GL_SHADER_DISK_CACHE_PATH": "glcache",
        "OPTIX_CACHE_PATH": "optix",
    }
    DIRECTORY_NAMES = (KIT_CACHE_DIR_NAME, *DIRECTORY_BY_VARIABLE.values())
    XDG_RUNTIME_DIR = Path("/tmp/xdg-runtime")
    XDG_RUNTIME_DIR_MODE = 0o700
    OMP_THREAD_N = 4
    WARM_UP_ENV_ARGS = {
        "task_name": "stack_bowls",
        "config_name": "arx_x5",
        "layout_set": 0,
        "layout_id": 0,
        "random_seed": 0,
    }
    APPS_PER_MPS_DAEMON = 16

    def __init__(self, context: ServerContext) -> None:
        self.context = context

        self.robodojo_root = Path(os.environ["ROBODOJO_ROOT"])
        self.kit_exts_dir = os.environ["ROBODOJO_KIT_EXTS_DIR"]
        self.mesh_store_template_dir = os.environ.get("ROBODOJO_MESH_STORE_TEMPLATE_DIR")
        self.apps_per_gpu = int(context.config["apps_per_gpu"])
        self.host = socket.gethostname().split(".")[0]

        self.local_dir = Path(os.environ["ROBODOJO_LOCAL_DIR"]) / f"gpu{'-'.join(str(gpu) for gpu in context.gpu_ids)}"
        self.mesh_store_dir = self.local_dir / "mesh_store"
        self.no_inotify_library_path = self.local_dir / "libno_inotify.so"

        self.gpu_uuid_by_index = self.gpu_uuids()

    def setup_apps(self) -> tuple[list[SimulatorProcess], int]:
        self.context.log(
            f"Apps on GPUs {self.context.gpu_ids} x {self.apps_per_gpu}, {self.MAX_CONCURRENT_START_N} starting at once"
        )

        shutil.rmtree(self.local_dir, ignore_errors=True)
        self.local_dir.mkdir(parents=True)
        if self.mesh_store_template_dir:
            shutil.copytree(self.mesh_store_template_dir, self.mesh_store_dir)
        else:
            self.mesh_store_dir.mkdir()
        self.build_no_inotify(self.no_inotify_library_path)
        self.XDG_RUNTIME_DIR.mkdir(mode=self.XDG_RUNTIME_DIR_MODE, parents=True, exist_ok=True)

        return self._apps(self._warm_up()), self.MAX_CONCURRENT_START_N

    def variables(self, gpu: int, app_dir: Path, mps_daemon: MPSDaemon | None) -> dict[str, str]:
        return {
            **(mps_daemon.variables() if mps_daemon else os.environ),
            "CUDA_VISIBLE_DEVICES": self.gpu_uuid_by_index[gpu],
            **{variable: str(app_dir / name) for variable, name in self.DIRECTORY_BY_VARIABLE.items()},
            "PYTHONPATH": f"{self.robodojo_root}:{self.robodojo_root}/XPolicyLab",
            "PYTHONDONTWRITEBYTECODE": "1",
            "OMP_NUM_THREADS": str(self.OMP_THREAD_N),
            "XDG_RUNTIME_DIR": str(self.XDG_RUNTIME_DIR),
            "ACCEPT_EULA": "Y",
            "OMNI_KIT_ACCEPT_EULA": "YES",
            "LD_PRELOAD": str(self.no_inotify_library_path),
        }

    def context_args(self, gpu: int, app_dir: Path) -> list[str]:
        kit_args = f" --portable --portable-root {app_dir / self.KIT_CACHE_DIR_NAME}"
        kit_args += f" --/UJITSO/datastore/localCachePath={self.mesh_store_dir}"
        kit_args += " --/plugins/carb.tasking.plugin/suppressTaskException=false"
        kit_args += f" --/renderer/multiGpu/enabled=false --/renderer/activeGpu={gpu} --/physics/cudaDevice=0"
        kit_args += " --enable isaacsim.replicator.behavior --enable isaacsim.sensors.camera"
        kit_args += f" --ext-folder {self.kit_exts_dir} --/app/extensions/registryEnabled=false"

        return [
            "--repo-root",
            str(self.robodojo_root),
            "--headless",
            "--device",
            self.DEVICE,
            "--enable_cameras",
            "--kit_args",
            kit_args,
        ]

    def _warm_up(self) -> Path:
        template, gpu = self.local_dir / "template", self.context.gpu_ids[0]
        for name in self.DIRECTORY_NAMES:
            (template / name).mkdir(parents=True)
        process = SimulatorProcess(
            f"{self.host}-warm-up",
            RoboDojoSimEnv,
            str(self.EXEC_ISAAC_PYTHON_PATH),
            self.context_args(gpu, template),
            self.variables(gpu, template, None),
            self.robodojo_root,
            self.context.log_dir,
        )

        start_time = time.monotonic()
        error = process.warm_up(self.WARM_UP_ENV_ARGS)
        if error is not None or process.poll() != 0:
            raise RuntimeError(
                f"the warm-up of the Kit cache failed (exit {process.poll()}): {error}; see {process.log_path}"
            )
        self.context.log(f"warmed up the Kit cache in {time.monotonic() - start_time:.0f}s")

        return template

    def _apps(self, template: Path) -> list[SimulatorProcess]:
        apps = []
        for gpu in self.context.gpu_ids:
            for number in range(self.apps_per_gpu):
                if number % self.APPS_PER_MPS_DAEMON == 0:
                    label = f"{self.host}-g{gpu}-{number // self.APPS_PER_MPS_DAEMON}"
                    mps_daemon = MPSDaemon(
                        self.local_dir / "mps" / label,
                        self.context.log_dir / f"mps-{label}.log",
                        self.gpu_uuid_by_index[gpu],
                    )
                    mps_daemon.start()
                name = f"{self.host}-g{gpu}-a{number}"
                app_dir = self.local_dir / name
                shutil.copytree(template, app_dir, symlinks=True)
                apps.append(
                    SimulatorProcess(
                        name,
                        RoboDojoSimEnv,
                        str(self.EXEC_ISAAC_PYTHON_PATH),
                        self.context_args(gpu, app_dir),
                        self.variables(gpu, app_dir, mps_daemon),
                        self.robodojo_root,
                        self.context.log_dir,
                    )
                )

        return apps

    @staticmethod
    def gpu_uuids() -> dict[int, str]:
        gpu_table = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=index,uuid", "--format=csv,noheader"], text=True
        )

        return {
            int(index): gpu_uuid.strip()
            for index, gpu_uuid in (line.split(",") for line in gpu_table.strip().splitlines())
        }

    @classmethod
    def build_no_inotify(cls, library_path: Path) -> None:
        subprocess.run(
            ["gcc", "-O2", "-fPIC", "-shared", str(cls.NO_INOTIFY_SOURCE_PATH), "-ldl", "-o", str(library_path)],
            check=True,
        )
