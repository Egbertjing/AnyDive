from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Sequence

from PIL import Image, ImageDraw, ImageFont

from benchmarks.core.schema import CameraFrame

_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/System/Library/Fonts/SFNSMono.ttf",
)


def _load_badge_font(size_px: int) -> ImageFont.ImageFont:
    for path in _FONT_CANDIDATES:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size_px)
            except OSError:
                continue
    return ImageFont.load_default()


def _to_pil_rgb(frame: CameraFrame) -> Image.Image:
    raw = frame.image
    if isinstance(raw, Image.Image):
        return raw.convert("RGB")
    if isinstance(raw, (bytes, bytearray)):
        with Image.open(BytesIO(raw)) as im:
            return im.convert("RGB")
    return Image.fromarray(raw).convert("RGB")


def _draw_badge(draw: ImageDraw.ImageDraw, x_right: int, y_top: int, label: str, font: ImageFont.ImageFont) -> None:
    try:
        a, b, c, d = draw.textbbox((x_right, y_top), label, font=font, anchor="rt")
        draw.rounded_rectangle(
            (a - 11, b - 7, c + 11, d + 7),
            radius=7,
            fill="#0c1626",
            outline="#98b9d4",
            width=2,
        )
        draw.text((x_right, y_top), label, font=font, anchor="rt", fill="white")
    except ValueError:
        tw = max(48, len(label) * 7)
        draw.rectangle((x_right - tw - 16, y_top - 4, x_right + 4, y_top + 18), fill="#0c1626", outline="#98b9d4")
        draw.text((x_right - tw - 8, y_top), label, font=font, fill="white")


def _center_zoom(img: Image.Image, zoom: float = 1.85, y_bias: float = 0.08) -> Image.Image:
    w, h = img.size
    cw = max(16, int(round(w / zoom)))
    ch = max(16, int(round(h / zoom)))
    cx = w // 2
    cy = min(h - ch // 2, max(ch // 2, int(round(h * (0.5 + y_bias)))))
    left = max(0, min(w - cw, cx - cw // 2))
    top = max(0, min(h - ch, cy - ch // 2))
    return img.crop((left, top, left + cw, top + ch)).resize((w, h), Image.Resampling.BILINEAR)


def compose_live_grid_jpeg(
    benchmark: str,
    frames: Sequence[CameraFrame],
    *,
    quality: int = 86,
) -> bytes:
    if not frames:
        placeholder = Image.new("RGB", (1024, 512), color=(16, 18, 32))
        buf = BytesIO()
        placeholder.save(buf, format="JPEG", quality=quality)
        return buf.getvalue()

    by_name = {f.name: _to_pil_rgb(f) for f in frames}
    first = next(iter(by_name.values()))
    w, h = first.size
    font = _load_badge_font(max(15, w // 32))

    if benchmark == "robodojo":
        head = by_name.get("head", first)
        if head.size != (w, h):
            head = head.resize((w, h), Image.Resampling.BILINEAR)
        focus = _center_zoom(head, zoom=1.85, y_bias=0.08)
        lw = by_name.get("left_wrist", head)
        rw = by_name.get("right_wrist", head)
        if lw.size != (w, h):
            lw = lw.resize((w, h), Image.Resampling.BILINEAR)
        if rw.size != (w, h):
            rw = rw.resize((w, h), Image.Resampling.BILINEAR)

        canvas = Image.new("RGB", (2 * w, 2 * h))
        tiles = [
            (0, 0, head, "WORKSPACE"),
            (w, 0, focus, "TABLE FOCUS"),
            (0, h, lw, "LEFT WRIST"),
            (w, h, rw, "RIGHT WRIST"),
        ]
        draw = ImageDraw.Draw(canvas)
        for ox, oy, tile_im, label in tiles:
            canvas.paste(tile_im, (ox, oy))
            _draw_badge(draw, ox + w - 20, oy + 16, label, font)
        draw.line((w, 0, w, 2 * h), fill="#63798d", width=3)
        draw.line((0, h, 2 * w, h), fill="#63798d", width=3)
    else:
        workspace = by_name.get("agentview", first)
        wrist = by_name.get("wrist", workspace)
        if workspace.size != (w, h):
            workspace = workspace.resize((w, h), Image.Resampling.BILINEAR)
        if wrist.size != (w, h):
            wrist = wrist.resize((w, h), Image.Resampling.BILINEAR)

        canvas = Image.new("RGB", (2 * w, h))
        draw = ImageDraw.Draw(canvas)
        canvas.paste(workspace, (0, 0))
        canvas.paste(wrist, (w, 0))
        _draw_badge(draw, w - 18, 16, "WORKSPACE", font)
        _draw_badge(draw, 2 * w - 18, 16, "WRIST", font)
        draw.line((w, 0, w, h), fill="#63798d", width=3)

    out = BytesIO()
    canvas.save(out, format="JPEG", quality=quality)
    return out.getvalue()
