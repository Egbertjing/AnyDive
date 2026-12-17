import asyncio
import os
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer
from .__main__ import application, MODEL_KEY
from .live import session_update
from .models import Models


class ModelTests(TestCase):
    @patch.dict(os.environ, {"ANYDIVE_VISION_MODELS": "first,second"}, clear=True)
    def test_selection(self):
        options = Models.options()
        self.assertEqual(Models.select(options, {}).vision, "first")
        self.assertEqual(Models.select(options, {"vision": "second"}).vision, "second")
        for invalid in (None, {"vision": "third"}, {"url": "other"}, {"vision": []}):
            with self.assertRaises(ValueError):
                Models.select(options, invalid)

    @patch.dict(os.environ, {"ANYDIVE_REALTIME_MODELS": "x&query=other"})
    def test_reject_query(self):
        with self.assertRaises(ValueError):
            Models.options()

    def test_transcription(self):
        session = session_update(Models(transcription="alternate"))["session"]
        self.assertEqual(session["audio"]["input"]["transcription"]["model"], "alternate")
        self.assertEqual(session["audio"]["input"]["format"]["rate"], 24000)


class ConnectionTests(IsolatedAsyncioTestCase):
    @patch.dict(os.environ, {"ANYDIVE_VISION_MODELS": "a,b"}, clear=True)
    async def test_reconnect_resets_models(self):
        args = SimpleNamespace(state=None, host="", ssh_port=22, known_hosts=None, key_file=None)
        with patch("mobile_anydive.__main__.Android") as android, \
                patch("mobile_anydive.__main__.read_key", return_value="fake"):
            device = android.return_value
            device.connect = device.video = device.close = AsyncMock()
            device.online, device.frame = False, None
            device.width, device.height = 1080, 2400
            device.update = asyncio.Event()
            app = application(args)
            async with TestClient(TestServer(app)) as client:
                headers = {"Origin": str(client.make_url("/")).rstrip("/")}
                async with client.ws_connect("/ws", headers=headers) as ws:
                    hello = await ws.receive_json()
                    self.assertEqual(hello["models"]["vision"], ["a", "b"])
                    self.assertNotIn("fake", str(hello))
                    await ws.send_json({"kind": "models", "models": {"vision": "b"}})
                    async with asyncio.timeout(3):
                        while (await ws.receive_json())["kind"] != "status":
                            pass
                    self.assertEqual(app[MODEL_KEY].models.vision, "b")
                async with client.ws_connect("/ws", headers=headers) as ws:
                    self.assertEqual((await ws.receive_json())["model"], "a")
                    self.assertEqual(app[MODEL_KEY].models.vision, "a")
