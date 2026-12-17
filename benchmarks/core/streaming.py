from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from benchmarks.core.env import BenchmarkEnv
from benchmarks.core.schema import (
    ActionStatus,
    CameraFrame,
    ClockMode,
    EnvEvent,
    EpisodeSpec,
)


@dataclass
class VideoFramePacket:
    seq: int
    t_sim: float
    t_wall: float
    frames: list[CameraFrame]
    state: dict[str, dict[str, float]] | None
    instruction: str
    action_id: str | None = None
    action_phase: str = "idle"
    diff_score: float = 0.0
    done: bool = False
    reward: float = 0.0
    executed_steps_delta: int = 0
    total_steps: int = 0
    env_end_reason: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def is_success(self) -> bool:
        return bool(self.done) and self.reward > 0.0


class FrameRingBuffer:
    def __init__(self, maxlen: int = 32) -> None:
        if maxlen < 1:
            raise ValueError("maxlen must be >= 1")
        self._buf: deque[VideoFramePacket] = deque(maxlen=maxlen)
        self.total_received = 0
        self.total_dropped = 0

    def push(self, pkt: VideoFramePacket) -> None:
        if len(self._buf) == self._buf.maxlen:
            self.total_dropped += 1
        self._buf.append(pkt)
        self.total_received += 1

    @property
    def latest(self) -> VideoFramePacket | None:
        return self._buf[-1] if self._buf else None

    def recent(self, n: int) -> list[VideoFramePacket]:
        if n <= 0:
            return []
        return list(self._buf)[-n:]

    def __len__(self) -> int:
        return len(self._buf)


def compute_frame_diff(prev_frames: list[CameraFrame] | None, curr_frames: list[CameraFrame] | None) -> float:
    if not prev_frames or not curr_frames or len(prev_frames) != len(curr_frames):
        return 1.0

    diffs: list[float] = []
    for pf, cf in zip(prev_frames, curr_frames):
        p_sig = _thumbnail_signature(pf)
        c_sig = _thumbnail_signature(cf)
        if p_sig is None or c_sig is None or len(p_sig) != len(c_sig) or not p_sig:
            diffs.append(1.0)
            continue
        mad = sum(abs(a - b) for a, b in zip(p_sig, c_sig)) / (len(p_sig) * 255.0)
        diffs.append(min(1.0, max(0.0, mad)))
    return max(diffs) if diffs else 0.0


def _thumbnail_signature(frame: CameraFrame) -> bytes | None:
    cached = getattr(frame, "_thumb_sig", None)
    if cached is not None:
        return cached
    img = frame.image
    if img is None:
        if frame.png_base64:
            raw = frame.png_base64.encode("ascii")
            step = max(1, len(raw) // 256)
            sig = raw[::step][:256]
            setattr(frame, "_thumb_sig", sig)
            return sig
        return None
    if hasattr(img, "resize") and hasattr(img, "tobytes"):
        small = img.resize((16, 16))
        sig = small.tobytes()
        setattr(frame, "_thumb_sig", sig)
        return sig
    if isinstance(img, (bytes, bytearray)):
        step = max(1, len(img) // 256)
        sig = bytes(img[::step][:256])
        setattr(frame, "_thumb_sig", sig)
        return sig
    return None


class AdaptiveFrameGate:
    def __init__(
        self,
        *,
        motion_threshold: float = 0.012,
        interrupt_threshold: float = 0.06,
        heartbeat_s: float = 1.5,
    ) -> None:
        self.motion_threshold = motion_threshold
        self.interrupt_threshold = interrupt_threshold
        self.heartbeat_s = heartbeat_s
        self._last_admitted_frames: list[CameraFrame] | None = None
        self._last_admitted_t_sim: float = -1e9
        self.admitted_count = 0
        self.skipped_count = 0

    def evaluate(self, pkt: VideoFramePacket) -> tuple[bool, bool, float]:
        diff = compute_frame_diff(self._last_admitted_frames, pkt.frames)
        pkt.diff_score = diff

        force_admit = (
            self._last_admitted_frames is None
            or pkt.done
            or pkt.action_phase in ("reached", "stopped", "preempted", "done")
            or (pkt.t_sim - self._last_admitted_t_sim) >= self.heartbeat_s
        )
        admit = force_admit or diff >= self.motion_threshold
        should_interrupt = (
            self._last_admitted_frames is not None
            and not pkt.done
            and diff >= self.interrupt_threshold
        )

        if admit:
            self._last_admitted_frames = pkt.frames
            self._last_admitted_t_sim = pkt.t_sim
            self.admitted_count += 1
        else:
            self.skipped_count += 1
        return admit, should_interrupt, diff


class StreamingBenchmarkEnv(BenchmarkEnv, ABC):
    @abstractmethod
    async def start_stream(
        self,
        episode: EpisodeSpec,
        *,
        stream_hz: float = 5.0,
        clock_mode: ClockMode = ClockMode.WALLCLOCK,
    ) -> VideoFramePacket:
        pass

    @abstractmethod
    async def submit_action(
        self,
        action: dict[str, dict[str, float]],
        *,
        action_id: str | None = None,
        preempt: bool = True,
    ) -> ActionStatus:
        pass

    @abstractmethod
    async def preempt_action(self) -> ActionStatus:
        pass

    @abstractmethod
    async def tick_frame(self) -> VideoFramePacket:
        pass

    async def stream_frames(
        self,
        *,
        stop_event: asyncio.Event,
        realtime_pacing: bool = False,
        stream_hz: float = 5.0,
    ) -> AsyncIterator[VideoFramePacket]:
        period = 1.0 / max(0.1, stream_hz)
        while not stop_event.is_set():
            t0 = asyncio.get_running_loop().time()
            pkt = await self.tick_frame()
            yield pkt
            if pkt.done:
                break
            if realtime_pacing:
                rem = period - (asyncio.get_running_loop().time() - t0)
                if rem > 0:
                    await asyncio.sleep(rem)


class LiveDuplexTransport(ABC):
    @property
    @abstractmethod
    def model_name(self) -> str: ...

    @abstractmethod
    async def connect(self, *, system_prompt: str) -> None: ...

    @abstractmethod
    async def push_video_frame(self, packet: VideoFramePacket) -> None: ...

    @abstractmethod
    async def push_event(self, event: EnvEvent) -> None: ...

    @abstractmethod
    def receive_actions(self) -> AsyncIterator[dict[str, Any]]: ...

    @abstractmethod
    async def close(self) -> None: ...
