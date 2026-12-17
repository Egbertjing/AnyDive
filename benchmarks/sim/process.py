from __future__ import annotations

import argparse
import os
import pickle
import pkgutil
import signal
import subprocess
from multiprocessing import Pipe
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any

from benchmarks.sim.env import BaseEnv, StatefulEnv
from benchmarks.sim.system_utils import die_with_parent


class SimulatorProcess:
    KILL_TIMEOUT_S = 10.0
    REPO_ROOT = Path(__file__).resolve().parents[2]

    def __init__(
        self,
        name: str,
        env_class: type[BaseEnv],
        python: str,
        context_args: list[str],
        variables: dict[str, str],
        cwd: str | Path,
        log_dir: Path,
    ) -> None:
        self.name = name
        self.command = [
            python,
            "-u",
            "-m",
            "benchmarks.sim.process",
            "--env",
            f"{env_class.__module__}.{env_class.__qualname__}",
        ]
        self.context_args = context_args
        python_path = os.pathsep.join(filter(None, [str(self.REPO_ROOT), variables.get("PYTHONPATH")]))
        self.variables = {**variables, "PYTHONPATH": python_path}
        self.cwd = cwd
        self.log_dir = log_dir

        self.popen: subprocess.Popen | None = None
        self.conn: Connection | None = None
        self.start_n = 0
        self.log_path: Path | None = None

    def warm_up(self, env_args: dict[str, Any]) -> str | None:
        self.start()
        try:
            request = {"op": StatefulEnv.WARM_UP_OP, "env_args": env_args}
            reply = self.call(request, None) if self.wait_ready(None) else None
        except (EOFError, OSError):
            reply = None
        self.close()
        self.wait_or_kill(None)

        return "no reply" if reply is None else pickle.loads(reply).get("error")

    def start(self) -> None:
        conn, process_end = Pipe()
        self.start_n += 1
        self.log_path = self.log_dir / f"{self.name}-{self.start_n}.log"

        with self.log_path.open("ab") as log_file:
            self.popen = subprocess.Popen(
                [*self.command, "--fd", str(process_end.fileno()), "--", *self.context_args],
                cwd=self.cwd,
                env=self.variables,
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                pass_fds=(process_end.fileno(),),
                start_new_session=True,
                preexec_fn=die_with_parent,
            )

        process_end.close()
        self.conn = conn

    def wait_ready(self, timeout: float | None) -> bool:
        if not self.conn.poll(timeout):
            raise TimeoutError(f"not past its start within {timeout:.0f}s")

        try:
            self.conn.recv_bytes()
        except EOFError:
            return False

        return True

    def call(self, request: Any, timeout: float | None) -> bytes:
        conn = self.conn
        conn.send(request)
        if not conn.poll(timeout):
            raise TimeoutError(f"no reply within {timeout:.0f}s")

        return conn.recv_bytes()

    def close(self) -> None:
        self.conn.close()

    def wait_or_kill(self, timeout: float | None) -> None:
        try:
            self.popen.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(self.popen.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                self.popen.wait(timeout=self.KILL_TIMEOUT_S)
            except subprocess.TimeoutExpired:
                pass

    def poll(self) -> int | None:
        return self.popen.poll()


class SimulatorCommand:
    """The entry point of every simulator process (python -m benchmarks.sim.process --env module.Class --fd N -- ARGS): it
    replies to its server's requests on the pipe of fd N with envs of the class, inside the class's process context."""

    def __init__(self, args: argparse.Namespace) -> None:
        self.env_class: type[BaseEnv] = pkgutil.resolve_name(args.env)
        self.context_args: list[str] = args.context_args
        self.fd: int = args.fd

    @classmethod
    def from_command_line(cls) -> SimulatorCommand:
        parser = argparse.ArgumentParser(description=cls.__doc__)
        parser.add_argument("--fd", type=int, required=True, help="its end of its server's pipe")
        parser.add_argument("--env", required=True, help="the env class, module.Class")
        parser.add_argument(
            "context_args", nargs="*", help="the arguments of the env class's process context, after --"
        )

        return cls(parser.parse_args())

    def run(self) -> None:
        with self.env_class.process_context(self.context_args):
            self.env_class.run(Connection(self.fd))


if __name__ == "__main__":
    SimulatorCommand.from_command_line().run()
