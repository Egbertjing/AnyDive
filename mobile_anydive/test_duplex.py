import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiohttp import web
from aiohttp.test_utils import TestServer

from . import model
from .controller import Controller
from .live import Live
from .test_mobile import Device, screen


class TestDuplex(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.device = Device()
        self.emit = AsyncMock()
        self.reply = AsyncMock()
        self.ctl = Controller(
            self.device, SimpleNamespace(decide=self.reply), self.emit, duplex=True
        )
        self.addAsyncCleanup(self.ctl.stop)

    async def test_real_sse_second_body_written_while_old_response_open(self):
        first = asyncio.Event()
        release = asyncio.Event()
        requests = []

        async def respond(request):
            body = await request.json()
            requests.append(body["input"][0]["content"][-2]["text"])
            if len(requests) == 1:
                first.set()
                await release.wait()
                line = "tap 1 1"
            else:
                line = "done 新画面"
            events = [
                dict(type="response.output_text.delta", delta=line),
                dict(type="response.completed", response=dict(status="completed")),
            ]
            return web.Response(
                text="".join("data: " + json.dumps(e) + "\n\n" for e in events),
                content_type="text/event-stream",
            )

        app = web.Application()
        app.router.add_post("/v1/responses", respond)
        async with TestServer(app) as server:
            client = model.OpenAI("local-test")
            client.proxy = None
            self.ctl.model = client
            try:
                with patch.object(model, "BASE", str(server.make_url("/v1"))):
                    await self.ctl.start("读出当前画面")
                    planner = self.ctl.active
                    await asyncio.wait_for(first.wait(), 2)
                    self.device.frame = screen(2)
                    await asyncio.wait_for(self.ctl.job, 2)
                    self.assertEqual(
                        requests,
                        ["Frame 1 / 0ms before latest", "Frame 2 / 0ms before latest"],
                    )
                    self.assertEqual(planner.stats["overlaps"], 1)
                    self.assertEqual(planner.stats["superseded"], 1)
                    self.assertFalse(planner.live)
                    self.assertFalse(self.device.commands)
                    self.assertTrue(
                        any(
                            c.kwargs.get("text") == "新画面"
                            for c in self.emit.await_args_list
                        )
                    )
            finally:
                release.set()
                await self.ctl.stop()
                await client.http.close()

    async def _check_prefetch(self, drift):
        prefetched = asyncio.Event()
        receipt = asyncio.Event()
        act = self.device.act

        async def delayed(*args):
            await act(*args)
            await receipt.wait()
            return True

        async def decide(frame, context, *, on_sent):
            on_sent()
            if frame.seq == 1:
                return "swipe up"
            if frame.seq == 2:
                prefetched.set()
                return "tap 10 20" if drift else "done 已打开"
            return "done 当前页面"

        self.device.act = delayed
        self.reply.side_effect = decide
        await self.ctl.start("打开抽屉")
        planner = self.ctl.active
        try:
            await asyncio.wait_for(prefetched.wait(), 2)
            self.assertEqual(self.device.commands, [("swipe", "up")])
            self.assertFalse(self.ctl.job.done())
            self.assertFalse(
                any(c.args[0] == "result" for c in self.emit.await_args_list)
            )
            if drift:
                self.device.frame = screen(3)
                self.device.frame.image.paste("gray", (0, 0, 432, 960))
        finally:
            receipt.set()
        await asyncio.wait_for(self.ctl.job, 2)
        self.assertEqual(self.device.commands, [("swipe", "up")])
        self.assertEqual(planner.stats["during_action"], 1)
        self.assertEqual(planner.stats["promoted"], int(not drift))
        self.assertEqual(planner.stats["discarded"], int(drift))
        self.assertEqual(planner.stats["requests"], 3 if drift else 2)
        self.assertTrue(any(c.args[0] == "result" for c in self.emit.await_args_list))

    async def test_prefetch_waits_for_receipt(self):
        await self._check_prefetch(False)

    async def test_prefetch_invalidated_by_new_pixels(self):
        await self._check_prefetch(True)

    async def _preview(self, live, task):
        for event in (
            dict(type="input_audio_buffer.speech_started", item_id="a"),
            dict(type="input_audio_buffer.speech_stopped", item_id="a"),
            dict(type="response.created", response=dict(id="r")),
            dict(
                type="conversation.item.input_audio_transcription.completed",
                item_id="a",
                transcript=task + "。",
            ),
        ):
            await live.handle(event)
        self.assertIsNone(self.ctl.pending)
        await live.handle(
            dict(type="response.output_text.done", response_id="r", text="TASK " + task)
        )
        await asyncio.sleep(0)
        self.assertIsNotNone(self.ctl.pending)
        self.assertFalse(self.device.commands)
        self.assertIsNone(self.ctl.job)
        return self.ctl.pending

    @staticmethod
    def _response(line):
        return dict(
            type="response.done",
            response=dict(
                id="r",
                status="completed",
                output=[dict(content=[dict(type="output_text", text=line)])],
            ),
        )

    async def test_preview_needs_confirmed_task(self):
        live = Live(self.ctl)
        self.reply.side_effect = ["home", "done 已到桌面"]
        planner = await self._preview(live, "回到桌面")
        await live.handle(self._response("TASK 回到桌面"))
        await self.ctl.job
        self.assertEqual(self.device.commands, [("home", None)])
        self.assertEqual(planner.stats["voice_hits"], 1)
        self.assertEqual(self.reply.await_count, 2)

    async def test_changed_intent_cannot_dispatch_preview_action(self):
        live = Live(self.ctl)
        self.reply.side_effect = ["home", "done 已读取"]
        planner = await self._preview(live, "原文保留句号")
        await live.handle(self._response("TASK 原文保留句号。"))
        await self.ctl.job
        self.assertFalse(self.device.commands)
        self.assertEqual(planner.stats["discarded"], 1)
        self.assertEqual(
            self.reply.await_args.args[1]["current_request"], "原文保留句号。"
        )

    async def test_stop_discards_unconfirmed_request(self):
        live = Live(self.ctl)
        self.reply.return_value = "tap 10 10"
        planner = await self._preview(live, "点击")
        await live.handle(self._response("STOP"))
        self.assertIsNone(self.ctl.pending)
        self.assertFalse(planner.live)
        self.assertFalse(self.device.commands)

    async def test_typed_instruction_supersedes_old_voice_response(self):
        live = Live(self.ctl)
        self.reply.side_effect = ["tap 10 10", "done 已读取"]
        planner = await self._preview(live, "点击")
        await live.typed("只读")
        await live.handle(self._response("TASK 点击"))
        await self.ctl.job
        self.assertFalse(self.device.commands)
        self.assertFalse(planner.live)
        self.assertEqual(list(self.ctl.requests), ["只读"])

    async def test_interruption_cancels_both_streams(self):
        started = [asyncio.Event(), asyncio.Event()]
        cancelled = []

        async def decide(frame, context, *, on_sent):
            if frame.seq == 1:
                on_sent()
            started[frame.seq - 1].set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.append(frame.seq)

        self.reply.side_effect = decide
        await self.ctl.start("点击")
        planner = self.ctl.active
        await asyncio.wait_for(started[0].wait(), 2)
        self.device.frame = screen(2)
        await asyncio.wait_for(started[1].wait(), 2)
        await Live(self.ctl).handle(
            dict(type="input_audio_buffer.speech_started", item_id="b")
        )
        self.assertCountEqual(cancelled, [1, 2])
        self.assertFalse(self.device.commands)
        self.assertFalse(planner.live)
        self.assertIsNone(self.ctl.job)

    async def test_stop_waits_for_submitted_action_and_discards_next_step(self):
        receipt = asyncio.Event()
        seen = asyncio.Event()
        act = self.device.act

        async def delayed(*args):
            await act(*args)
            await receipt.wait()
            return True

        async def decide(frame, context, *, on_sent):
            on_sent()
            if frame.seq == 1:
                return "swipe up"
            seen.set()
            return "tap 10 10"

        self.device.act = delayed
        self.reply.side_effect = decide
        await self.ctl.start("打开应用")
        planner = self.ctl.active
        try:
            await asyncio.wait_for(seen.wait(), 2)
            stop = asyncio.create_task(self.ctl.stop())
            await asyncio.sleep(0)
            self.assertFalse(stop.done())
        finally:
            receipt.set()
        await asyncio.wait_for(stop, 2)
        self.assertEqual(self.device.commands, [("swipe", "up")])
        self.assertFalse(planner.live)
        self.assertIsNone(planner.warm)

    async def test_request_budget_includes_discarded_prefetch(self):
        self.reply.return_value = "done ok"
        planner = self.ctl.planner()
        try:
            planner.prefetch(self.device.frame, dict(current_request="old"), "voice")
            await asyncio.sleep(0)
            for _ in range(23):
                await planner.decide(self.device.frame, dict(current_request="new"))
            planner.prefetch(self.device.frame, {}, "action")
            with self.assertRaisesRegex(RuntimeError, "24"):
                await planner.decide(self.device.frame, {})
            self.assertEqual(self.reply.await_count, 24)
            self.assertEqual(planner.stats["discarded"], 1)
        finally:
            await planner.close()
