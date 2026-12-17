from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from benchmarks.core.schema import (
    ActionStatus,
    ClockMode,
    EnvEvent,
    EnvSpec,
    EpisodeSpec,
    Observation,
)


class EnvSessionError(RuntimeError):
    pass


class EpisodeLostError(RuntimeError):
    pass


class BenchmarkEnv(ABC):
    @property
    @abstractmethod
    def spec(self) -> EnvSpec:
        pass

    @abstractmethod
    async def open(
        self,
        episode: EpisodeSpec,
        *,
        clock_mode: ClockMode = ClockMode.PAUSED,
    ) -> Observation:
        pass

    @abstractmethod
    async def step(self, action: dict[str, dict[str, float]]) -> Observation:
        pass

    async def advance_clock(self, delta_s: float) -> Observation | None:
        return None

    async def inject_event(self, event: EnvEvent) -> None:
        return None

    async def cancel(self) -> ActionStatus | None:
        return None

    @abstractmethod
    async def close(self) -> None:
        pass

    async def __aenter__(self) -> BenchmarkEnv:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.close()
