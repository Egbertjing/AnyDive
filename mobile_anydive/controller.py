import asyncio
from collections import deque
import re
from time import monotonic
from .android import changed, W, H
from .duplex import Duplex


def parse(line, *, manual=False):
    if not isinstance(line, str) or len(line) > 200 or not line.isprintable():
        raise ValueError("指令必须为单行")
    cmd, _, arg = line.partition(" ")
    if cmd in ("ask", "done") and arg and not manual:
        return cmd, arg
    if (
        cmd in ("back", "home", "recents", "enter", "backspace", "select_all")
        and not arg
    ):
        return cmd, None
    if cmd == "wait" and not arg and not manual:
        return cmd, None
    if cmd == "swipe" and arg in ("up", "down", "left", "right"):
        return cmd, arg
    if (
        cmd == "type"
        and 0 < len(arg) <= 160
        and all(not c.isascii() or c.isalnum() or c in " .,!_?@:/#=+&-" for c in arg)
        and not manual
    ):
        return cmd, arg
    if cmd in ("tap", "hold", "swipe") and re.fullmatch(
        r"[0-9]{1,4}( [0-9]{1,4})+", arg
    ):
        v = tuple(map(int, arg.split()))
        if cmd == "swipe" and (len(v) != 5 or not 80 <= v[4] <= 1500):
            raise ValueError("滑动参数无效")
        if cmd != "swipe" and len(v) != 2:
            raise ValueError("点击参数无效")
        for x, y in zip(v[::2], v[1::2]):
            if x >= W or y >= H:
                raise ValueError("坐标越界")
        return cmd, v
    raise ValueError("无法安全执行此动作")


class Controller:
    def __init__(self, device, model, emit, *, duplex=False):
        self.device, self.model, self.emit = device, model, emit
        self.duplex = duplex
        self.pending = None
        self.active = None
        self.rev = 0
        self.job = None
        self.history = deque(maxlen=8)
        self.requests = deque(maxlen=3)

    def guard(self, rev):
        if rev != self.rev:
            raise asyncio.CancelledError

    async def stop(self):
        self.rev += 1
        job, self.job = self.job, None
        pending, self.pending = self.pending, None
        active, self.active = self.active, None
        if job:
            job.cancel()
            await asyncio.gather(job, return_exceptions=True)
        for planner in (pending, active):
            if planner:
                await planner.close()

    def planner(self):
        rev = self.rev
        return Duplex(self.device, self.model, lambda: self.guard(rev))

    def preview_voice(self, text):
        if (
            not self.duplex
            or self.job is not None
            or self.pending
            or not self.device.online
            or not self.device.frame
            or not 0 < len(text) <= 500
        ):
            return
        self.pending = self.planner()
        context = dict(
            previous_requests=list(self.requests),
            current_request=text,
            recent_actions=list(self.history),
            feedback="",
        )
        self.pending.prefetch(self.device.frame, context, "voice")

    async def start(self, text, voice=False):
        interrupted = self.job and not self.job.done()
        if voice and self.pending:
            planner, self.pending = self.pending, None
        else:
            await self.stop()
            planner = self.planner() if self.duplex else None
        if interrupted:
            await self.emit("notice", text="已中断上一条指令")
        self.active = planner
        self.job = asyncio.create_task(self.run(self.rev, text, voice, planner))

    async def manual(self, line):
        await self.stop()
        cmd, arg = parse(line, manual=True)
        if not self.device.online:
            return
        rev = self.rev
        await self.device.act(cmd, arg, None, lambda: self.guard(rev))
        self.history.append("User: " + line)
        await self.emit("status", state="ready", text="已手动接管")

    async def run(self, rev, text, voice, planner):
        try:
            if text.strip().rstrip("。！!").lower() in (
                "停止",
                "停",
                "暂停",
                "停下",
                "stop",
                "cancel",
            ):
                await self.emit("status", state="stop", text="已停止")
                return
            if not 0 < len(text) <= 500:
                raise ValueError("请输入 1 至 500 个字符")
            await self.emit("user", text=text, voice=voice)
            previous = list(self.requests)
            self.requests.append(text)
            feedback = ""
            last_failed = None
            start = monotonic()
            step = 1
            consecutive_changes = 0
            for _ in range(24):
                self.guard(rev)
                await self.emit("status", state="think", text="正在观察屏幕", step=step)
                frame = await self.device.stable()
                past = next(
                    (
                        f
                        for f in reversed(self.device.recent)
                        if f.seq < frame.seq
                        and frame.when - f.when < 2.5
                        and changed(f, frame)
                    ),
                    None,
                )
                context = dict(
                    past_frames=[past] if past else [],
                    previous_requests=previous,
                    current_request=text,
                    recent_actions=list(self.history),
                    feedback=feedback,
                )
                if planner:
                    answer = await planner.decide(frame, context)
                    await self.emit("duplex", **planner.stats)
                    if answer is None:
                        feedback = "The screen changed. Re-evaluate."
                        consecutive_changes += 1
                        if consecutive_changes > 1:
                            await asyncio.sleep(min(0.25 * consecutive_changes, 1))
                        continue
                    consecutive_changes = 0
                    frame, line, ms = answer
                else:
                    t = monotonic()
                    line = await self.model.decide(frame, context)
                    ms = round(1000 * (monotonic() - t))
                self.guard(rev)
                if not self.device.online or changed(frame, self.device.frame):
                    feedback = "The screen changed. Re-evaluate."
                    await self.emit("notice", text="画面已更新，重新判断")
                    continue
                try:
                    cmd, arg = parse(line)
                except ValueError as exc:
                    if feedback:
                        raise
                    feedback = str(exc)
                    continue
                if cmd in ("done", "ask"):
                    if cmd == "done" and last_failed:
                        raise RuntimeError("画面没有变化，无法确认结果")
                    await self.emit(
                        "result",
                        text=arg,
                        ms=ms,
                        state=cmd,
                        total=round(1000 * (monotonic() - start)),
                    )
                    return
                if cmd == "wait":
                    await asyncio.sleep(0.55)
                    continue
                if line == last_failed:
                    raise RuntimeError("界面没有响应，已拦截重复操作")
                if step > 12:
                    raise RuntimeError("已达 12 个动作上限，等待新指令")
                self.guard(rev)
                action = asyncio.create_task(
                    self.device.act(cmd, arg, frame, lambda: self.guard(rev))
                )
                watcher = None
                if planner:
                    predicted = dict(
                        previous_requests=previous,
                        current_request=text,
                        recent_actions=[*self.history, line][-self.history.maxlen :],
                        feedback="",
                    )
                    watcher = asyncio.create_task(
                        planner.observe_action(action, frame, predicted)
                    )
                try:
                    issued = await asyncio.shield(action)
                    if not issued:
                        feedback = "Preflight screen changed. Replan."
                        continue
                    self.guard(rev)
                    self.history.append(line)
                    await self.emit("action", cmd=cmd, value=arg, ms=ms, step=step)
                    step += 1
                    after = await self.device.stable(frame)
                except asyncio.CancelledError:
                    await asyncio.gather(action, return_exceptions=True)
                    raise
                finally:
                    if watcher:
                        watcher.cancel()
                        await asyncio.gather(watcher, return_exceptions=True)
                last_failed = None if changed(frame, after) else line
                feedback = "No observed effect. Do not repeat." if last_failed else ""
            raise RuntimeError("已达 24 次决策上限，等待新指令")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if rev == self.rev:
                print("task error", type(exc).__name__, flush=True)
                message = (
                    str(exc)
                    if type(exc) in (ValueError, RuntimeError)
                    else "设备或模型连接异常，请重试"
                )
                await self.emit("status", state="error", text=message[:160])
        finally:
            if planner:
                await planner.close()
                if self.active is planner:
                    self.active = None
