from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from benchmarks.core.env import BenchmarkEnv
from benchmarks.core.schema import EnvSpec
from benchmarks.core.streaming import StreamingBenchmarkEnv
from benchmarks.envs.libero.env import LIBERO_CONFIGS_DIR, LIBERO_SPEC, LiberoBenchmarkEnv
from benchmarks.envs.libero.streaming_env import StatefulStreamingLiberoEnv
from benchmarks.envs.robodojo.env import (
    ROBODOJO_CONFIGS_DIR,
    ROBODOJO_SPEC,
    RoboDojoBenchmarkEnv,
)
from benchmarks.envs.robodojo.streaming_env import StreamingRoboDojoEnv


@dataclass(frozen=True)
class BenchmarkRegistration:
    spec: EnvSpec
    factory: Callable[..., BenchmarkEnv]
    default_backend: str
    configs_dir: Path
    splits: dict[str, Path]


BENCHMARK_REGISTRY: dict[str, BenchmarkRegistration] = {
    "libero": BenchmarkRegistration(
        spec=LIBERO_SPEC,
        factory=LiberoBenchmarkEnv,
        default_backend="local",
        configs_dir=LIBERO_CONFIGS_DIR,
        splits={
            "all": LIBERO_CONFIGS_DIR / "libero_all.json",
            "goal_val": LIBERO_CONFIGS_DIR / "libero_goal_val.json",
            "smoke": LIBERO_CONFIGS_DIR / "libero_smoke.json",
        },
    ),
    "robodojo": BenchmarkRegistration(
        spec=ROBODOJO_SPEC,
        factory=RoboDojoBenchmarkEnv,
        default_backend="ray",
        configs_dir=ROBODOJO_CONFIGS_DIR,
        splits={
            "all": ROBODOJO_CONFIGS_DIR / "pickup_align_all.json",
            "smoke": ROBODOJO_CONFIGS_DIR / "robodojo_smoke.json",
        },
    ),
}


def get_benchmark(name: str) -> BenchmarkRegistration:
    if name not in BENCHMARK_REGISTRY:
        raise KeyError(
            f"Unknown benchmark {name!r}; registered: {sorted(BENCHMARK_REGISTRY)}"
        )
    return BENCHMARK_REGISTRY[name]


def create_env(name: str, **kwargs: Any) -> BenchmarkEnv:
    reg = get_benchmark(name)
    kwargs.setdefault("backend", reg.default_backend)
    return reg.factory(**kwargs)


def create_streaming_env(name: str, **kwargs: Any) -> StreamingBenchmarkEnv:
    if name == "libero":
        return StatefulStreamingLiberoEnv(
            work_dir=kwargs.get("work_dir"),
            log_dir=kwargs.get("log_dir"),
            frame_size=int(kwargs.get("frame_size", 512)),
            max_steps_override=kwargs.get("max_steps_override"),
            continuous_session=bool(kwargs.get("continuous_session", False)),
        )
    if name == "robodojo":
        return StreamingRoboDojoEnv(
            backend=kwargs.get("backend") or "ray",
            work_dir=kwargs.get("work_dir"),
            ray_address=kwargs.get("ray_address"),
            bridge_url=kwargs.get("bridge_url"),
            log_dir=kwargs.get("log_dir"),
            step_physx_when_idle=bool(kwargs.get("step_physx_when_idle", False)),
        )
    raise KeyError(f"No streaming env registered for benchmark {name!r}")


def resolve_split_path(name: str, split: str) -> Path:
    reg = get_benchmark(name)
    if split in reg.splits:
        return reg.splits[split]
    candidate = Path(split)
    if candidate.exists():
        return candidate
    raise FileNotFoundError(
        f"Unknown split {split!r} for benchmark {name!r}; built-in splits: {sorted(reg.splits)}"
    )


__all__ = [
    "BENCHMARK_REGISTRY",
    "BenchmarkRegistration",
    "create_env",
    "get_benchmark",
    "resolve_split_path",
]
