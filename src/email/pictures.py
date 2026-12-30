"""Scenes of the articles in a digest as images inside of the mail.

Outlook and Gmail do not show SVG, and Outlook blocks images that it would have to load from a
site. The drawings therefore travel with the message and are named by their content id.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from typing import Mapping, Sequence

from structlog import get_logger

from src.agent.models import Figure, UpdateReport
from src.illustration.motion import moving_picture
from src.illustration.raster import PictureError, render_png
from src.illustration.scenes import WIDTH
from src.report_html import scene_prefix, scene_svg

logger = get_logger()

# Microsoft Graph refuses a request of more than 4 MB, and base64 adds a third to every image.
MAX_TOTAL_BYTES = 2_200_000
# What motion may add to the pictures. It makes one several times as large, so only the first ones
# of a mail move, which are those of the most important reports.
MOTION_BYTES = 700_000
SCALES = (2.0, 1.5, 1.2)

PictureKey = tuple[str, str]  # update id, figure id
_one_at_a_time = threading.Lock()


@dataclass(frozen=True)
class InlineImage:
    """One image of a message; the HTML refers to it as ``cid:<content_id>``."""

    content_id: str
    name: str
    content: bytes


def draw_pictures(reports: Sequence[UpdateReport]) -> dict[PictureKey, InlineImage]:
    """Draw the scenes of the articles, as sharp as the size of the message allows.

    Args:
        reports: Articles in the order of the mail. When there are too many pictures, those of
            the last articles are left out and told in words.

    Returns:
        Images by update and figure. A scene that cannot be drawn is missing.
    """
    scenes = {
        (report.update_id, figure.id): (figure, report.language)
        for report in reports
        for figure in report.figures
        if figure.scene
    }
    drawings = {key: (scene_svg(*scene), scene[1]) for key, scene in scenes.items()}
    images: dict[PictureKey, bytes] = {}
    # Digests are built in parallel for all recipients; the first one draws, the others reuse it.
    with _one_at_a_time:
        for scale in SCALES:
            images, total = {}, 0
            for key, (svg, language) in drawings.items():
                if not svg:
                    continue
                try:
                    content = render_png(svg, round(WIDTH * scale), language)
                except PictureError as error:
                    _log_failure(key, error)
                    continue
                total += len(content)
                if total > MAX_TOTAL_BYTES:
                    break  # smaller, or without the pictures of the last articles
                images[key] = content
            else:
                break
        else:
            logger.warning("pictures_left_out", scenes=len(drawings), sent=len(images))
        _set_in_motion(images, scenes, round(WIDTH * scale))
    result: dict[PictureKey, InlineImage] = {}
    for (update_id, figure_id), content in images.items():
        name = re.sub(r"[^a-z0-9-]+", "-", f"{update_id}-{figure_id}".lower())
        result[update_id, figure_id] = InlineImage(f"{name}@azbrief", f"{name}.png", content)
    return result


def _set_in_motion(
    images: dict[PictureKey, bytes], scenes: Mapping[PictureKey, tuple[Figure, str]], width: int
) -> None:
    """Replace the first pictures by moving ones, as far as the message has room for them."""
    room = min(MOTION_BYTES, MAX_TOTAL_BYTES - sum(len(content) for content in images.values()))
    for key, still in images.items():
        figure, language = scenes[key]
        assert figure.scene is not None
        try:
            moving = moving_picture(
                still, figure.scene.model_dump_json(), language, scene_prefix(figure), width
            )
        except PictureError as error:
            _log_failure(key, error)
            continue
        if moving is None:
            continue
        room -= len(moving) - len(still)
        if room < 0:
            break
        images[key] = moving


def _log_failure(key: PictureKey, error: PictureError) -> None:
    logger.error(
        "picture_failed",
        update_id=key[0],
        figure=key[1],
        error_type=type(error.__cause__ or error).__name__,
    )
