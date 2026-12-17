import asyncio
from dataclasses import dataclass
from time import monotonic

from .android import Frame, changed


@dataclass
class Prediction:
    frame: Frame
    context: dict
    origin: str
    started: float
    task: asyncio.Task | None = None
    sent: bool = False


class Duplex:
    def __init__(self, device, model, guard):
        self.device, self.model, self.guard = device, model, guard
        self.live = set()
        self.warm = None
        self.retired = None
        self.stats = dict(
            requests=0,
            superseded=0,
            overlaps=0,
            prefetched=0,
            promoted=0,
            discarded=0,
            during_action=0,
            voice_hits=0,
        )
        self.slots = asyncio.Semaphore(2)

    async def close(self):
        tasks = list(self.live)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.live.difference_update(tasks)
        self.warm = self.retired = None

    def _finished(self, task):
        self.live.discard(task)
        if not task.cancelled():
            task.exception()

    def _launch(self, frame, context, origin, action=None):
        self.guard()
        if self.stats["requests"] >= 24:
            raise RuntimeError("已达 24 次决策上限，等待新指令")
        self.stats["requests"] += 1
        prediction = Prediction(frame, context, origin, monotonic())
        old, self.retired = self.retired, None

        def sent():
            prediction.sent = True
            if action is not None and not action.done():
                self.stats["during_action"] += 1
            if old and not old.task.done():
                if old.sent:
                    self.stats["overlaps"] += 1
                old.task.cancel()

        async def request():
            try:
                async with self.slots:
                    self.guard()
                    line = await self.model.decide(frame, context, on_sent=sent)
                    return line, round(1000 * (monotonic() - prediction.started))
            finally:
                if old and not old.task.done():
                    old.task.cancel()

        prediction.task = asyncio.create_task(request())
        self.live.add(prediction.task)
        prediction.task.add_done_callback(self._finished)
        return prediction

    def prefetch(self, frame, context, origin, action=None):
        if self.warm or not self.device.online or self.stats["requests"] >= 24:
            return
        self.stats["prefetched"] += 1
        self.warm = self._launch(frame, context, origin, action)

    async def observe_action(self, action, before, context):
        while True:
            await asyncio.sleep(0.03)
            self.guard()
            frame = self.device.frame
            if (
                not self.device.online
                or not frame
                or frame.seq <= before.seq
                or not changed(before, frame)
            ):
                continue
            await asyncio.sleep(0.18)
            self.guard()
            if self.device.online and not changed(frame, self.device.frame):
                self.prefetch(self.device.frame, context, "action", action)
                return

    async def decide(self, frame, context):
        self.guard()
        p, self.warm = self.warm, None
        if p:
            if (
                not self.device.online
                or changed(p.frame, frame)
                or any(
                    p.context.get(k) != v
                    for k, v in context.items()
                    if k != "past_frames"
                )
                or p.task.cancelled()
                or (p.task.done() and p.task.exception())
            ):
                self.stats["discarded"] += 1
                p.task.cancel()
                p = None
        if not p:
            p = self._launch(frame, context, "plan")

        while not p.task.done():
            await asyncio.wait({p.task}, timeout=0.08)
            self.guard()
            if not self.device.online or (
                self.device.frame is not p.frame and changed(p.frame, self.device.frame)
            ):
                self.stats["superseded"] += 1
                if not p.sent or p.task.done():
                    p.task.cancel()
                else:
                    self.retired = p
                return None
        self.guard()
        line, ms = p.task.result()
        if p.origin != "plan":
            self.stats["promoted"] += 1
            if p.origin == "voice":
                self.stats["voice_hits"] += 1
        return p.frame, line, ms
