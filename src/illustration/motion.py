"""Lets a picture of a mail move for a few seconds: traffic flows, rain falls, the rest stands still.

No mail app runs a script or an animated drawing, but most of them play an animated PNG. Its first
image is the still picture, which is what apps show that know only plain PNG, such as Outlook on
Windows. The motion never adds a statement: what is stuck in the still picture stays stuck.
"""

from __future__ import annotations

import struct
import zlib
from functools import lru_cache
from typing import Iterator, Optional, Sequence

from pydantic import TypeAdapter

from src.illustration.models import Scene
from src.illustration.raster import PictureError, draw_png
from src.illustration.scenes import WIDTH, draw

FRAMES = 8
FRAME_MS = 110
# What moves by itself has to stop within five seconds, or needs a button for it (WCAG 2.2.2).
CYCLES = 5

_SCENE: TypeAdapter[Scene] = TypeAdapter(Scene)
_STAYS = 0  # an image is not removed before the next one
_INSTEAD, _OVER = 0, 1  # how an image is laid on the ones before it


@lru_cache(maxsize=64)
def moving_picture(
    still: bytes, scene: str, language: str, prefix: str, width: int
) -> Optional[bytes]:
    """Add motion to the picture of a scene.

    Args:
        still: PNG of the scene, ``width`` pixels wide. It becomes the first image.
        scene: The scene as JSON.
        language: Language of the texts in it.
        prefix: Prefix of the names inside of the drawing.
        width: Width of the picture in pixels, a scale at which ten units are whole pixels.

    Returns:
        Animated PNG, or nothing when the scene has no motion. Every recipient of a digest gets the
        same pictures, so the latest ones are kept.

    Raises:
        PictureError: The renderer is missing or refused the drawing.
    """
    content = _SCENE.validate_json(scene)
    box = draw(content, language, prefix).moving_box()
    if box is None:
        return None
    left, top, right, _ = box
    scale = width / WIDTH
    parts = [
        draw_png(
            draw(content, language, prefix, step / FRAMES).moving_part(box),
            round((right - left) * scale),
            language,
        )
        for step in range(1, FRAMES)
    ]
    return _animated(still, parts, round(left * scale), round(top * scale))


def _animated(still: bytes, parts: Sequence[bytes], x: int, y: int) -> bytes:
    """Put images together as one animated PNG, see https://www.w3.org/TR/png-3/#apngFrame."""
    result = [still[:8]]
    order = 0

    def control(width: int, height: int, left: int, top: int, blend: int) -> bytes:
        nonlocal order
        order += 1
        return _chunk(
            b"fcTL",
            struct.pack(
                ">IIIIIHHBB", order - 1, width, height, left, top, FRAME_MS, 1000, _STAYS, blend
            ),
        )

    size = form = b""
    started = False
    for kind, data in _chunks(still):
        if kind == b"IHDR":
            size, form = data[:8], data[8:]
        elif kind == b"IDAT" and not started:
            started = True
            result.append(_chunk(b"acTL", struct.pack(">II", len(parts) + 1, CYCLES)))
            result.append(control(*struct.unpack(">II", size), 0, 0, _INSTEAD))
        elif kind == b"IEND":
            break
        result.append(_chunk(kind, data))
    for part in parts:
        for kind, data in _chunks(part):
            if kind == b"IHDR":
                if data[8:] != form:
                    raise PictureError("the images of a picture differ in their format")
                result.append(control(*struct.unpack(">II", data[:8]), x, y, _OVER))
            elif kind == b"IDAT":
                result.append(_chunk(b"fdAT", struct.pack(">I", order) + data))
                order += 1
    return b"".join([*result, _chunk(b"IEND", b"")])


def _chunks(png: bytes) -> Iterator[tuple[bytes, bytes]]:
    at = 8
    while at < len(png):
        size = int.from_bytes(png[at : at + 4], "big")
        yield png[at + 4 : at + 8], png[at + 8 : at + 8 + size]
        at += size + 12


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
