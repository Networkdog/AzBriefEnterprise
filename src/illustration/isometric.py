"""Parts seen from above at an angle: platforms, layers, servers, databases, and apps.

``x`` runs to the lower right, ``y`` to the lower left, ``z`` upwards. Draw from the back
(small ``x + y``) to the front.
"""

from __future__ import annotations

import math
from typing import NamedTuple

from src.illustration.canvas import Canvas, Hue, Look, Stop, color, shifted
from src.illustration.geometry import Path, Point, hull, number, path_data

COS = math.cos(math.radians(30))


class Solid(NamedTuple):
    """Places on a drawn solid where roads, pointers, and other parts start."""

    top: Point
    left: Point
    right: Point
    left_corner: Point
    right_corner: Point
    front_corner: Point


class Stage:
    """Isometric coordinates with an origin and a scale on a canvas."""

    def __init__(self, canvas: Canvas, x: float, y: float, scale: float = 1.0):
        self.canvas = canvas
        self.x = x
        self.y = y
        self.scale = scale

    def at(self, x: float, y: float, z: float = 0) -> Point:
        """Canvas coordinates of a place."""
        return (
            self.x + (x - y) * COS * self.scale,
            self.y + (x + y) * 0.5 * self.scale - z * self.scale,
        )

    def _outline(self, x: float, y: float, w: float, d: float, r: float, z: float) -> Path:
        corners = (
            (x + w - r, y + r, -math.pi / 2),
            (x + w - r, y + d - r, 0.0),
            (x + r, y + d - r, math.pi / 2),
            (x + r, y + r, math.pi),
        )
        return [
            self.at(
                cx + math.cos(start + step / 7 * math.pi / 2) * r,
                cy + math.sin(start + step / 7 * math.pi / 2) * r,
                z,
            )
            for cx, cy, start in corners
            for step in range(8)
        ]

    def slab(
        self,
        x: float,
        y: float,
        z: float,
        w: float,
        d: float,
        h: float,
        hue: Hue = "ink",
        shade: int = 100,
        *,
        r: float = 6,
        look: Look = "solid",
        shadow: bool = True,
    ) -> Solid:
        """Box with rounded corners: a platform when flat, a building when high."""
        canvas = self.canvas
        r = min(r, w / 2, d / 2)
        upper = self._outline(x, y, w, d, r, z + h)
        lower = self._outline(x, y, w, d, r, z)
        side = hull([*upper, *lower])
        height = h * self.scale
        cut_off = r * (1 - math.sqrt(0.5))
        nose = self.at(x + w - cut_off, y + d - cut_off, z + h)
        solid = Solid(
            top=self.at(x + w / 2, y + d / 2, z + h),
            left=self.at(x + w / 2, y + d, z + h / 2),
            right=self.at(x + w, y + d / 2, z + h / 2),
            left_corner=self.at(x, y + d, z + h),
            right_corner=self.at(x + w, y, z + h),
            front_corner=nose,
        )
        lip = self._front_lip(upper)
        if look == "ghost":
            canvas.add(
                f'<path d="{path_data(side, close=True)}" fill="{color(f"{hue}.50")}" '
                f'fill-opacity=".5" stroke="{color(f"{hue}.300")}" stroke-width="1.6" '
                f'stroke-dasharray="6 5"/><path d="{path_data(lip)}'
                + (f"M{number(nose[0])} {number(nose[1])}v{number(height)}" if height > 14 else "")
                + f'" fill="none" stroke="{color(f"{hue}.300")}" stroke-width="1.4" '
                'stroke-dasharray="6 5"/>'
            )
            return solid
        if shadow:
            ground = path_data(lower, close=True)
            for dx, dy, opacity, radius in (
                (5 + height * 0.1, 7 + height * 0.06, 0.15, 10 if height > 40 else 7),
                (2, 3, 0.17, 2.5),
            ):
                canvas.add(
                    f'<path d="{ground}" transform="translate({number(dx)} {number(dy)})" '
                    f'fill="{color("ink.900")}" opacity="{opacity}" {canvas.blur(radius)}/>'
                )
        first = min(point[0] for point in side)
        across = max(point[0] for point in side) - first
        turn = (self.at(x + w - r, y + d)[0] - first) / across
        after = max(turn + 0.01, (self.at(x + w, y + d - r)[0] - first) / across)
        light = f"{hue}.{200 if shade < 100 else shifted(shade, 1)}"
        dark = f"{hue}.{300 if shade < 100 else shifted(shade, 2)}"
        faces: list[Stop] = [(0, light, 1), (turn, light, 1), (after, dark, 1), (1, dark, 1)]
        canvas.add(
            f'<path d="{path_data(side, close=True)}" '
            f'fill="{canvas.linear(faces, line=((first, 0), (first + across, 0)))}"/>'
        )
        if height > 24:
            depth: list[Stop] = [
                (0, "white", 0.12),
                (0.3, "white", 0),
                (0.31, "ink.900", 0),
                (0.9, "ink.900", 0.17),
                (1, "ink.900", 0.1),
            ]
            canvas.add(
                f'<path d="{path_data(side, close=True)}" fill="{canvas.linear(depth)}"/>'
                f'<rect x="{number(nose[0] - 0.7)}" y="{number(nose[1])}" width="1.4" '
                f'height="{number(height * 0.8)}" '
                f'fill="{canvas.linear([(0, "white", 0.45), (1, "white", 0)])}"/>'
            )
        pale = shade <= 100
        cover = (
            canvas.hatch(hue)
            if look == "hatch"
            else canvas.linear(
                [f"{hue}.{shifted(shade, -1)}", f"{hue}.{shifted(shade, 1 if pale else 0)}"], 60
            )
        )
        edge = f' stroke="{color(f"{hue}.200")}" stroke-width="1.2"' if pale else ""
        canvas.add(
            f'<path d="{path_data(upper, close=True)}" fill="{cover}"{edge}/>'
            f'<path d="{path_data(lip)}" fill="none" stroke="#fff" '
            f'stroke-opacity="{0.95 if pale else 0.55}" stroke-width="1.4" '
            'stroke-linejoin="round" stroke-linecap="round"/>'
        )
        return solid

    @staticmethod
    def _front_lip(upper: Path) -> Path:
        """Upper edge between the outermost points on the side of the viewer."""
        left = min(range(len(upper)), key=lambda index: upper[index][0])
        right = max(range(len(upper)), key=lambda index: upper[index][0])

        def walk(start: int, end: int) -> Path:
            count = (end - start) % len(upper)
            return [upper[(start + step) % len(upper)] for step in range(count + 1)]

        return max(
            walk(left, right),
            walk(right, left),
            key=lambda points: sum(point[1] for point in points) / len(points),
        )

    def cylinder(
        self,
        x: float,
        y: float,
        z: float,
        r: float,
        h: float,
        hue: Hue = "blue",
        shade: int = 500,
        *,
        rings: int = 2,
        look: Look = "solid",
    ) -> Solid:
        """Database or disk."""
        canvas = self.canvas
        cx, cy = self.at(x, y, z)
        a = r * math.sqrt(2) * COS * self.scale
        b = r * math.sqrt(2) * 0.5 * self.scale
        height = h * self.scale
        solid = Solid(
            top=(cx, cy - height),
            left=(cx - a, cy - height / 2),
            right=(cx + a, cy - height / 2),
            left_corner=(cx - a, cy - height),
            right_corner=(cx + a, cy - height),
            front_corner=(cx, cy + b - height),
        )

        def rim(level: float, inset: float = 0.0) -> str:
            reach, drop = a * math.cos(inset), level + b * math.sin(inset)
            return (
                f"M{number(cx - reach)} {number(drop)}A{number(a)} {number(b)} 0 0 0 "
                f"{number(cx + reach)} {number(drop)}"
            )

        if look == "ghost":
            canvas.add(
                f'<path d="M{number(cx - a)} {number(cy - height)}A{number(a)} {number(b)} 0 0 1 '
                f"{number(cx + a)} {number(cy - height)}V{number(cy)}A{number(a)} {number(b)} "
                f'0 0 1 {number(cx - a)} {number(cy)}Z" fill="{color(f"{hue}.50")}" '
                f'fill-opacity=".5" stroke="{color(f"{hue}.300")}" stroke-width="1.6" '
                f'stroke-dasharray="6 5"/><path d="{rim(cy - height)}" fill="none" '
                f'stroke="{color(f"{hue}.300")}" stroke-width="1.4" stroke-dasharray="6 5"/>'
            )
            return solid

        def tone(steps: int) -> str:
            return f"{hue}.{shifted(shade, steps)}"

        for dx, dy, opacity, radius in ((6, 7, 0.16, 7), (2, 3, 0.18, 2.5)):
            canvas.add(
                f'<ellipse cx="{number(cx + dx)}" cy="{number(cy + dy)}" rx="{number(a)}" '
                f'ry="{number(b)}" fill="{color("ink.900")}" opacity="{opacity}" '
                f"{canvas.blur(radius)}/>"
            )
        body = (
            f"M{number(cx - a)} {number(cy - height)}V{number(cy)}A{number(a)} {number(b)} 0 0 0 "
            f"{number(cx + a)} {number(cy)}V{number(cy - height)}Z"
        )
        round_side: list[Stop] = [
            (0, tone(1), 1),
            (0.22, tone(-1), 1),
            (0.6, tone(1), 1),
            (0.94, tone(2), 1),
            (1, tone(1), 1),
        ]
        gleam: list[Stop] = [
            (0, "white", 0),
            (0.12, "white", 0.06),
            (0.24, "white", 0.17),
            (0.36, "white", 0.07),
            (0.52, "white", 0),
        ]
        canvas.add(
            f'<path d="{body}" fill="{canvas.linear(round_side, 0)}"/>'
            f'<path d="{body}" fill="{canvas.linear(gleam, 0)}"/>'
        )
        for index in range(1, rings + 1):
            level = cy - height + height * index / (rings + 1)
            for offset, name, opacity, width in ((0, tone(3), 0.62, 2), (2, "white", 0.36, 1.3)):
                groove: list[Stop] = [
                    (0, name, 0),
                    (0.14, name, opacity),
                    (0.86, name, opacity),
                    (1, name, 0),
                ]
                canvas.add(
                    f'<path d="{rim(level + offset, 0.17)}" fill="none" '
                    f'stroke="{canvas.linear(groove, 0)}" stroke-width="{width}"/>'
                )
        canvas.add(
            f'<ellipse cx="{number(cx)}" cy="{number(cy - height)}" rx="{number(a)}" '
            f'ry="{number(b)}" fill="{canvas.linear([tone(-3), tone(-1)], 60)}"/>'
            f'<path d="{rim(cy - height, 0.04)}" fill="none" stroke="#fff" '
            'stroke-opacity=".6" stroke-width="1.4"/>'
        )
        return solid

    def _on_left(self, x: float, y: float, z: float, markup: str) -> None:
        """Put markup on a face that looks to the lower left, from its upper left corner."""
        ox, oy = self.at(x, y, z)
        self.canvas.add(
            f'<g transform="matrix({COS:.4f} .5 0 1 {number(ox)} {number(oy)})">{markup}</g>'
        )

    def app(
        self,
        x: float,
        y: float,
        z: float,
        size: float,
        hue: Hue = "blue",
        shade: int = 500,
        *,
        mark: str = "",
        look: Look = "solid",
    ) -> Solid:
        """Workload: a cube with a window, which shows what runs in it."""
        solid = self.slab(x, y, z, size, size, size, hue, shade, r=size * 0.15, look=look)
        if look == "ghost":
            return solid
        side = size * self.scale

        def box(left: float, top: float, wide: float, high: float, fill: str, r: float) -> str:
            return (
                f'<rect x="{number(side * left)}" y="{number(side * top)}" '
                f'width="{number(side * wide)}" height="{number(side * high)}" '
                f'rx="{number(r)}" fill="{fill}"/>'
            )

        window = box(0.17, 0.2, 0.66, 0.58, "#fff", side * 0.07)
        window += box(0.17, 0.2, 0.66, 0.15, color(f"{hue}.200"), side * 0.05)
        if mark:
            ink = f"{hue}.{500 if hue == 'ink' else 600}"
            window += self.canvas.mark_markup(mark, side * 0.5, side * 0.565, side * 0.38, ink, 11)
        else:
            window += box(0.26, 0.45, 0.42, 0.065, color(f"{hue}.300"), 2)
            window += box(0.26, 0.58, 0.28, 0.065, color(f"{hue}.200"), 2)
        self._on_left(x, y + size, z + size, window)
        return solid

    def server(
        self,
        x: float,
        y: float,
        z: float,
        w: float,
        h: float,
        hue: Hue = "ink",
        shade: int = 200,
        *,
        slots: int = 3,
        look: Look = "solid",
    ) -> Solid:
        """Appliance or host with slots and status lights."""
        solid = self.slab(x, y, z, w, w, h, hue, shade, r=6, look=look)
        if look == "ghost":
            return solid
        wide, high = w * self.scale, h * self.scale
        step = (high - 16 * self.scale) / slots
        dark = color(f"{hue}.{shifted(shade, 3)}")
        rows = []
        for index in range(slots):
            top = 9 * self.scale + index * step
            rows.append(
                f'<rect x="{number(wide * 0.15)}" y="{number(top)}" width="{number(wide * 0.7)}" '
                f'height="{number(step * 0.62)}" rx="{number(min(4, step * 0.2))}" '
                f'fill="{dark}" fill-opacity=".4"/>'
                f'<rect x="{number(wide * 0.42)}" y="{number(top + step * 0.24)}" '
                f'width="{number(wide * 0.33)}" height="{number(step * 0.12)}" rx="1" '
                'fill="#fff" fill-opacity=".6"/>'
                f'<circle cx="{number(wide * 0.27)}" cy="{number(top + step * 0.31)}" '
                f'r="{number(min(3.4, step * 0.17))}" fill="{color("blue.400")}"/>'
            )
        self._on_left(x, y + w, z + h, "".join(rows))
        return solid
