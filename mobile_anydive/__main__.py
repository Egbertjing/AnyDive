"""Run from the repository root with python -m mobile_anydive."""

import argparse
import asyncio
import json
import os
from pathlib import Path
from aiohttp import web
from .android import Android
from .live import Live
from .models import Models
from .controller import Controller
from .model import OpenAI, read_key

WEB = Path(__file__).parent / "web"
STATE = WEB.parents[2] / "mobile_state"


def allowed(request):
    return request.url.host in {"127.0.0.1", "localhost", "::1"} and (
        request.headers.get("Origin") == f"{request.scheme}://{request.host}"
    )


async def images(device, ws):
    seq = 0
    online = None
    while True:
        if device.online != online:
            online = device.online
            await ws.send_json(dict(kind="video", online=online))
        f = device.frame
        if f and f.seq != seq:
            seq = f.seq
            await ws.send_bytes(f.jpeg)
        try:
            await asyncio.wait_for(device.update.wait(), 0.75)
        except asyncio.TimeoutError:
            pass


def application(args):
    device = Android(args.state, args.host, args.ssh_port, args.known_hosts)
    app = web.Application()
    clients = asyncio.Lock()
    options = Models.options()
    defaults = Models.select(options, {})

    async def setup(app):
        model = OpenAI(read_key(args.key_file), defaults)
        app[MODEL_KEY] = model
        try:
            await device.connect()
            print("Connected", device.width, device.height, flush=True)
            yield
        finally:
            await model.http.close()
            await device.close()

    app.cleanup_ctx.append(setup)

    async def live(request):
        if not allowed(request):
            raise web.HTTPForbidden()
        if clients.locked():
            raise web.HTTPConflict(text="another session is active")
        async with clients:
            ws = web.WebSocketResponse(heartbeat=18, max_msg_size=32768)
            await ws.prepare(request)

            async def emit(kind, **kw):
                await ws.send_json(dict(kind=kind, **kw))

            request.app[MODEL_KEY].models = defaults
            await emit("hello", model=defaults.vision, realtime=defaults.realtime,
                       models=options, supports_duplex=True)
            ctl = Controller(device, request.app[MODEL_KEY], emit)
            session = Live(ctl)
            tasks = [
                asyncio.create_task(fn())
                for fn in (device.video, lambda: images(device, ws))
            ]
            try:
                async for m in ws:
                    if m.type == web.WSMsgType.BINARY:
                        session.push(m.data)
                        continue
                    if m.type != web.WSMsgType.TEXT:
                        break
                    data = json.loads(m.data)
                    kind = data.get("kind")
                    if kind == "models":
                        chosen = Models.select(options, data.get("models"))
                        await session.close()
                        await ctl.stop()
                        ctl.model.models = chosen
                        await emit("status", state="ready", text="已更新模型，准备就绪")
                    elif kind in ("stop", "reset"):
                        await session.close()
                        await ctl.stop()
                        if kind == "reset":
                            ctl.history.clear()
                            ctl.requests.clear()
                            await emit("status", state="ready", text="准备就绪")
                        else:
                            await emit("status", state="stop", text="已停止")
                    elif kind == "voice":
                        ctl.duplex = data.get("duplex") is True
                        await session.start()
                    elif kind == "manual":
                        await session.close()
                        await ctl.manual(data.get("line"))
                    elif kind == "task" and isinstance(data.get("text"), str):
                        if not ctl.duplex or data.get("duplex") is not True:
                            await session.close()
                        ctl.duplex = data.get("duplex") is True
                        await session.typed(data["text"].strip())
            except (ValueError, asyncio.QueueFull, ConnectionError):
                await ws.close()
            finally:
                await session.close()
                await ctl.stop()
                for t in tasks:
                    t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                device.online = False
                device.frame = None
                device.recent.clear()
            return ws

    async def static(request):
        name = request.match_info.get("name") or "index.html"
        if name not in ("index.html", "app.js", "style.css", "pcm.js"):
            raise web.HTTPNotFound()
        return web.FileResponse(
            WEB / name,
            headers={
                "Cache-Control": "no-store",
                "Content-Security-Policy": "default-src 'self'; img-src 'self' blob:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'",
                "Referrer-Policy": "no-referrer",
            },
        )

    app.router.add_get("/ws", live)
    app.router.add_get("/", static)
    app.router.add_get("/{name}", static)
    return app


MODEL_KEY = web.AppKey("model", OpenAI)
if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--state", type=Path, default=os.getenv("ANYDIVE_STATE", STATE))
    cli.add_argument("--key-file", default=os.getenv("ANYDIVE_KEY_FILE"))
    cli.add_argument("--host", default=os.getenv("ANYDIVE_HOST"))
    cli.add_argument("--ssh-port", type=int, default=os.getenv("ANYDIVE_PORT", "22"))
    cli.add_argument(
        "--known-hosts",
        default=os.getenv("ANYDIVE_KNOWN_HOSTS", str(Path.home() / ".ssh/known_hosts")),
    )
    cli.add_argument("--port", type=int, default=8765)
    args = cli.parse_args()
    if not args.host or args.host.startswith("-"):
        cli.error("请设置 ANYDIVE_HOST 或提供 --host")
    if not 1 <= args.ssh_port <= 65535:
        cli.error("SSH 端口无效")
    if (
        "ANYDIVE_KNOWN_HOSTS" not in os.environ
        and args.known_hosts == str(Path.home() / ".ssh/known_hosts")
        and (args.state / "known_hosts").exists()
    ):
        args.known_hosts = args.state / "known_hosts"
    if not (args.state / "guest/ready.json").exists():
        cli.error("请先启动 UML 并等待 ready.json")
    web.run_app(
        application(args),
        host="127.0.0.1",
        port=args.port,
        access_log=None,
        shutdown_timeout=3,
    )
