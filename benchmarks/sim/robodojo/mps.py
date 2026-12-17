import os
import subprocess
import time
from pathlib import Path

from benchmarks.sim.system_utils import die_with_parent


class MPSDaemon:
    START_TIMEOUT_S = 60
    START_POLL_S = 1

    def __init__(self, pipe_dir: Path, log_path: Path, gpu_uuid: str) -> None:
        self.pipe_dir, self.log_path, self.gpu_uuid = pipe_dir, log_path, gpu_uuid

    def start(self) -> None:
        self.pipe_dir.mkdir(parents=True)

        with self.log_path.open("ab") as log_file:
            popen = subprocess.Popen(
                ["nvidia-cuda-mps-control", "-f"],
                env={**self.variables(), "CUDA_VISIBLE_DEVICES": self.gpu_uuid},
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                preexec_fn=die_with_parent,
            )

        deadline = time.monotonic() + self.START_TIMEOUT_S
        while not (self.pipe_dir / "control").exists():
            if popen.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError(f"the MPS control daemon of {self.pipe_dir} did not start; see {self.log_path}")
            time.sleep(self.START_POLL_S)

    def variables(self) -> dict[str, str]:
        return {**os.environ, "CUDA_MPS_PIPE_DIRECTORY": str(self.pipe_dir)}
