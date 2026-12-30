"""SVG canvas with the parts from which scenes are built.

The parts follow the scene kit of the visual-explanation skill: light comes from the upper left,
gray is what stays, blue what is new, violet what is limited or ends. A solid part exists, a
dashed one does not exist yet or no longer, a hatched one cannot be used. Only attributes are
used, no ``style``, so the drawing passes the content security policy of the web page.
"""

from __future__ import annotations

import html
import json
import math
import re
from contextlib import contextmanager, nullcontext
from functools import lru_cache
from typing import Any, Callable, Iterator, Literal, Optional, Sequence, Union

from src.illustration.geometry import (
    Path,
    Point,
    along,
    band,
    cut,
    length,
    number,
    path_data,
    scatter,
)
from src.illustration.typography import (
    ASSETS,
    Weight,
    missing_characters,
    text_width,
    typeface,
    wrap,
)

Hue = Literal["ink", "blue", "violet"]
Look = Literal["solid", "glass", "ghost", "hatch"]
Align = Literal["start", "middle", "end"]
Stop = tuple[float, str, float]
Box = tuple[int, int, int, int]  # left, top, right, bottom

RAMP: dict[str, list[str]] = {
    "ink": (
        "#fafcfe #f3f7fb #e7eef5 #d3dde8 #b4c2d1 #8b9db1 #56677b #43556b #30435c #213651 #172b46"
    ).split(),
    "blue": (
        "#f6fbff #ebf5fd #d6ebfb #aed7f6 #7cbdee #439fe2 #1784d4 #0067b8 #005499 #004077 #002e57"
    ).split(),
    "violet": (
        "#fbfaff #f4f1fc #e8e2f8 #d2c7ef #b5a4e1 #937dcc #7a63b6 #6852a3 #544088 #40306b #2c204d"
    ).split(),
}
SHADES = (25, 50, 100, 200, 300, 400, 500, 600, 700, 800, 900)
TONES = {"ink": "ink.900", "muted": "ink.600", "blue": "blue.600", "violet": "violet.600"}

LABEL_SIZE = 19.0
DETAIL_SIZE = 14.5
SMALLEST = {LABEL_SIZE: 16.5, DETAIL_SIZE: 13.0}
LINE = 1.26

_TEMPLATE_PAINT = re.compile(r"\{(\w+)(?::([^}]*))?\}")
_SPIKE = [
    (
        math.cos(step * math.pi / 10 - math.pi / 2) * (0.66 if step % 2 else 1.16),
        math.sin(step * math.pi / 10 - math.pi / 2) * (0.66 if step % 2 else 1.16),
    )
    for step in range(20)
]


@lru_cache(maxsize=1)
def drawn_objects() -> dict[str, dict[str, Any]]:
    """Object and mark templates exported from the skill."""
    data: dict[str, dict[str, Any]] = json.loads(
        (ASSETS / "objects.json").read_text(encoding="utf-8")
    )
    return data


def color(name: str) -> str:
    """Hex value of a color such as ``blue.600``; hex values and paints pass unchanged."""
    if name.startswith(("#", "url(")):
        return name
    if name == "white":
        return "#ffffff"
    hue, shade = TONES.get(name, name).split(".")
    return RAMP[hue][SHADES.index(int(shade))]


def shifted(shade: int, steps: int) -> int:
    """Shade a number of steps darker (positive) or lighter (negative)."""
    return SHADES[min(len(SHADES) - 1, max(0, SHADES.index(shade) + steps))]


def escape(text: str) -> str:
    """Escape text for element content and attributes."""
    return html.escape(text, quote=True)


class Canvas:
    """One drawing. Parts are added to layers, from the ground up to the text.

    ``phase`` moves what travels: at 0 the picture stands still, at 1 every bead has reached the
    place of the one before it, so the phases in between can be repeated without a jump.
    """

    LAYERS = ("ground", "back", "main", "front", "text")

    def __init__(
        self,
        width: int,
        height: int,
        prefix: str = "scene",
        language: str = "ko",
        phase: float = 0.0,
    ):
        self.width = width
        self.height = height
        self.phase = phase
        self.moving: list[Path] = []  # outlines around everything that travels
        self.face = typeface(language)
        self.problems: list[str] = []
        self._prefix = prefix
        self._layers: dict[str, list[str]] = {name: [] for name in self.LAYERS}
        self._layer = "main"
        self._definitions: dict[str, str] = {}
        self._texts: list[tuple[str, tuple[float, float, float, float]]] = []

    # ── Structure ──────────────────────────────────────────────

    def add(self, markup: str) -> None:
        """Put markup on top of the current layer."""
        self._layers[self._layer].append(markup)

    @contextmanager
    def on(self, layer: str) -> Iterator[None]:
        """Draw on another layer."""
        previous, self._layer = self._layer, layer
        try:
            yield
        finally:
            self._layer = previous

    @contextmanager
    def group(self, attributes: str) -> Iterator[None]:
        """Wrap everything drawn meanwhile, on every layer, in a ``<g>`` with attributes."""
        marks = {name: len(items) for name, items in self._layers.items()}
        yield
        for name, items in self._layers.items():
            inner = "".join(items[marks[name] :])
            del items[marks[name] :]
            if inner:
                items.append(f"<g {attributes}>{inner}</g>")

    def svg(self, description: str) -> str:
        """Finished drawing with a text alternative."""
        return self._drawing(
            f'viewBox="0 0 {self.width} {self.height}" role="img" '
            f'aria-label="{escape(description)}"'
        )

    def moving_box(self) -> Optional[Box]:
        """Area with everything that travels, or nothing when the picture has no motion.

        Its edges are whole tens, which are whole pixels at every scale of a mail.
        """
        points = [point for outline in self.moving for point in outline]
        if not points:
            return None
        across, down = [x for x, _ in points], [y for _, y in points]
        return (
            max(0, math.floor(min(across) / 10) * 10),
            max(0, math.floor(min(down) / 10) * 10),
            min(self.width, math.ceil(max(across) / 10) * 10),
            min(self.height // 10 * 10, math.ceil(max(down) / 10) * 10),
        )

    def moving_part(self, box: Box) -> str:
        """The drawing around everything that travels, on white; elsewhere it is empty.

        Laid over the picture, it covers what traveled there before.
        """
        left, top, right, bottom = box
        shape = "".join(path_data(outline, close=True) for outline in self.moving)
        clip = self.clip(f'<path d="{shape}"/>')
        return self._drawing(f'viewBox="{left} {top} {right - left} {bottom - top}"', clip)

    def _drawing(self, attributes: str, clip: str = "") -> str:
        definitions = "".join(self._definitions.values())
        layers = "".join("".join(self._layers[name]) for name in self.LAYERS)
        if clip:
            layers = (
                f'<g {clip}><path d="M0 0H{self.width}V{self.height}H0Z" fill="#fff"/>{layers}</g>'
            )
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" {attributes} '
            f'font-family="{self.face.stack}"><defs>{definitions}</defs>{layers}</svg>'
        )

    # ── Paint ──────────────────────────────────────────────────

    def _define(self, key: str, make: Callable[[str], str]) -> str:
        name = f"{self._prefix}-{len(self._definitions)}"
        if key in self._definitions:
            name = f"{self._prefix}-{list(self._definitions).index(key)}"
        else:
            self._definitions[key] = make(name)
        return name

    @staticmethod
    def _stops(stops: Sequence[Union[str, Stop]]) -> str:
        last = len(stops) - 1
        result = []
        for index, stop in enumerate(stops):
            offset, tone, opacity = (index / last, stop, 1.0) if isinstance(stop, str) else stop
            alpha = f' stop-opacity="{number(opacity)}"' if opacity < 1 else ""
            result.append(f'<stop offset="{number(offset)}" stop-color="{color(tone)}"{alpha}/>')
        return "".join(result)

    def linear(
        self,
        stops: Sequence[Union[str, Stop]],
        angle: float = 90,
        line: Optional[tuple[Point, Point]] = None,
    ) -> str:
        """Linear gradient; 90 degrees runs downwards. ``line`` places it in canvas coordinates."""
        body = self._stops(stops)
        if line:
            (x1, y1), (x2, y2) = line
            where = (
                f'gradientUnits="userSpaceOnUse" x1="{number(x1)}" y1="{number(y1)}" '
                f'x2="{number(x2 + 0.01)}" y2="{number(y2 + 0.01)}"'
            )
        else:
            cos, sin = math.cos(math.radians(angle)) / 2, math.sin(math.radians(angle)) / 2
            where = (
                f'x1="{number(0.5 - cos)}" y1="{number(0.5 - sin)}" '
                f'x2="{number(0.5 + cos)}" y2="{number(0.5 + sin)}"'
            )
        name = self._define(
            f"linear{where}{body}",
            lambda key: f'<linearGradient id="{key}" {where}>{body}</linearGradient>',
        )
        return f"url(#{name})"

    def radial(
        self, stops: Sequence[Union[str, Stop]], x: float = 0.5, y: float = 0.5, r: float = 0.5
    ) -> str:
        """Radial gradient inside of the painted shape."""
        body, where = self._stops(stops), f'cx="{x}" cy="{y}" r="{r}"'
        name = self._define(
            f"radial{where}{body}",
            lambda key: f'<radialGradient id="{key}" {where}>{body}</radialGradient>',
        )
        return f"url(#{name})"

    def ball(self, hue: str, shade: int) -> str:
        """Shading of a sphere."""

        def tone(steps: int) -> str:
            return f"{hue}.{shifted(shade, steps)}"

        stops = [
            (0.0, tone(-4), 1.0),
            (0.16, tone(-2), 1.0),
            (0.56, tone(0), 1.0),
            (0.9, tone(2), 1.0),
            (1.0, tone(1), 1.0),
        ]
        return self.radial(stops, 0.34, 0.28, 0.8)

    def lift(self, level: int = 1) -> str:
        """Filter attribute with the shadow of a part that floats 1 to 3 levels high."""
        down, blur, opacity = ((1.5, 2, 0.16), (4, 6, 0.15), (10, 14, 0.16))[level - 1]
        red, green, blue = (int(color("ink.900")[at : at + 2], 16) / 255 for at in (1, 3, 5))
        matrix = (
            f"0 0 0 0 {number(red)} 0 0 0 0 {number(green)} 0 0 0 0 {number(blue)} "
            f"0 0 0 {opacity} 0"
        )
        name = self._define(
            f"lift{level}",
            lambda key: (
                f'<filter id="{key}" x="-40%" y="-40%" width="180%" height="200%" '
                'color-interpolation-filters="sRGB">'
                f'<feGaussianBlur in="SourceAlpha" stdDeviation="{blur}"/><feOffset dy="{down}"/>'
                f'<feColorMatrix values="{matrix}" result="s"/><feMerge><feMergeNode in="s"/>'
                '<feMergeNode in="SourceGraphic"/></feMerge></filter>'
            ),
        )
        return f'filter="url(#{name})"'

    def blur(self, radius: float) -> str:
        """Filter attribute that blurs a part."""
        name = self._define(
            f"blur{radius}",
            lambda key: (
                f'<filter id="{key}" x="-60%" y="-60%" width="220%" height="220%" '
                f'color-interpolation-filters="sRGB"><feGaussianBlur stdDeviation="{radius}"/>'
                "</filter>"
            ),
        )
        return f'filter="url(#{name})"'

    def clip(self, shape: str) -> str:
        """Clip attribute that keeps only what lies inside of a shape."""
        name = self._define(f"clip{shape}", lambda key: f'<clipPath id="{key}">{shape}</clipPath>')
        return f'clip-path="url(#{name})"'

    def hatch(self, hue: str = "violet") -> str:
        """Diagonal stripes for something that is there but cannot be used."""
        name = self._define(
            f"hatch{hue}",
            lambda key: (
                f'<pattern id="{key}" width="8" height="8" patternUnits="userSpaceOnUse" '
                f'patternTransform="rotate(45)"><rect width="8" height="8" '
                f'fill="{color(f"{hue}.50")}"/><rect width="2.9" height="8" '
                f'fill="{color(f"{hue}.400")}" fill-opacity=".55"/></pattern>'
            ),
        )
        return f"url(#{name})"

    def contact(
        self, x: float, y: float, rx: float, ry: Optional[float] = None, opacity: float = 0.2
    ) -> None:
        """Soft shadow where something stands on the ground."""
        stops = [
            (0.0, "ink.900", opacity),
            (0.55, "ink.900", opacity * 0.45),
            (1.0, "ink.900", 0.0),
        ]
        self.add(
            f'<ellipse cx="{number(x)}" cy="{number(y)}" rx="{number(rx)}" '
            f'ry="{number(rx * 0.28 if ry is None else ry)}" fill="{self.radial(stops)}"/>'
        )

    # ── Text ───────────────────────────────────────────────────

    def text_width(self, text: str, size: float, weight: Weight = 600) -> float:
        """Width of a label in the font of this drawing."""
        return text_width(text, size, weight, self.face)

    def label(
        self,
        x: float,
        y: float,
        text: str,
        detail: str = "",
        *,
        width: float,
        align: Align = "middle",
        tone: str = "ink",
        detail_tone: str = "muted",
        lines: int = 2,
        detail_lines: int = 2,
        size: float = LABEL_SIZE,
        grow: Literal["down", "up", "both"] = "down",
    ) -> tuple[float, float]:
        """Write a label with an optional smaller explanation.

        Args:
            x: Left edge, center, or right edge, depending on ``align``.
            y: Upper edge of the text, lower edge, or its middle, depending on ``grow``.
            text: Label.
            detail: Explanation below it.
            width: Room for both.
            align: Which part of the text ``x`` names.
            tone: Tone or color of the label.
            detail_tone: Tone or color of the explanation.
            lines: Lines the label may take.
            detail_lines: Lines the explanation may take.
            size: Font size of the label.
            grow: Direction in which the text grows from ``y``.

        Returns:
            Upper and lower edge of the written text.
        """
        rows, used = self._fit(text, width, size, 600, lines)
        small, less = self._fit(detail, width, DETAIL_SIZE, 400, detail_lines)
        height = (len(rows) * used + len(small) * less) * LINE
        top = {"down": y, "up": y - height, "both": y - height / 2}[grow]
        at = top
        for row in rows:
            self._write(x, at + used * 0.99, row, used, 600, tone, align)
            at += used * LINE
        for row in small:
            self._write(x, at + less * 0.99, row, less, 400, detail_tone, align)
            at += less * LINE
        return top, at

    def label_height(self, text: str, detail: str, width: float, detail_lines: int = 2) -> float:
        """Height that a label of up to two lines takes."""
        rows, used = self._fit(text, width, LABEL_SIZE, 600, 2)
        small, less = self._fit(detail, width, DETAIL_SIZE, 400, detail_lines)
        return (len(rows) * used + len(small) * less) * LINE

    def _fit(
        self, text: str, width: float, size: float, weight: Weight, limit: int
    ) -> tuple[list[str], float]:
        smallest = SMALLEST.get(size, size)
        while True:
            rows = wrap(text, width, size, weight, self.face)
            wide = any(self.text_width(row, size, weight) > width + 0.5 for row in rows)
            if len(rows) <= limit and not wide:
                return rows, size
            if size - 0.5 < smallest:
                room = max(3, int(width / (smallest * 0.95)) * limit)
                self.problems.append(
                    f'"{text}" is too long for its place in the picture; it has room for about '
                    f"{room} Korean or {int(room * 1.7)} Latin characters."
                )
                return rows[:limit], size
            size -= 0.5

    def _write(
        self, x: float, y: float, text: str, size: float, weight: Weight, tone: str, align: Align
    ) -> None:
        missing = missing_characters(text, self.face)
        if missing:
            self.problems.append(f'The picture font has no "{missing}"; use other characters.')
        wide = self.text_width(text, size, weight)
        left = x - {"start": 0.0, "middle": wide / 2, "end": wide}[align]
        self._texts.append((text, (left, y - size * 0.82, left + wide, y + size * 0.2)))
        with self.on("text"):
            self.add(
                f'<text x="{number(x)}" y="{number(y)}" font-size="{number(size)}" '
                f'font-weight="{weight}" fill="{color(tone)}" text-anchor="{align}">'
                f"{escape(text)}</text>"
            )

    def plain(self, x: float, y: float, text: str, size: float, tone: str, align: Align) -> None:
        """Write one line at a baseline, for figures and names on a part."""
        self._write(x, y, text, size, 600, tone, align)

    def check(self) -> list[str]:
        """Everything that makes the picture unreadable, phrased as a correction."""
        problems = list(self.problems)
        for text, (left, top, right, bottom) in self._texts:
            if left < -1 or top < -1 or right > self.width + 1 or bottom > self.height + 1:
                problems.append(f'"{text}" does not fit into the picture; shorten it.')
        for index, (text, box) in enumerate(self._texts):
            for other, against in self._texts[index + 1 :]:
                across = min(box[2], against[2]) - max(box[0], against[0])
                down = min(box[3], against[3]) - max(box[1], against[1])
                if across > 2 and down > 2:
                    problems.append(f'"{text}" and "{other}" overlap; shorten one of them.')
        return list(dict.fromkeys(problems))

    # ── Flat parts ─────────────────────────────────────────────

    def bead(
        self,
        x: float,
        y: float,
        r: float = 8,
        hue: Hue = "blue",
        shade: int = 500,
        *,
        ghost: bool = False,
        spike: bool = False,
        shadow: bool = True,
    ) -> None:
        """One request, packet, or event; a spiked one is a threat."""
        if spike:
            outline = path_data(((x + a * r, y + b * r) for a, b in _SPIKE), close=True)
            if shadow:
                self.contact(x + r * 0.14, y + r, r * 1.2, r * 0.42, 0.42)
            fill = self.linear([f"{hue}.{shifted(shade, step)}" for step in (-2, 0, 1)], 62)
            edge = self.linear([f"{hue}.{shifted(shade, step)}" for step in (-1, 1, 2)], 62)
            self.add(
                f'<path d="{outline}" fill="{fill}" stroke="{edge}" stroke-width="1.8" '
                'stroke-linejoin="round"/>'
            )
            return
        circle = f'<circle cx="{number(x)}" cy="{number(y)}"'
        if ghost:
            self.add(
                f'{circle} r="{number(r - 1)}" fill="#fff" fill-opacity=".7" '
                f'stroke="{color(f"{hue}.400")}" stroke-width="1.6" stroke-dasharray="3 3"/>'
            )
            return
        if shadow:
            self.contact(x + r * 0.14, y + r * 0.84, r * 1.16, r * 0.46, 0.42)
        self.add(f'{circle} r="{number(r)}" fill="{self.ball(hue, shade)}"/>')

    def beads(
        self,
        path: Sequence[Point],
        *,
        gap: float = 34,
        start: float = 0.0,
        end: float = 1.0,
        trail: float = 0,
        r: float = 7,
        hue: Hue = "blue",
        shade: int = 500,
        avoid: Sequence[Point] = (),
    ) -> None:
        """Beads that travel along a path.

        ``trail`` shows in which direction, ``avoid`` names places where something stands. Beads
        without a trail are stuck and stay where they are when the picture moves.
        """
        whole = length(path)
        count = max(1, int(whole * (end - start) / gap) + 1)

        def share_of(position: float) -> float:
            if count == 1:
                return start + (end - start) * 0.5 + position * gap / whole
            return start + (end - start) * (position / (count - 1))

        phase = self.phase if trail else 0.0
        if trail:
            way = cut(path, max(0.0, share_of(-1)), min(1.0, share_of(count)))
            left, right = band(way, r * 4, r * 4)
            self.moving.append([*left, *right])
        for index in range(-1 if phase else 0, count):
            share = share_of(index + phase)
            spot = along(path, share)
            near = min((math.hypot(spot.x - x, spot.y - y) for x, y in avoid), default=40.0)
            shown = self._presence(index, count, phase)
            if phase and near < 40:  # it fades while it passes behind what stands there
                shown *= max(0.0, (near - 30) / 10)
            if shown <= 0 or not 0 <= share <= 1 or (not phase and near < 40):
                continue
            with self.group(f'opacity="{number(shown)}"') if shown < 1 else nullcontext():
                if trail and share * whole > trail * 0.6:
                    self._trail(path, share, trail, r, f"{hue}.{shifted(shade, -1)}")
                self.bead(spot.x, spot.y, r, hue, shade)

    @staticmethod
    def _presence(index: int, count: int, phase: float) -> float:
        """How visible one of the travelers is: a new one comes in while the last one leaves."""
        if index < 0:
            return phase
        return 1 - phase if index == count - 1 else 1.0

    def _trail(self, path: Sequence[Point], share: float, size: float, r: float, tone: str) -> None:
        tail = max(0.0, share - size / length(path))
        begin, spot = along(path, tail), along(path, share)
        paint = self.linear(
            [(0.0, tone, 0.0), (1.0, tone, 0.6)], line=((begin.x, begin.y), (spot.x, spot.y))
        )
        self.add(
            f'<path d="{path_data(cut(path, tail, share))}" fill="none" stroke="{paint}" '
            f'stroke-width="{number(r * 1.24)}" stroke-linejoin="round"/>'
        )

    def threats(self, places: Sequence[Point], stride: float, r: float = 11) -> None:
        """Threats that travel to the right between the beads of the same road."""
        entry = (places[0][0] - stride, places[0][1])
        for index, (x, y) in enumerate([entry, *places] if self.phase else places):
            order = index - 1 if self.phase else index
            shown = self._presence(order, len(places), self.phase)
            with self.group(f'opacity="{number(shown)}"') if shown < 1 else nullcontext():
                self.bead(x + stride * self.phase, y, r, "violet", 500, spike=True)

    def brick(
        self,
        x: float,
        y: float,
        width: float,
        height: float,
        hue: Hue = "blue",
        shade: int = 500,
        *,
        radius: Optional[float] = None,
        look: Look = "solid",
        level: int = 0,
    ) -> None:
        """Flat rounded piece: a record, a floor, a post."""
        r = min(8.0, height / 3, width / 3) if radius is None else radius
        box = (
            f'x="{number(x)}" y="{number(y)}" width="{number(width)}" '
            f'height="{number(height)}" rx="{number(r)}"'
        )
        if look == "ghost":
            self.add(
                f'<rect {box} fill="none" stroke="{color(f"{hue}.300")}" stroke-width="1.6" '
                'stroke-dasharray="5 4"/>'
            )
            return
        if look == "hatch":
            self.add(
                f'<rect {box} fill="{self.hatch(hue)}" stroke="{color(f"{hue}.400")}" '
                'stroke-width="1.6"/>'
            )
            return
        if look == "glass":
            fill = self.linear([(0.0, f"{hue}.50", 0.95), (1.0, f"{hue}.100", 0.7)])
            self.add(
                f'<rect {box} fill="{fill}" stroke="{color(f"{hue}.200")}" stroke-width="1.5"/>'
            )
            return
        fill = self.linear([f"{hue}.{shifted(shade, -1)}", f"{hue}.{shifted(shade, 1)}"])
        self.add(f'<rect {box} fill="{fill}"{f" {self.lift(level)}" if level else ""}/>')
        if shade >= 300 and width > 14 and height > 14:
            q = max(3.0, r - 0.9)
            shine = self.linear([(0.0, "white", 0.6), (1.0, "white", 0.0)])
            self.add(
                f'<path d="M{number(x + 0.9)} {number(y + 0.9 + q)}a{number(q)} {number(q)} 0 0 1 '
                f"{number(q)} {number(-q)}H{number(x + width - 0.9 - q)}a{number(q)} {number(q)} "
                f'0 0 1 {number(q)} {number(q)}" fill="none" stroke="{shine}" stroke-width="1.6"/>'
            )

    def block(
        self,
        x: float,
        y: float,
        width: float,
        height: float,
        hue: Hue = "blue",
        shade: int = 500,
        *,
        depth: tuple[float, float] = (16, 9),
        look: Look = "solid",
    ) -> None:
        """Box seen from the front. Its face is exactly as large as given, so it shows values."""
        dx, dy = depth
        right, bottom = x + width, y + height
        side = [(right, y), (right + dx, y - dy), (right + dx, bottom - dy), (right, bottom)]
        lid = [(x, y), (x + dx, y - dy), (right + dx, y - dy), (right, y)]
        face = (
            f'<rect x="{number(x)}" y="{number(y)}" width="{number(width)}" '
            f'height="{number(height)}"'
        )
        if look == "ghost":
            edge = [(x, y), *lid[1:3], (right + dx, bottom - dy), (right, bottom), (x, bottom)]
            inner = path_data([(x, y), (right, y), (right, bottom)]) + path_data(side[:2])
            self.add(
                f'<path d="{path_data(edge, close=True)}{inner}" fill="{color(f"{hue}.50")}" '
                f'fill-opacity=".45" stroke="{color(f"{hue}.300")}" stroke-width="1.6" '
                'stroke-dasharray="6 5"/>'
            )
            return

        def tone(steps: int) -> str:
            return f"{hue}.{shifted(shade, steps)}"

        # The side reaches one pixel under the face. Edges that merely touch let the ground through.
        under = [(right - 1, y), *side, (right - 1, bottom)]
        fill = self.hatch(hue) if look == "hatch" else self.linear([tone(-1), tone(0)], 60)
        self.add(
            f'<path d="{path_data(under, close=True)}" fill="{self.linear([tone(1), tone(2)])}"/>'
            f'<path d="{path_data([*lid, (right, y + 1), (x, y + 1)], close=True)}" '
            f'fill="{color(tone(-2))}"/>{face} fill="{fill}"/>'
            f'<path d="M{number(x)} {number(y + 0.8)}H{number(right)}" stroke="#fff" '
            'stroke-opacity=".6" stroke-width="1.4"/>'
        )

    def road(
        self,
        path: Sequence[Point],
        width: Union[float, tuple[float, float]] = 30,
        hue: Hue = "blue",
        shade: int = 100,
        *,
        ghost: bool = False,
    ) -> None:
        """Flat road. Two widths make branches that leave a main road without a seam.

        A ghost is the rest of a way that nothing travels.
        """
        first, last = width if isinstance(width, tuple) else (width, width)
        left, right = band(path, first, last)
        edges = f"{path_data(left)}{path_data(right)}"
        if ghost:
            self.add(
                f'<path d="{edges}" fill="none" stroke="{color(f"{hue}.300")}" '
                'stroke-width="1.4" stroke-dasharray="5 5"/>'
            )
            return
        self.add(
            f'<path d="{path_data([*left, *right], close=True)}" fill="{color(f"{hue}.{shade}")}"/>'
            f'<path d="{edges}" fill="none" stroke="{color(f"{hue}.{shifted(shade, 1)}")}" '
            'stroke-width="1.4"/>'
        )

    def wire(
        self,
        path: Sequence[Point],
        tone: str = "blue.600",
        width: float = 3.5,
        *,
        dash: bool = False,
        head: bool = True,
        fade: bool = False,
    ) -> None:
        """Line or arrow. A dashed one is a relation, not a path that traffic takes."""
        whole, tip = length(path) or 1.0, width * 3.4
        body = cut(path, 0, max(0.0, 1 - tip * 0.7 / whole)) if head else list(path)
        paint = color(tone)
        stroke = paint
        if fade:
            name = TONES.get(tone, tone)
            stroke = self.linear(
                [(0.0, name, 0.0), (0.35, name, 0.75), (1.0, name, 1.0)], line=(path[0], path[-1])
            )
        dashes = f' stroke-dasharray="{number(width * 2.2)} {number(width * 1.8)}"' if dash else ""
        self.add(
            f'<path d="{path_data(body)}" fill="none" stroke="{stroke}" stroke-width="{width}" '
            f'stroke-linejoin="round" stroke-linecap="{"butt" if dash else "round"}"{dashes}/>'
        )
        if head:
            end, before = along(path, 1), along(path, 1 - tip / whole)
            angle = math.atan2(end.y - before.y, end.x - before.x)
            back = (end.x - math.cos(angle) * tip, end.y - math.sin(angle) * tip)
            wing = (-math.sin(angle) * width * 1.6, math.cos(angle) * width * 1.6)
            corners = [
                (end.x, end.y),
                (back[0] + wing[0], back[1] + wing[1]),
                (back[0] - wing[0], back[1] - wing[1]),
            ]
            self.add(
                f'<path d="{path_data(corners, close=True)}" fill="{paint}" stroke="{paint}" '
                'stroke-width="1.4" stroke-linejoin="round"/>'
            )

    def pointer(self, start: Point, end: Point, tone: str = "ink.400") -> None:
        """Thin line from a part to its label, with a ring at the part."""
        with self.on("front"):
            self.add(
                f'<path d="{path_data([start, end])}" fill="none" stroke="{color(tone)}" '
                f'stroke-width="1.5"/><circle cx="{number(start[0])}" cy="{number(start[1])}" '
                f'r="3.6" fill="#fff" stroke="{color(tone)}" stroke-width="1.6"/>'
            )

    def object(
        self,
        name: str,
        x: float,
        y: float,
        size: float,
        hue: Hue = "blue",
        shade: int = 500,
    ) -> None:
        """Drawn object from the kit, centered at a point."""
        template = drawn_objects()["glyphs"][name]
        shift = SHADES.index(shade) - SHADES.index(500)
        foot = template.get("foot")
        if foot:
            self.contact(
                x + size * (foot[1] / 100 - 0.5),
                y + size * (foot[0] / 100 - 0.5),
                size * foot[2] / 100,
                size * 0.075,
                0.26,
            )
        shadow = "" if foot else f" {self.lift(2)}"
        body = _TEMPLATE_PAINT.sub(
            lambda match: self._paint(match[1], match[2] or "", hue, shade, shift),
            template["svg"],
        )
        self.add(
            f'<g transform="translate({number(x - size / 2)} {number(y - size / 2)}) '
            f'scale({size / 100:.4f})"{shadow}>{body}</g>'
        )

    def _paint(self, kind: str, values: str, hue: str, shade: int, shift: int) -> str:
        """Fill in one open color of an object template."""
        if kind == "paper":
            return self.linear(["white", "ink.100"])
        if kind == "ball":
            return self.ball(hue, shade)
        if kind in ("c", "i"):
            return color(f"{hue if kind == 'c' else 'ink'}.{shifted(int(values), shift)}")
        if kind in ("f", "fi"):
            first, last, angle = values.split(",")
            family = hue if kind == "f" else "ink"
            tones = [f"{family}.{shifted(int(value), shift)}" for value in (first, last)]
            return self.linear(tones, float(angle))
        angle, *stops = values.split(";")
        gradient: list[Stop] = []
        for stop in stops:
            offset, tone, opacity = stop.split(" ")
            if tone.startswith("~."):
                tone = f"{hue}.{shifted(int(tone[2:]), shift)}"
            gradient.append((float(offset), tone, float(opacity)))
        return self.linear(gradient, float(angle))

    def mark(
        self, name: str, x: float, y: float, size: float, tone: str = "white", width: float = 9
    ) -> None:
        """Line drawing on the face of a part."""
        self.add(self.mark_markup(name, x, y, size, tone, width))

    @staticmethod
    def mark_markup(name: str, x: float, y: float, size: float, tone: str, width: float = 9) -> str:
        """Markup of a mark, for faces that are drawn in their own coordinates."""
        line, solid = drawn_objects()["marks"][name]
        ink = color(tone)
        body = f'<path d="{solid}" fill="{ink}"/>' if solid else ""
        if line:
            body += (
                f'<path d="{line}" fill="none" stroke="{ink}" stroke-width="{width}" '
                'stroke-linecap="round" stroke-linejoin="round"/>'
            )
        return (
            f'<g transform="translate({number(x - size / 2)} {number(y - size / 2)}) '
            f'scale({size / 100:.4f})">{body}</g>'
        )

    # ── Parts that tell a story ────────────────────────────────

    def awning(
        self,
        x: float,
        y: float,
        width: float,
        floor: float,
        hue: Hue = "blue",
        shade: int = 600,
        height: float = 24,
        posts: int = 1,
    ) -> None:
        """Roof on posts: how far support or protection reaches. Draw what stands below first."""
        count = max(3, round((width / 26 - 1) / 2) * 2 + 1)
        step, inset, bottom = width / count, min(10.0, width * 0.04), y + height
        with self.on("back"):
            shade_paint = self.linear(
                [(0.0, f"{hue}.200", 0.85), (0.6, f"{hue}.50", 0.75), (1.0, f"{hue}.50", 0.3)]
            )
            self.add(
                f'<path d="M{number(x + 10)} {number(bottom)}H{number(x + width - 10)}'
                f'V{number(floor)}H{number(x + 10)}Z" fill="{shade_paint}"/>'
            )
            for index in range(posts + 1):
                left = x + 9 + (width - 25) * index / posts
                self.brick(
                    left, bottom - 2, 7, floor - bottom + 2, hue, min(shade, 500), radius=2.5
                )

        def edge(index: int) -> str:
            return number(x + inset + index * (width - inset * 2) / count)

        stripes = ["", ""]
        for index in range(count):
            stripes[index % 2] += (
                f"M{edge(index)} {number(y)}H{edge(index + 1)}"
                f"L{number(x + (index + 1) * step)} {number(bottom)}"
                f"a{number(step / 2)} {number(min(9.0, step * 0.4))} 0 0 1 {number(-step)} 0Z"
            )
        gloss = self.linear(
            [
                (0.0, "white", 0.32),
                (0.3, "white", 0.0),
                (0.5, "ink.900", 0.0),
                (1.0, "ink.900", 0.15),
            ]
        )
        lighter = color(f"{hue}.{shifted(shade, -1)}")
        self.add(
            f'<g {self.lift(2)}><path d="{stripes[0]}" fill="{color(f"{hue}.{shade}")}"/>'
            f'<path d="{stripes[1]}" fill="{lighter}"/></g>'
            f'<path d="{"".join(stripes)}" fill="{gloss}"/>'
        )
        self.brick(
            x + inset - 4, y - 5, width - inset * 2 + 8, 8, hue, min(800, shade + 100), radius=4
        )

    def rain(self, box: tuple[float, float, float, float], hue: Hue = "violet") -> None:
        """Drops on everything that has no roof any more."""
        left, top, right, bottom = box
        self.moving.append(
            [(left - 22, top), (right, top), (right, bottom + 18), (left - 22, bottom + 18)]
        )
        # While a drop falls and fades, the next one comes from above to its place.
        falls = [(0.0, 1.0)]
        if self.phase:
            falls = [(self.phase, 1 - self.phase), (self.phase - 1, self.phase)]
        area = (right - left) * (bottom - top)
        for index, (x, y) in enumerate(scatter(max(8, int(area / 400)), box)):
            tone = f"{hue}.{(300, 400, 200)[index % 3]}"
            for part, shown in falls:
                at = (x - 15 * part, y + 42 * part)
                if self.phase and not top <= at[1] <= bottom:
                    continue
                with self.group(f'opacity="{number(shown)}"') if shown < 1 else nullcontext():
                    self.wire([at, (at[0] - 5, at[1] + 14)], tone, 2, head=False)

    def frame(
        self, x: float, y: float, width: float, height: float, title: str, hue: Hue = "blue"
    ) -> tuple[float, float, float, float]:
        """Thick frame around contents that change while the frame stays; returns the inside."""
        bezel, foot = 11.0, 40.0
        inside = (x + bezel, y + bezel, width - bezel * 2, height - bezel - foot)
        box = (
            f'x="{number(inside[0])}" y="{number(inside[1])}" width="{number(inside[2])}" '
            f'height="{number(inside[3])}" rx="7"'
        )
        self.brick(x, y, width, height, hue, 600, radius=15, level=2)
        inner = self.linear(
            [(0.0, f"{hue}.600", 0.3), (0.05, f"{hue}.300", 0.16), (0.14, "white", 0.0)]
        )
        self.add(f'<rect {box} fill="#fff"/><rect {box} fill="{inner}"/>')
        self.label(
            x + width / 2,
            y + height - foot / 2 + 1,
            title,
            width=width - 16,
            tone="white",
            lines=1,
            size=17,
            grow="both",
        )
        return inside

    def sieve(self, x: float, y: float, road: float, height: float, hue: Hue = "blue") -> None:
        """Net across a road. Draw the road and what is caught first, what passes afterwards."""
        wide, up = road * 1.2, road + 8
        left, top = x - wide / 2, y + up / 2 - height * 0.52

        def at(across: float, down: float) -> Point:
            return left + wide * across, top - up * across + height * down

        columns, rows = max(2, round(wide / 19)), max(3, round(height / 19))
        net = [path_data([at(i / columns, 0), at(i / columns, 1)]) for i in range(1, columns)]
        net += [path_data([at(0, i / rows), at(1, i / rows)]) for i in range(1, rows)]
        quad = path_data([at(0, 0), at(1, 0), at(1, 1), at(0, 1)], close=True)
        for across in (1, 0):
            foot_x, foot_y = at(across, 1)
            self.contact(foot_x + 4, foot_y + 5, 20, 5, 0.3)
            self.brick(foot_x - 11, foot_y - 1, 22, 7, "ink", 600, radius=3)
        glass = self.linear([(0.0, f"{hue}.100", 0.5), (1.0, f"{hue}.200", 0.35)])
        rim = self.linear([f"{hue}.600", f"{hue}.800"])
        self.add(
            f'<path d="{quad}" fill="{glass}"/><path d="{"".join(net)}" fill="none" '
            f'stroke="{color(f"{hue}.500")}" stroke-width="2.6"/>'
            f'<path d="{quad}" fill="none" stroke="{rim}" stroke-width="8.5" '
            'stroke-linejoin="round"/>'
        )
        # The road behind the net is drawn again in front of it; only then it runs through the net.
        half = road / 2
        run, end = half * wide / up, x + wide / 2 + 10
        out = [(x - run, y + half), (x + run, y - half), (end, y - half), (end, y + half)]
        norm = math.hypot(wide, up)
        shadow = self.linear(
            [(0.0, "ink.900", 0.15), (1.0, "ink.900", 0.0)],
            line=((x, y), (x + up / norm * 9, y + wide / norm * 9)),
        )
        self.add(
            f'<path d="{path_data(out, close=True)}" fill="{color(f"{hue}.100")}"/>'
            f'<path d="{path_data(out, close=True)}" fill="{shadow}"/>'
            f'<path d="{path_data(out[1:3])}{path_data([out[0], out[3]])}" fill="none" '
            f'stroke="{color(f"{hue}.200")}" stroke-width="1.4"/>'
        )

    def lens(self, x: float, y: float, r: float, source: Point, spot: float) -> str:
        """Magnifying glass over a spot; returns the clip attribute of what is seen inside."""
        away = math.hypot(x - source[0], y - source[1]) or 1.0
        ux, uy = (x - source[0]) / away, (y - source[1]) / away
        cos = min(1.0, max(-1.0, (r - spot) / away))
        sin = math.sqrt(1 - cos * cos)
        sides = [(ux * cos - uy * sin * s, uy * cos + ux * sin * s) for s in (1, -1)]
        beam = [
            (source[0] + sides[0][0] * spot, source[1] + sides[0][1] * spot),
            (x + sides[0][0] * r, y + sides[0][1] * r),
            (x + sides[1][0] * r, y + sides[1][1] * r),
            (source[0] + sides[1][0] * spot, source[1] + sides[1][1] * spot),
        ]
        light = self.linear(
            [(0.0, "blue.300", 0.6), (1.0, "blue.200", 0.22)], line=(source, (x, y))
        )
        circle = f'<circle cx="{number(x)}" cy="{number(y)}" r="{number(r)}"'
        self.add(
            f'<path d="{path_data(beam, close=True)}" fill="{light}"/>'
            f'<circle cx="{number(source[0])}" cy="{number(source[1])}" r="{number(spot)}" '
            f'fill="#fff" fill-opacity=".3" stroke="{color("blue.500")}" stroke-width="2.6"/>'
        )
        diagonal = math.sqrt(0.5)

        def handle(start: float, end: float, width: float, paint: str, cap: str) -> str:
            ends = [(x + diagonal * r * k, y + diagonal * r * k) for k in (start, end)]
            return (
                f'<path d="{path_data(ends)}" stroke="{paint}" stroke-width="{number(width)}" '
                f'stroke-linecap="{cap}"/>'
            )

        grip = self.linear(["ink.500", "ink.700"])
        self.add(
            f"<g {self.lift(2)}>{handle(1.02, 1.3, r * 0.13, color('ink.600'), 'butt')}"
            f"{handle(1.28, 1.62, r * 0.22, grip, 'round')}{circle} fill=\"#fff\"/></g>"
            f'{circle} fill="{self.linear(["blue.50", "blue.100"])}"/>'
        )
        with self.on("front"):
            rim = self.linear(["ink.400", "ink.700"], 60)
            arc = [
                (x + math.cos(a) * r * 0.82, y + math.sin(a) * r * 0.82)
                for a in (3.4 + step * 0.1 for step in range(9))
            ]
            self.add(
                f'{circle} fill="none" stroke="{rim}" stroke-width="{number(max(6, r * 0.11))}"/>'
                f'<path d="{path_data(arc)}" fill="none" stroke="#fff" stroke-opacity=".85" '
                f'stroke-width="{number(max(3, r * 0.06))}" stroke-linecap="round"/>'
            )
        return self.clip(f"{circle}/>")
