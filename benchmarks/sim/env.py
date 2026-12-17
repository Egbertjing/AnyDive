from __future__ import annotations

import json
import traceback
from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import contextmanager
from multiprocessing.connection import Connection
from typing import TYPE_CHECKING, Any

from benchmarks.sim.schemas import EnvResult, ServerContext

if TYPE_CHECKING:
    from benchmarks.sim.process import SimulatorProcess


class BaseEnv(ABC):
    CLIENT_CLASS_PATH: str
    SERVER_RESOURCES: dict[str, Any]
    START_TIMEOUT_S: float
    SCHEMA: dict[str, tuple[str, ...]]
    CAMERAS: tuple[str, ...]
    ENVIRONMENT_PROMPT: str
    LOG_KEYS: tuple[str, ...] = ()

    @classmethod
    def server_n(cls, config: dict[str, Any], cluster_resources: dict[str, float]) -> int:
        return int(config["server_n"])

    @classmethod
    def session_cap(cls, config: dict[str, Any]) -> int | None:
        return None

    @classmethod
    @abstractmethod
    def setup_env(cls, context: ServerContext) -> tuple[list[SimulatorProcess], int]:
        pass

    @classmethod
    @contextmanager
    def process_context(cls, context_args: list[str]) -> Iterator[None]:
        yield

    @classmethod
    @abstractmethod
    def run(cls, conn: Connection) -> None:
        pass

    @classmethod
    @abstractmethod
    def task_name(cls, env_args: dict[str, Any]) -> str:
        pass

    @classmethod
    def environment_prompt(cls, result: EnvResult) -> str:
        return cls.ENVIRONMENT_PROMPT


class StatelessEnv(BaseEnv):
    CLIENT_CLASS_PATH = "benchmarks.sim.client.StatelessClient"
    ROLLOUT_TIMEOUT_S: float

    @abstractmethod
    def rollout(self, history: list[Any], action: Any) -> EnvResult:
        pass

    @classmethod
    def run(cls, conn: Connection) -> None:
        env_by_args: dict[str, StatelessEnv] = {}
        conn.send("ready")

        while True:
            try:
                request = conn.recv()
            except EOFError:
                break

            try:
                args_key = json.dumps(request["env_args"], sort_keys=True)
                if args_key not in env_by_args:
                    env_by_args[args_key] = cls(**request["env_args"])
                reply = env_by_args[args_key].rollout(request["history"], request["action"])
            except Exception:
                reply = {"error": traceback.format_exc()}

            conn.send(reply)


class StatefulEnv(BaseEnv):
    CLIENT_CLASS_PATH = "benchmarks.sim.client.StatefulClient"
    OPEN_OP = "open"
    STEP_OP = "step"
    WARM_UP_OP = "warm"
    OPEN_TIMEOUT_S: float
    STEP_TIMEOUT_S: float

    @abstractmethod
    def open(self) -> EnvResult:
        pass

    @abstractmethod
    def step(self, action: Any) -> EnvResult:
        pass

    @abstractmethod
    def close(self) -> None:
        pass

    @classmethod
    def run(cls, conn: Connection) -> None:
        env = None
        conn.send("ready")

        try:
            while True:
                try:
                    request = conn.recv()
                except EOFError:
                    break

                try:
                    if request["op"] == cls.STEP_OP:
                        reply = env.step(request["action"])
                    else:
                        env = cls(**request["env_args"])
                        result = env.open()
                        reply = result if request["op"] == cls.OPEN_OP else {}
                except EpisodeLost:
                    break
                except Exception:
                    reply = {"error": traceback.format_exc()}

                conn.send(reply)
        finally:
            if env is not None:
                env.close()


class EpisodeLost(RuntimeError):
    pass
