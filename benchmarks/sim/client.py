from __future__ import annotations

import pickle
from abc import ABC, abstractmethod
from typing import Any

import ray
from ray.exceptions import ActorDiedError, ActorUnavailableError, RayActorError

from benchmarks.sim.env import BaseEnv, EpisodeLost, StatefulEnv, StatelessEnv
from benchmarks.sim.schemas import EnvResult
from benchmarks.sim.server import ServerPool


class BaseClient(ABC):
    def __init__(self, env_class: type[BaseEnv]) -> None:
        self.server_pool = ray.get_actor(ServerPool.name_of(env_class), namespace=ServerPool.NAMESPACE)

    @abstractmethod
    async def open(self, uid: str, env_args: dict[str, Any]) -> EnvResult:
        pass

    @abstractmethod
    async def step(self, uid: str, action: Any) -> EnvResult:
        pass

    @abstractmethod
    async def close(self, uid: str) -> None:
        pass

    @staticmethod
    def _result(reply: bytes) -> EnvResult:
        result = pickle.loads(reply)
        if "error" in result:
            raise RuntimeError(result["error"])

        return result


class StatelessClient(BaseClient):
    def __init__(self, env_class: type[StatelessEnv]) -> None:
        super().__init__(env_class)
        self.replay_by_uid: dict[str, tuple[dict[str, Any], list[Any]]] = {}

    async def open(self, uid: str, env_args: dict[str, Any]) -> EnvResult:
        self.replay_by_uid[uid] = env_args, []

        return await self._rollout(env_args, [], None)

    async def step(self, uid: str, action: Any) -> EnvResult:
        env_args, actions = self.replay_by_uid[uid]
        result = await self._rollout(env_args, actions, action)
        actions.extend(result["actions"])

        return result

    async def close(self, uid: str) -> None:
        self.replay_by_uid.pop(uid, None)

    async def _rollout(self, env_args: dict[str, Any], history: list[Any], action: Any) -> EnvResult:
        request = {"env_args": env_args, "history": history, "action": action}
        while True:
            server = await self.server_pool.acquire.remote()
            try:
                return self._result(await server.rollout.remote(request))
            except ActorDiedError:
                server = None
            except ActorUnavailableError:
                pass
            finally:
                if server is not None:
                    await self.server_pool.release.remote(server)


class StatefulClient(BaseClient):
    def __init__(self, env_class: type[StatefulEnv]) -> None:
        super().__init__(env_class)
        self.server_by_uid: dict[str, Any] = {}

    async def open(self, uid: str, env_args: dict[str, Any]) -> EnvResult:
        while True:
            server = await self.server_pool.acquire.remote()
            self.server_by_uid[uid] = server
            try:
                return self._result(await server.open.remote(uid, env_args))
            except ActorDiedError:
                del self.server_by_uid[uid]
            except ActorUnavailableError:
                await self.server_pool.release.remote(self.server_by_uid.pop(uid))

    async def step(self, uid: str, action: Any) -> EnvResult:
        try:
            reply = await self.server_by_uid[uid].step.remote(uid, action)
        except RayActorError as exc:
            raise EpisodeLost(f"{type(exc).__name__}: {exc}") from exc

        return self._result(reply)

    async def close(self, uid: str) -> None:
        server = self.server_by_uid.pop(uid, None)
        if server is None:
            return

        try:
            await server.close.remote(uid)
        except ActorDiedError:
            return
        except ActorUnavailableError:
            pass

        await self.server_pool.release.remote(server)
