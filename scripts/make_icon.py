"""Render the Local Job Agent icon (PNG + multi-size ICO) with stdlib only.

The artwork is drawn with signed-distance shapes at 4x supersampling, then
box-filtered down to icon sizes. Re-run after tweaking the geometry:

    .venv\\Scripts\\python.exe scripts\\make_icon.py
"""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[1] / "dashboard" / "assets"
MASTER = 1024
SCALE = MASTER / 256

BG_TOP = (16, 82, 60)
BG_BOTTOM = (7, 40, 29)
WHITE = (255, 255, 255)
MINT = (94, 231, 166)
DARK = (7, 40, 29)


def _sd_round_rect(px, py, cx, cy, hw, hh, radius):
    qx = abs(px - cx) - hw + radius
    qy = abs(py - cy) - hh + radius
    outside = math.hypot(max(qx, 0.0), max(qy, 0.0))
    inside = min(max(qx, qy), 0.0)
    return outside + inside - radius


def _sd_circle(px, py, cx, cy, radius):
    return math.hypot(px - cx, py - cy) - radius


def _sd_segment(px, py, ax, ay, bx, by, radius):
    pax, pay = px - ax, py - ay
    bax, bay = bx - ax, by - ay
    denom = bax * bax + bay * bay
    t = 0.0 if denom == 0 else max(0.0, min(1.0, (pax * bax + pay * bay) / denom))
    return math.hypot(pax - bax * t, pay - bay * t) - radius


def _mix(a, b, t):
    return (
        a[0] + (b[0] - a[0]) * t,
        a[1] + (b[1] - a[1]) * t,
        a[2] + (b[2] - a[2]) * t,
    )


def _shade(px, py):
    """RGBA colour at one supersampled point (coordinates in master pixels)."""
    x = px / SCALE
    y = py / SCALE

    # Rounded-square app tile.
    if _sd_round_rect(x, y, 128, 128, 120, 120, 54) > 0:
        return None

    color = _mix(BG_TOP, BG_BOTTOM, min(1.0, max(0.0, (y - 8) / 240)))

    # Briefcase handle (arch), body, handle cut-out, clasp.
    if _sd_round_rect(x, y, 120, 106, 24, 22, 10) <= 0:
        color = WHITE
    if _sd_round_rect(x, y, 120, 160, 64, 42, 14) <= 0:
        color = WHITE
    if _sd_round_rect(x, y, 120, 106, 11, 10, 5) <= 0:
        color = _mix(BG_TOP, BG_BOTTOM, min(1.0, max(0.0, (y - 8) / 240)))
    if _sd_round_rect(x, y, 120, 156, 14, 5, 3) <= 0:
        color = MINT

    # Magnifying glass: dark halo, lens interior, mint ring and handle.
    lens_x, lens_y, lens_r = 184, 178, 44
    if _sd_circle(x, y, lens_x, lens_y, lens_r + 14) <= 0:
        color = DARK
    if _sd_circle(x, y, lens_x, lens_y, lens_r - 7) <= 0:
        color = DARK
    if _sd_segment(x, y, 212, 206, 236, 230, 15) <= 0:
        color = DARK

    ring_dist = abs(_sd_circle(x, y, lens_x, lens_y, lens_r))
    if ring_dist <= 7:
        color = MINT
    if _sd_segment(x, y, 212, 206, 236, 230, 9.5) <= 0:
        color = MINT

    return color


def render_master() -> bytes:
    pixels = bytearray(MASTER * MASTER * 4)
    index = 0
    for py in range(MASTER):
        for px in range(MASTER):
            color = _shade(px + 0.5, py + 0.5)
            if color is None:
                index += 4
                continue
            pixels[index] = int(color[0])
            pixels[index + 1] = int(color[1])
            pixels[index + 2] = int(color[2])
            pixels[index + 3] = 255
            index += 4
    return bytes(pixels)


def downsample(master: bytes, size: int, factor: int) -> bytes:
    out = bytearray(size * size * 4)
    area = factor * factor
    for y in range(size):
        for x in range(size):
            r = g = b = a = 0
            for sy in range(factor):
                row = ((y * factor + sy) * MASTER + x * factor) * 4
                for sx in range(factor):
                    offset = row + sx * 4
                    alpha = master[offset + 3]
                    r += master[offset] * alpha
                    g += master[offset + 1] * alpha
                    b += master[offset + 2] * alpha
                    a += alpha
            dest = (y * size + x) * 4
            if a:
                out[dest] = r // a
                out[dest + 1] = g // a
                out[dest + 2] = b // a
                out[dest + 3] = a // area
    return bytes(out)


def png_bytes(rgba: bytes, size: int) -> bytes:
    raw = bytearray()
    stride = size * 4
    for y in range(size):
        raw.append(0)
        raw.extend(rgba[y * stride:(y + 1) * stride])

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + chunk(b"IEND", b"")
    )


def bmp_entry(rgba: bytes, size: int) -> bytes:
    header = struct.pack(
        "<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, size * size * 4, 0, 0, 0, 0
    )
    pixels = bytearray()
    for y in range(size - 1, -1, -1):
        for x in range(size):
            offset = (y * size + x) * 4
            r, g, b, a = rgba[offset:offset + 4]
            pixels += bytes((b, g, r, a))
    mask_row = ((size + 31) // 32) * 4
    and_mask = b"\x00" * (mask_row * size)
    return header + bytes(pixels) + and_mask


def ico_bytes(images: list[tuple[int, bytes, bool]]) -> bytes:
    directory = bytearray()
    payload = bytearray()
    offset = 6 + 16 * len(images)
    for size, data, is_png in images:
        directory += struct.pack(
            "<BBBBHHII",
            0 if size >= 256 else size,
            0 if size >= 256 else size,
            0,
            0,
            1,
            32,
            len(data),
            offset,
        )
        payload += data
        offset += len(data)
    return struct.pack("<HHH", 0, 1, len(images)) + bytes(directory) + bytes(payload)


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    print("Rendering 1024x1024 master…")
    master = render_master()

    images: list[tuple[int, bytes, bool]] = []
    png_256 = None
    for size in (256, 128, 64, 48, 32, 16):
        factor = MASTER // size
        rgba = downsample(master, size, factor)
        if size == 256:
            png_256 = png_bytes(rgba, size)
            data, is_png = png_256, True
        else:
            data, is_png = bmp_entry(rgba, size), False
        images.append((size, data, is_png))
        print(f"  {size}x{size} ready ({len(data):,} bytes)")

    assert png_256 is not None
    (ASSETS / "job-agent.png").write_bytes(png_256)
    (ASSETS / "job-agent.ico").write_bytes(ico_bytes(images))
    print(f"Wrote {ASSETS / 'job-agent.png'}")
    print(f"Wrote {ASSETS / 'job-agent.ico'}")


if __name__ == "__main__":
    main()
