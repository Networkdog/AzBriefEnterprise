"""Turns a drawing into a PNG, because Outlook and Gmail do not show SVG in a mail."""

from __future__ import annotations

from functools import lru_cache
from typing import Optional

from src.illustration.typography import typeface


class PictureError(RuntimeError):
    """The drawing could not be turned into an image."""


@lru_cache(maxsize=512)
def render_png(svg: str, width: int, language: str) -> bytes:
    """Draw an SVG on white with the bundled fonts.

    Args:
        svg: Finished drawing of a :class:`~src.illustration.canvas.Canvas`.
        width: Width of the image in pixels.
        language: Language of the texts in it; decides on the font.

    Returns:
        PNG file. A digest for many recipients asks for the same picture again and again, so the
        latest ones are kept.

    Raises:
        PictureError: The renderer is missing or refused the drawing.
    """
    return draw_png(svg, width, language, "#ffffff")


def draw_png(svg: str, width: int, language: str, ground: Optional[str] = None) -> bytes:
    """Draw an SVG without keeping the image; it is transparent where nothing is drawn."""
    face = typeface(language)
    try:
        # A binary wheel. When the platform has none, the articles are still delivered.
        import resvg_py

        image = resvg_py.svg_to_bytes(
            svg_string=svg,
            width=width,
            background=ground,
            skip_system_fonts=True,
            font_files=[str(face.regular), str(face.semibold)],
            sans_serif_family=face.family,
        )
    except Exception as error:
        raise PictureError(f"{type(error).__name__} while drawing a picture") from error
    return bytes(image)
