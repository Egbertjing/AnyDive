from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypedDict


@dataclass(frozen=True)
class ServerContext:
    config: dict[str, Any]
    log_dir: Path
    gpu_ids: list[int]
    log: Callable[[str], None]


class EnvResult(TypedDict):
    images: list[Any] | None
    state: dict[str, dict[str, float]] | None
    actions: list[Any]
    rewards: list[float]
    done: bool
    executed: int
    outcome: str | None
    instruction: str
