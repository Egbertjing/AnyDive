from __future__ import annotations

import asyncio
import os
import queue
import socket
import threading
import time
import traceback
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from enum import Enum
from pathlib import Path
from typing import Any

import ray
from ray.actor import ActorHandle
from ray.exceptions import GetTimeoutError

from benchmarks.sim.env import BaseEnv, EpisodeLost, StatefulEnv
from benchmarks.sim.schemas import ServerContext
from benchmarks.sim.ray_utils import ON_RAY_HEAD


class ProcessState(Enum):
    UNAVAILABLE = "unavailable"
    IDLE = "idle"
    IN_USE = "in use"


class Server:
    ROLLOUT_ATTEMPT_N = 2
    FIRST_START_ATTEMPT_N = 3
    FAILED_EXIT_STATUS = 1
    LOG_FILE_NAME = "server.log"

    def __init__(self, env_class: type[BaseEnv], config: dict) -> None:
        self.env_class = env_class
        self.name = f"{socket.gethostname()}-{os.getpid()}"
        self.log_dir = Path(str(config["log_dir"])) / self.name
        self.log_dir.mkdir(parents=True, exist_ok=True)

        context = ServerContext(config, self.log_dir, [int(gpu) for gpu in ray.get_gpu_ids()], self.log)
        self.processes, max_concurrent_start_n = env_class.setup_env(context)
        self.states = [ProcessState.UNAVAILABLE] * len(self.processes)
        self.episode_uids: list[str | None] = [None] * len(self.processes)
        self.idle_indices: queue.Queue[int] = queue.Queue()
        self.state_condition = threading.Condition()
        self.start_permits = threading.Semaphore(max_concurrent_start_n)
        self.call_threads = ThreadPoolExecutor(max_workers=len(self.processes))

        first_starts = [Future() for _ in self.processes]
        for index, first_start in enumerate(first_starts):
            threading.Thread(target=self._daemon, args=(index, first_start), daemon=True).start()

        for first_start in as_completed(first_starts):
            first_start.result()
        self.log(f"started {len(self.processes)} processes on {socket.gethostname()}")

    def log(self, message: str) -> None:
        with (self.log_dir / self.LOG_FILE_NAME).open("a") as log_file:
            print(f"[{time.strftime('%H:%M:%S')}] {message}", file=log_file)

    def process_n(self) -> int:
        return len(self.processes)

    async def rollout(self, request: dict[str, Any]) -> bytes:
        for _ in range(self.ROLLOUT_ATTEMPT_N):
            index = await self._acquire(None)
            try:
                reply = await self._call(index, request, self.env_class.ROLLOUT_TIMEOUT_S)
            except EpisodeLost as exc:
                last_error = exc
                continue
            self._release(index)
            return reply

        raise RuntimeError(f"the simulator process failed {self.ROLLOUT_ATTEMPT_N} times in a row: {last_error}")

    async def open(self, uid: str, env_args: dict[str, Any]) -> bytes:
        index = await self._acquire(uid)

        return await self._call(index, {"op": StatefulEnv.OPEN_OP, "env_args": env_args}, self.env_class.OPEN_TIMEOUT_S)

    async def step(self, uid: str, action: Any) -> bytes:
        index = self._index(uid)
        if index is None:
            raise EpisodeLost(f"{self.name}: the episode {uid} is gone")

        return await self._call(index, {"op": StatefulEnv.STEP_OP, "action": action}, self.env_class.STEP_TIMEOUT_S)

    async def close(self, uid: str) -> None:
        index = self._index(uid)
        if index is not None:
            self._restart(index)

    def _daemon(self, index: int, first_start: Future) -> None:
        process = self.processes[index]
        try:
            while True:
                with self.start_permits:
                    process.start()
                    try:
                        is_ready = process.wait_ready(self.env_class.START_TIMEOUT_S)
                    except TimeoutError:
                        self.log(f"{process.name} hung in start {process.start_n}, killed")
                        process.wait_or_kill(0)
                        is_ready = False
                if is_ready:
                    self._release(index)
                if is_ready and not first_start.done():
                    first_start.set_result(None)

                process.wait_or_kill(None)
                with self.state_condition:
                    self.state_condition.wait_for(lambda: self.states[index] != ProcessState.IN_USE)
                    self.states[index] = ProcessState.UNAVAILABLE
                process.close()
                if process.poll() != 0:
                    self.log(f"{process.name} exited with {process.poll()} after start {process.start_n}")

                if not first_start.done() and process.start_n == self.FIRST_START_ATTEMPT_N:
                    first_start.set_exception(
                        RuntimeError(
                            f"{self.name}: {process.name} ended in its start "
                            f"{self.FIRST_START_ATTEMPT_N} times in a row; see "
                            f"{process.log_path}"
                        )
                    )
                    return
        except BaseException:
            self.log(f"failed\n{traceback.format_exc()}")
            os._exit(self.FAILED_EXIT_STATUS)

    async def _acquire(self, uid: str | None) -> int:
        while True:
            index = await asyncio.get_running_loop().run_in_executor(self.call_threads, self.idle_indices.get)
            with self.state_condition:
                if self.states[index] == ProcessState.IDLE:
                    self.states[index], self.episode_uids[index] = ProcessState.IN_USE, uid
                    return index

    async def _call(self, index: int, request: dict[str, Any], timeout: float) -> bytes:
        process, loop = self.processes[index], asyncio.get_running_loop()
        try:
            return await loop.run_in_executor(self.call_threads, process.call, request, timeout)
        except TimeoutError as exc:
            error = exc
            await loop.run_in_executor(self.call_threads, process.wait_or_kill, 0)
        except (EOFError, OSError) as exc:
            error = exc

        self._restart(index)
        raise EpisodeLost(f"{self.name} {process.name} after start {process.start_n}: {type(error).__name__}: {error}")

    def _release(self, index: int) -> None:
        with self.state_condition:
            self.states[index] = ProcessState.IDLE
            self.state_condition.notify_all()
        self.idle_indices.put(index)

    def _restart(self, index: int) -> None:
        self.processes[index].close()
        with self.state_condition:
            self.states[index], self.episode_uids[index] = ProcessState.UNAVAILABLE, None
            self.state_condition.notify_all()

    def _index(self, uid: str) -> int | None:
        with self.state_condition:
            return self.episode_uids.index(uid) if uid in self.episode_uids else None


class ServerPool:
    NAMESPACE = "anydive_rua"
    MAX_CONCURRENCY = 100_000
    SERVER_MAX_RESTARTS = -1

    def __init__(self, env_class: type[BaseEnv], config: dict, server_n: int) -> None:
        server_class = ray.remote(Server).options(max_restarts=self.SERVER_MAX_RESTARTS, **env_class.SERVER_RESOURCES)
        self.servers = [server_class.remote(env_class, config) for _ in range(server_n)]
        self.free_servers: asyncio.Queue[ActorHandle] = asyncio.Queue()

    @classmethod
    def start(cls, env_class: type[BaseEnv], config: dict) -> ActorHandle:
        server_n = env_class.server_n(config, ray.cluster_resources())

        pool_class = ray.remote(cls).options(
            name=cls.name_of(env_class),
            namespace=cls.NAMESPACE,
            num_cpus=0,
            resources=ON_RAY_HEAD,
            max_concurrency=cls.MAX_CONCURRENCY,
        )
        pool = pool_class.remote(env_class, config, server_n)

        try:
            ray.get(pool.fill.remote(), timeout=env_class.START_TIMEOUT_S)
        except GetTimeoutError as exc:
            raise RuntimeError(
                f"{env_class.__qualname__}'s servers did not start within "
                f"{env_class.START_TIMEOUT_S:.0f}s (SERVER_RESOURCES "
                f"{env_class.SERVER_RESOURCES})"
            ) from exc

        return pool

    async def fill(self) -> None:
        process_ns = await asyncio.gather(*(server.process_n.remote() for server in self.servers))
        for index in range(max(process_ns)):
            for server, process_n in zip(self.servers, process_ns):
                if index < process_n:
                    self.free_servers.put_nowait(server)

    async def acquire(self) -> ActorHandle:
        return await self.free_servers.get()

    async def release(self, server: ActorHandle) -> None:
        self.free_servers.put_nowait(server)

    @staticmethod
    def name_of(env_class: type[BaseEnv]) -> str:
        return f"servers of {env_class.__qualname__}"
