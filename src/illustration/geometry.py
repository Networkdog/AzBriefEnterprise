"""Points and curves behind roads, wires, and beads.

A path is a list of points. Everything that runs along the same path uses the same list, so a
bead sits exactly in the middle of its road.
"""

from __future__ import annotations

import math
from typing import Iterable, Literal, NamedTuple, Sequence

Point = tuple[float, float]
Path = list[Point]
CURVE_STEPS = 28


class Spot(NamedTuple):
    """A place on a path and the direction of travel there, in radians."""

    x: float
    y: float
    angle: float


def number(value: float) -> str:
    """Coordinate with at most two decimals and without trailing zeros."""
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def path_data(points: Iterable[Point], close: bool = False) -> str:
    """``d`` attribute of a polyline."""
    return "M" + "L".join(f"{number(x)} {number(y)}" for x, y in points) + ("Z" if close else "")


def distance(a: Point, b: Point) -> float:
    """Length of the straight line between two points."""
    return math.hypot(b[0] - a[0], b[1] - a[1])


def length(path: Sequence[Point]) -> float:
    """Length of a path."""
    return sum(distance(a, b) for a, b in zip(path, path[1:]))


def _bezier(a: Point, b: Point, c: Point, d: Point, t: float) -> Point:
    u = 1 - t
    weights = (u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t)
    x, y = (sum(w * p[axis] for w, p in zip(weights, (a, b, c, d))) for axis in (0, 1))
    return x, y


def curve(
    points: Sequence[Point], bend: Literal["h", "v", "smooth"] = "h", pull: float = 0.5
) -> Path:
    """Path through the given points.

    Args:
        points: Two or more points.
        bend: ``h`` leaves and arrives horizontally, ``v`` vertically, ``smooth`` runs evenly
            through every point.
        pull: How far the straight ends of ``h`` and ``v`` reach.
    """
    path: Path = [points[0]]
    for index, (a, b) in enumerate(zip(points, points[1:])):
        if bend == "h":
            reach = (b[0] - a[0]) * pull
            first, second = (a[0] + reach, a[1]), (b[0] - reach, b[1])
        elif bend == "v":
            reach = (b[1] - a[1]) * pull
            first, second = (a[0], a[1] + reach), (b[0], b[1] - reach)
        else:
            before = points[index - 1] if index else a
            after = points[index + 2] if index + 2 < len(points) else b
            first = (a[0] + (b[0] - before[0]) / 6, a[1] + (b[1] - before[1]) / 6)
            second = (b[0] - (after[0] - a[0]) / 6, b[1] - (after[1] - a[1]) / 6)
        path += [_bezier(a, first, second, b, step / CURVE_STEPS) for step in range(1, 29)]
    return path


def along(path: Sequence[Point], share: float) -> Spot:
    """Place at a share (0 to 1) of the length of a path."""
    rest = length(path) * min(1.0, max(0.0, share))
    for index, (a, b) in enumerate(zip(path, path[1:]), start=2):
        step = distance(a, b)
        if rest <= step or index == len(path):
            part = min(1.0, rest / step) if step else 0.0
            return Spot(
                a[0] + (b[0] - a[0]) * part,
                a[1] + (b[1] - a[1]) * part,
                math.atan2(b[1] - a[1], b[0] - a[0]),
            )
        rest -= step
    raise ValueError("a path needs at least two points")


def cut(path: Sequence[Point], start: float, end: float) -> Path:
    """Part of a path between two shares of its length."""
    total = length(path)
    first, last = along(path, start), along(path, end)
    part: Path = [(first.x, first.y)]
    walked = 0.0
    for a, b in zip(path, path[1:]):
        walked += distance(a, b)
        if start * total < walked < end * total:
            part.append(b)
    return [*part, (last.x, last.y)]


def band(path: Sequence[Point], start_width: float, end_width: float) -> tuple[Path, Path]:
    """Left and right edge of a road whose width changes along the way."""
    total = length(path) or 1.0
    left: Path = []
    right: Path = []
    walked = 0.0
    for index, point in enumerate(path):
        if index:
            walked += distance(path[index - 1], point)
        before, after = path[max(0, index - 1)], path[min(len(path) - 1, index + 1)]
        angle = math.atan2(after[1] - before[1], after[0] - before[0])
        share = walked / total
        width = (start_width + (end_width - start_width) * share * share * (3 - 2 * share)) / 2
        aside = (-math.sin(angle) * width, math.cos(angle) * width)
        left.append((point[0] + aside[0], point[1] + aside[1]))
        right.insert(0, (point[0] - aside[0], point[1] - aside[1]))
    return left, right


def hull(points: Iterable[Point]) -> Path:
    """Smallest convex outline around the points."""
    ordered = sorted(set(points))

    def half(items: Iterable[Point]) -> Path:
        side: Path = []
        for c in items:
            while len(side) > 1:
                a, b = side[-2], side[-1]
                if (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) > 0:
                    break
                side.pop()
            side.append(c)
        return side[:-1]

    return [*half(ordered), *half(reversed(ordered))]


def scatter(count: int, box: tuple[float, float, float, float]) -> Path:
    """Evenly spread points inside ``(left, top, right, bottom)`` without clusters."""
    left, top, right, bottom = box
    return [
        (
            left + ((0.5 + index * 0.7548776662) % 1) * (right - left),
            top + ((0.5 + index * 0.5698402910) % 1) * (bottom - top),
        )
        for index in range(count)
    ]
