"""Zero-privilege sidecar MP4 recorder for the live RUA browser console (`/frames`).

Connects as a read-only viewer to `ws://127.0.0.1:<port>/frames` while an operator
interacts with the robot in the browser, encoding a smooth H.264 `.mp4` via PyAV.
"""
from __future__ import annotations

import argparse
import asyncio
import time
from fractions import Fraction
from io import BytesIO
from pathlib import Path

import aiohttp
import av
from PIL import Image


async def record_live_stream(
    output: Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8772,
    seconds: float = 300.0,
    fps: int = 25,
    sample_hz: float = 2.5,
) -> tuple[int, float]:
    url = f"http://{host}:{port}"
    output.parent.mkdir(parents=True, exist_ok=True)
    stop_flag = output.with_suffix(".stop")

    container = av.open(str(output), mode="w")
    stream: av.VideoStream | None = None
    written_slots = 0
    out_pts = 0
    repeats_per_slot = max(1, int(round(fps / max(0.5, sample_hz))))

    def _encode_pil(img: Image.Image, count: int) -> None:
        nonlocal stream, out_pts
        w, h = img.size
        ew, eh = w - (w % 2), h - (h % 2)
        if (ew, eh) != (w, h):
            img = img.crop((0, 0, ew, eh))
        if stream is None:
            stream = container.add_stream("libx264", rate=fps)
            stream.width = ew
            stream.height = eh
            stream.pix_fmt = "yuv420p"
            stream.time_base = Fraction(1, fps)
            stream.options = {"preset": "veryfast", "crf": "18"}
        frame = av.VideoFrame.from_image(img)
        for _ in range(count):
            frame.pts = out_pts
            out_pts += 1
            for packet in stream.encode(frame):
                container.mux(packet)

    started = time.monotonic()
    previous_img: Image.Image | None = None
    try:
        async with aiohttp.ClientSession() as client:
            async with client.ws_connect(f"{url}/frames", origin=url) as ws:
                while (time.monotonic() - started) < seconds and not stop_flag.exists():
                    try:
                        msg = await ws.receive(timeout=8.0)
                    except asyncio.TimeoutError:
                        continue
                    if msg.type != aiohttp.WSMsgType.BINARY:
                        break
                    await ws.send_str("next")
                    with Image.open(BytesIO(msg.data)) as decoded:
                        cur_img = decoded.convert("RGB")

                    slot = int(round((time.monotonic() - started) * sample_hz))
                    while written_slots < slot and previous_img is not None:
                        _encode_pil(previous_img, repeats_per_slot)
                        written_slots += 1
                    if written_slots <= slot:
                        _encode_pil(cur_img, repeats_per_slot)
                        written_slots += 1
                    previous_img = cur_img
    finally:
        if stream is not None:
            for packet in stream.encode():
                container.mux(packet)
        container.close()

    duration_s = out_pts / float(fps)
    return out_pts, duration_s


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path, help="Destination .mp4 path (create <output>.stop to finish early).")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8772)
    p.add_argument("--seconds", type=float, default=300.0)
    p.add_argument("--fps", type=int, default=25)
    p.add_argument("--sample-hz", type=float, default=2.5)
    args = p.parse_args(argv)
    frames, dur = asyncio.run(
        record_live_stream(
            args.output,
            host=args.host,
            port=args.port,
            seconds=args.seconds,
            fps=args.fps,
            sample_hz=args.sample_hz,
        )
    )
    print(f"Recorded {frames} video frames ({dur:.2f}s) -> {args.output}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
