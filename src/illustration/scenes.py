"""Draws a scene: one function per verb, all on a canvas that is 600 units wide.

An article shows the picture at about that width, a phone at half of it. Hence few objects, large
labels, and one line for the condition that decides. Positions follow from the number of entries;
whether every label fits is checked when it is written.
"""

from __future__ import annotations

import math
from typing import Any, Callable, Protocol, Sequence

from src.i18n.labels import get_labels
from src.illustration.canvas import LABEL_SIZE, Canvas, Hue, Look, color
from src.illustration.geometry import Path, Point, curve, cut, number
from src.illustration.isometric import Stage
from src.illustration.models import (
    CopyScene,
    DatesScene,
    EndScene,
    FilterScene,
    FitScene,
    GrowthScene,
    InsightScene,
    LayersScene,
    RetentionScene,
    Route,
    RouteScene,
    Scene,
    SplitScene,
    State,
    SwapScene,
    Thing,
    parse_date,
)

WIDTH = 600

# The drawn object and the mark on the face of a box that stand for a kind of thing.
OBJECTS: dict[str, tuple[str, str]] = {
    "app": ("window", "code"),
    "server": ("rack", "bars"),
    "database": ("db", "db"),
    "disk": ("disk", "db"),
    "container": ("package", "folder"),
    "function": ("bolt", "bolt"),
    "network": ("router", "graph"),
    "internet": ("globe", "globe"),
    "cloud": ("cloud", "globe"),
    "datacenter": ("building", "bars"),
    "user": ("person", "user"),
    "agent": ("robot", "spark"),
    "ai_model": ("spark", "spark"),
    "chip": ("chip", "bars"),
    "key": ("key", "key"),
    "lock": ("lock", "lock"),
    "certificate": ("cert", "shield"),
    "shield": ("shield", "shield"),
    "identity": ("idcard", "user"),
    "document": ("doc", "doc"),
    "table": ("table", "table"),
    "folder": ("folder", "folder"),
    "library": ("book", "code"),
    "checklist": ("checklist", "text"),
    "code": ("code", "code"),
    "chart": ("chart", "chart"),
    "gauge": ("gauge", "chart"),
    "alert": ("bell", "bell"),
    "message": ("chat", "text"),
    "question": ("ask", "text"),
    "mail": ("mail", "mail"),
    "clock": ("clock", "clock"),
    "calendar": ("calendar", "table"),
    "cost": ("coin", "money"),
    "search": ("lens", "lens"),
    "settings": ("gear", "gear"),
    "tool": ("wrench", "gear"),
    "connector": ("plug", "link"),
    "link": ("link", "link"),
    "filter": ("funnel", "text"),
    "threat": ("threat", "alert"),
    "laptop": ("laptop", "code"),
    "test": ("flask", "check"),
    "sync": ("sync", "sync"),
    "trash": ("trash", "cross"),
}
HUES: dict[State, Hue] = {"existing": "ink", "new": "blue", "limited": "violet"}
TONES: dict[State, str] = {"existing": "ink", "new": "blue", "limited": "violet"}

Labels = dict[str, str]


class _Named(Protocol):
    name: str
    note: str
    state: State


def draw(scene: Scene, language: str, prefix: str = "scene", phase: float = 0.0) -> Canvas:
    """Draw a scene; ``Canvas.check()`` tells afterwards whether everything fits.

    ``phase`` is the moment of its motion, see :class:`Canvas`; the text never moves.
    """
    canvas = Canvas(WIDTH, 0, prefix, language, phase)
    paint: Callable[[Canvas, Any, Labels], float] = _PAINTERS[scene.kind]
    bottom = paint(canvas, scene, get_labels(language)) + 8
    if scene.limit:
        bottom = _limit(canvas, scene.limit, bottom + 6)
    canvas.height = math.ceil(bottom)
    return canvas


def date_words(value: str, labels: Labels) -> str:
    """Date as it is written in the report language."""
    day = parse_date(value)
    if day is None:
        return value
    key = "scene_date" if len(value.strip()) > 7 else "scene_month"
    return labels[key].format(year=day.year, month=day.month, day=day.day, name=day.strftime("%b"))


def _limit(canvas: Canvas, text: str, top: float) -> float:
    """The deciding condition as the last line; returns the lower edge of the picture."""
    size, room = LABEL_SIZE - 1.5, WIDTH - 76.0
    wide = min(room, canvas.text_width(text, size))
    left = (WIDTH - wide - 32) / 2
    _, bottom = canvas.label(
        left + 30, top, text, width=room, align="start", tone="violet", size=size
    )
    canvas.object("warning", left + 10, top + size * 0.63, 22, "violet")
    return bottom + 6


def _object(canvas: Canvas, thing: Thing, x: float, y: float, size: float) -> None:
    hue = HUES[thing.state]
    canvas.object(OBJECTS[thing.object][0], x, y, size, hue, 400 if hue == "ink" else 500)


def _name(canvas: Canvas, entry: _Named, x: float, y: float, width: float, **options: Any) -> float:
    """Write name and note of an entry in the tone of its state; returns the lower edge."""
    return canvas.label(
        x, y, entry.name, entry.note, width=width, tone=TONES[entry.state], **options
    )[1]


def _apart(
    canvas: Canvas, entries: Sequence[_Named], width: float, least: float, detail_lines: int = 2
) -> float:
    """Distance between labels that stand one below the other, so that none touches the next."""
    heights = [canvas.label_height(item.name, item.note, width, detail_lines) for item in entries]
    return max(least, max(heights) + 10)


def _cube(
    canvas: Canvas, x: float, floor: float, size: float, hue: Hue, shade: int, look: Look = "solid"
) -> None:
    """Workload that stands on a floor line."""
    stage = Stage(canvas, x, floor - size / 2 - 2)
    stage.app(-size / 2, -size / 2, 0, size, hue, shade, look=look)


# ── Support ends ───────────────────────────────────────────────


def _end(canvas: Canvas, scene: EndScene, labels: Labels) -> float:
    left, right, ends = 118.0, 592.0, 344.0
    runs_on = scene.afterwards == "runs_unsupported"

    # What ends: under a roof until the date, in the rain or gone afterwards.
    roof, floor = 60.0, 150.0
    canvas.brick(left - 6, floor, (right if runs_on else ends) - left + 6, 8, "ink", 200, radius=4)
    for x in (left + 60, left + 148):
        _cube(canvas, x, floor, 27, "ink", 500)
    if runs_on:
        canvas.rain((ends + 14, roof - 2, right, floor - 18))
    for x in (ends + 72, ends + 178):
        _cube(canvas, x, floor, 27, "violet", 400, "solid" if runs_on else "ghost")
    if not runs_on:
        canvas.object("cross", ends + 125, floor - 26, 32, "violet")
    canvas.awning(left, roof, ends - left, floor, "blue", 600, posts=2)
    canvas.label(6, 114, scene.ending, width=left - 20, align="start", lines=3, grow="both")
    aside: dict[str, Any] = {"width": right - ends - 14, "align": "start", "tone": "violet"}
    canvas.label(ends + 12, 4, scene.consequence, **aside)
    canvas.wire([(ends, 30), (ends, floor + 30)], "violet.500", 2.6, head=False)
    words = labels["scene_support_ends" if runs_on else "scene_service_ends"]
    date = date_words(scene.end_date, labels)
    _, bottom = canvas.label(ends + 12, floor + 13, words.format(date=date), lines=1, **aside)
    if not scene.successor:
        if scene.move:
            room = ends - left - 12
            tone: dict[str, Any] = {"align": "start", "tone": "blue"}
            bottom = max(bottom, canvas.label(left, floor + 13, scene.move, width=room, **tone)[1])
        return bottom

    # What replaces it: under a roof that reaches further.
    roof, floor = 208.0, 294.0
    first, last = parse_date(scene.end_date), parse_date(scene.successor_until)
    known = first is not None and last is not None and last > first
    end = 566.0 if known else right
    canvas.brick(left - 6, floor, right - left + 6, 8, "ink", 200, radius=4)
    _cube(canvas, left + 60, floor, 29, "blue", 500)
    canvas.awning(left, roof, end - left, floor, "blue", 400)
    canvas.label(
        6, 262, scene.successor, width=left - 20, align="start", tone="blue", lines=3, grow="both"
    )
    canvas.wire([(left + 60, 166), (left + 60, floor - 60)], "blue.700", 4)
    if scene.move:
        room = end - left - 122
        canvas.label(
            left + 98, 267, scene.move, width=room, align="start", tone="blue", grow="both"
        )
    if not known:
        return floor + 10
    canvas.wire([(end, roof - 14), (end, floor + 28)], "blue.600", 2.6, head=False)
    until = labels["scene_until"].format(date=date_words(scene.successor_until, labels))
    return canvas.label(end - 10, floor + 12, until, width=300, align="end", tone="blue", lines=1)[
        1
    ]


# ── A limit grows ──────────────────────────────────────────────


def _growth(canvas: Canvas, scene: GrowthScene, labels: Labels) -> float:
    base, tallest = 206.0, 146.0
    step = (WIDTH - 40) / len(scene.amounts)
    wide = min(104.0, step * 0.5)
    largest = max(entry.value for entry in scene.amounts)
    tops: list[Point] = []
    widths: list[float] = []
    bottom = base
    for index, entry in enumerate(scene.amounts):
        middle = 20 + step * (index + 0.5)
        height = max(5.0, tallest * entry.value / largest)
        hue = HUES[entry.state]
        shade = 300 if hue == "ink" else 500
        canvas.contact(middle + 6, base + 3, wide * 0.72, 8, 0.24)
        canvas.block(middle - wide / 2 - 8, base - height, wide, height, hue, shade)
        tops.append((middle, base - height))
        above, tone = base - height - 17, TONES[entry.state]
        widths.append(_value(canvas, middle, above, entry.value, scene.unit, tone, step - 12))
        bottom = max(bottom, _name(canvas, entry, middle, base + 11, step - 12))
    states = [entry.state for entry in scene.amounts]
    for index, ((x, y), (next_x, next_y)) in enumerate(zip(tops, tops[1:])):
        # The former level, and from there the way up or down. Without a change there is no arrow.
        if states[index : index + 2] == ["existing", "new"] and abs(y - next_y) > 34:
            edge = next_x - wide / 2 - 14
            canvas.wire([(x + wide / 2 + 14, y), (edge, y)], "ink.300", 2, dash=True, head=False)
            sign = 1 if y > next_y else -1
            # The way down passes the number above the lower column.
            at = edge - 12 if sign > 0 else min(edge - 12, next_x - widths[index + 1] / 2 - 14)
            canvas.wire([(at, y - 4 * sign), (at, next_y + 4 * sign)], "blue.500", 4)
    return bottom


def _value(
    canvas: Canvas, x: float, y: float, value: float, unit: str, tone: str, room: float
) -> float:
    """Large number with its unit, centered above a point; returns its width."""
    figure, small = f"{value:,.10g}", 16.0
    rest = canvas.text_width(unit, small) + 5 if unit else 0.0
    size = 28.0 if canvas.text_width(figure, 28.0) + rest < 150 else 21.0
    wide = canvas.text_width(figure, size)
    left = x - (wide + rest) / 2
    canvas.plain(left, y, figure, size, tone, "start")
    if unit:
        canvas.plain(left + wide + 5, y, unit, small, tone, "start")
    if wide + rest > room:
        canvas.problems.append(f'"{figure} {unit}" is too long for its place; shorten the unit.')
    return wide + rest


# ── Traffic takes a route ──────────────────────────────────────


def _route(canvas: Canvas, scene: RouteScene, labels: Labels) -> float:
    count = len(scene.routes)
    left, right, size = 62.0, WIDTH - 62.0, 78.0
    middle = {1: 86.0, 2: 160.0, 3: 204.0}[count]
    spread: tuple[float, ...] = {1: (0.0,), 2: (-66.0, 66.0), 3: (-118.0, 0.0, 118.0)}[count]
    bottom = 0.0
    # The new way lies on top where the ways part.
    for index in sorted(range(count), key=lambda item: scene.routes[item].state == "new"):
        route, y = scene.routes[index], middle + spread[index]
        path: Path = [(left + 24, y), (right - 24, y)]
        if spread[index]:
            path = [
                *curve([(left + 24, middle), (left + 128, y)]),
                *curve([(right - 128, y), (right - 24, middle)]),
            ]
        _way(canvas, route, path, y)
        bottom = max(bottom, _way_label(canvas, route, y, index == 0, count == 1))
    for thing, x in ((scene.start, left), (scene.destination, right)):
        with canvas.on("front"):
            _object(canvas, thing, x, middle, size)
        bottom = max(bottom, _name(canvas, thing, x, middle + size / 2 + 8, 118))
    return bottom


def _stations(route: Route) -> tuple[float, ...]:
    places: tuple[tuple[float, ...], ...] = (
        (),
        (300.0,),
        (238.0, 362.0),
        (190.0, 300.0, 410.0),
    )
    return places[len(route.through)]


def _way(canvas: Canvas, route: Route, path: Path, y: float) -> None:
    """Road from start to destination, with what it passes; nothing gets through a closed one."""
    hue, places = HUES[route.state], _stations(route)
    spots = [(x, y) for x in places]
    closed = route.state == "limited"
    barrier = 0  # of a closed way: what is marked as limited, or the last thing it passes
    if closed:
        states = [thing.state for thing in route.through]
        barrier = states.index("limited") if "limited" in states else len(places) - 1
        stop = places[barrier] if places else 300.0
        share = (stop - path[0][0]) / (path[-1][0] - path[0][0])
        canvas.road(cut(path, share, 1), 26, hue, ghost=True)
        canvas.road(cut(path, 0, share), 26, hue)
        end = share - (0.1 if places else 0.055)
        queue = max(0.12, end - 0.2)  # what arrives there piles up
        look: dict[str, Any] = {"r": 6.5, "hue": hue, "shade": 400, "avoid": spots}
        if queue > 0.3:
            canvas.beads(path, gap=46, start=0.12, end=queue - 0.08, trail=20, **look)
        canvas.beads(path, gap=20, start=queue, end=end, **look)
    else:
        canvas.road(path, 26, hue)
        shade = 400 if hue == "ink" else 500
        canvas.beads(
            path, gap=46, start=0.09, end=0.93, trail=20, r=6.5, hue=hue, shade=shade, avoid=spots
        )
    for thing, x in zip(route.through, places):
        ring = HUES[thing.state]
        canvas.contact(x + 2, y + 29, 28, 7, 0.3)
        canvas.add(
            f'<circle cx="{number(x)}" cy="{number(y)}" r="29" fill="#fff" '
            f'stroke="{color(f"{ring}.300")}" stroke-width="2.4"/>'
        )
        canvas.object(OBJECTS[thing.object][0], x, y, 37, ring, 400 if ring == "ink" else 500)
    if closed:
        x, up = (places[barrier] + 21, 21) if places else (300.0, 0)
        canvas.object("cross", x, y - up, 26, "violet")


def _way_label(canvas: Canvas, route: Route, y: float, above: bool, alone: bool) -> float:
    """Name of a way and of what it passes; returns the lower edge."""
    places, tone = _stations(route), TONES[route.state]
    edge = 36 if places else 21
    if alone:
        canvas.label(300, y - edge, route.name, route.note, width=420, tone=tone, grow="up")
        room = {0: 0.0, 1: 230.0, 2: 122.0, 3: 106.0}[len(places)]
        lower = [_name(canvas, thing, x, y + 38, room) for thing, x in zip(route.through, places)]
        return max(lower, default=y)
    names = " → ".join(thing.name for thing in route.through if thing.name not in route.name)
    title = f"{route.name}: {names}" if names else route.name
    notes = dict.fromkeys([route.note, *(thing.note for thing in route.through)])
    return canvas.label(
        300,
        y - edge if above else y + edge,
        title,
        " · ".join(note for note in notes if note and note not in title),
        width=330,
        tone=tone,
        grow="up" if above else "down",
    )[1]


# ── A stream is divided ────────────────────────────────────────


def _split(canvas: Canvas, scene: SplitScene, labels: Labels) -> float:
    count, hub, end = len(scene.targets), 226.0, 398.0
    room = WIDTH - end - 64
    row = _apart(canvas, scene.targets, room, {2: 104.0, 3: 84.0, 4: 72.0, 5: 64.0}[count])
    middle = 14 + row * count / 2
    trunk = min(44.0, 14.0 * count)
    share = trunk / count
    canvas.road([(66, middle), (hub, middle)], trunk)
    canvas.beads([(66, middle), (hub, middle)], gap=30, start=0.3, end=0.84, trail=18)
    for index, target in enumerate(scene.targets):
        y, limited = 14 + row * (index + 0.5), target.state == "limited"
        hue = "blue" if scene.division == "new" and not limited else HUES[target.state]
        shade = 500 if hue == "blue" else 400
        path = curve([(hub - 1, middle + share * (index - (count - 1) / 2)), (end, y)])
        canvas.road(path, (share, 22), hue)
        if limited:
            canvas.beads(path, gap=17, start=0.6, end=0.84, r=6, hue=hue, shade=shade)
        else:
            canvas.beads(path, gap=44, start=0.2, end=0.84, trail=18, r=6.5, hue=hue, shade=shade)
        with canvas.on("front"):
            _object(canvas, target, end + 26, y, 46)
            if limited:
                canvas.object("cross", end + 3, y - 14, 20, "violet")
        _name(canvas, target, end + 60, y, room, align="start", grow="both")
    with canvas.on("front"):
        _object(canvas, scene.source, 60, middle, 80)
        canvas.object("gear", hub, middle, 46, "blue")
    lower = _name(canvas, scene.source, 60, middle + 48, 114)
    canvas.label(166, middle - trunk / 2 - 10, scene.rule, width=170, tone="blue", grow="up")
    return max(14 + row * count, lower)


# ── A copy elsewhere ───────────────────────────────────────────


def _copy(canvas: Canvas, scene: CopyScene, labels: Labels) -> float:
    failed = bool(scene.failure)
    if len(scene.copies) > 1:
        return _copies(canvas, scene, failed)
    copy = scene.copies[0]
    size, top = 128.0, 84.0 if failed else 58.0
    home, away = Stage(canvas, 150, top), Stage(canvas, 446, top)
    path = [home.at(size / 2, size / 2), away.at(size / 2, size / 2)]
    _transfer(canvas, copy, path, 0.38, 0.62)
    _site(canvas, home, scene.original, size, failed)
    _site(canvas, away, copy, size)
    canvas.label(298, path[0][1] - 16, scene.how, width=112, tone="blue", grow="up")
    if failed:
        canvas.object("bolt", 76, top + 6, 46, "violet")
        canvas.label(WIDTH / 2, 4, scene.failure, width=570, tone="violet")
    low = top + size + 12
    return max(_name(canvas, scene.original, 150, low, 236), _name(canvas, copy, 446, low, 236))


def _copies(canvas: Canvas, scene: CopyScene, failed: bool) -> float:
    """Original on the left and its copies one below the other, each with a way of its own."""
    count, column, top = len(scene.copies), 404.0, 34.0
    size, small = 108.0, {2: 76.0, 3: 66.0, 4: 60.0}[count]
    alike = len({(entry.name, entry.note, entry.state) for entry in scene.copies}) == 1
    x = column + small + (22 if alike else 4)
    row = {2: 116.0, 3: 98.0, 4: 88.0}[count]
    if not alike:
        row = _apart(canvas, scene.copies, WIDTH - x - 4, row)
    middle = top + row * count / 2
    home = Stage(canvas, 128, middle - size / 2)
    levels = [top + row * (index + 0.5) for index in range(count)]
    for y, entry in zip(levels, scene.copies):
        path = curve([home.at(size / 2, size / 2), (column, y)])
        _transfer(canvas, entry, path, 0.36, 0.76)
    _site(canvas, home, scene.original, size, failed)
    options: dict[str, Any] = {"align": "start", "grow": "both"}
    for y, entry in zip(levels, scene.copies):
        _site(canvas, Stage(canvas, column, y - small / 2), entry, small)
        if not alike:
            _name(canvas, entry, x, y + 4, WIDTH - x - 4, **options)
    if alike:  # one name beside a bracket around all of them
        first, last = levels[0] - 16, levels[-1] + 20
        bracket = [(x - 18, first), (x - 10, first), (x - 10, last), (x - 18, last)]
        canvas.wire(bracket, "ink.300", 2, head=False)
        _name(canvas, scene.copies[0], x, (first + last) / 2, WIDTH - x - 4, **options)
    canvas.label(128, middle - size / 2 - 44, scene.how, width=236, tone="blue", grow="up")
    lower = _name(canvas, scene.original, 128, middle + size / 2 + 12, 220)
    if failed:
        canvas.object("bolt", 58, middle - size / 2 + 2, 40, "violet")
        lower = canvas.label(128, lower + 6, scene.failure, width=240, tone="violet")[1]
    return max(lower, top + row * count)


def _transfer(canvas: Canvas, entry: Thing, path: Path, start: float, end: float) -> None:
    """Way that the data takes to a copy."""
    hue = HUES[entry.state]
    shade = 500 if hue == "blue" else 400
    canvas.road(path, 20, hue)
    canvas.beads(path, gap=30, start=start, end=end, trail=16, r=6, hue=hue, shade=shade)


def _site(canvas: Canvas, stage: Stage, entry: Thing, size: float, failed: bool = False) -> None:
    """Platform with the workload or data that is there."""
    stage.slab(0, 0, 0, size, size, 9, "ink", 300 if failed else 50, r=size * 0.13)
    hue = HUES[entry.state]
    shade = 400 if hue == "violet" else 500
    look: Look = "ghost" if failed or entry.state == "limited" else "solid"
    middle, scale, kind = size / 2, size / 132, entry.object
    if kind in ("database", "disk", "table", "document", "folder"):
        stage.cylinder(middle, middle, 9, 27 * scale, 54 * scale, hue, shade, look=look)
    elif kind in ("server", "datacenter", "network", "chip"):
        half = 25 * scale
        stage.server(middle - half, middle - half, 9, half * 2, 72 * scale, hue, shade, look=look)
    else:
        half = 27 * scale
        mark = OBJECTS[kind][1]
        stage.app(middle - half, middle - half, 9, half * 2, hue, shade, look=look, mark=mark)


# ── Something is filtered ──────────────────────────────────────


def _filter(canvas: Canvas, scene: FilterScene, labels: Labels) -> float:
    y, road, net = 112.0, 46.0, 300.0
    way: Path = [(10, y), (WIDTH - 10, y)]
    canvas.road(way, road)
    first, last = 0.05, 0.34
    canvas.beads(way, gap=62, start=first, end=last, trail=22, r=8)
    # They keep the distance of the beads, and the first one arrives where the net holds one.
    canvas.threats([(78.0, y - 1), (162.0, y - 1)], (WIDTH - 20) * (last - first) / 2)
    caught = net - road * 0.6 - 21
    canvas.bead(caught, y - 3, 13, "violet", 500, spike=True)
    canvas.sieve(net, y, road, 128)
    canvas.beads(way, gap=54, start=0.6, end=0.96, trail=22, r=8)
    canvas.label(
        net - 40,
        y - road / 2 - 12,
        scene.gate.name,
        scene.gate.note,
        width=252,
        align="end",
        tone="blue",
        lines=2,
        detail_lines=1,
        grow="up",
    )
    canvas.pointer((caught, y + 12), (caught - 8, y + 42), "violet.400")
    lower = max(
        canvas.label(net - 42, y + 45, scene.stopped, width=246, align="end", tone="violet")[1],
        canvas.label(net + 56, y + 36, scene.passes, width=236, align="start")[1],
        y + 98,
    )
    if not scene.unchecked:
        return lower
    low = lower + 20
    past: Path = [(10, low), (WIDTH - 10, low)]
    canvas.road(past, 22, "ink")
    canvas.beads(past, gap=58, start=0.05, end=0.95, trail=18, r=6, hue="ink", shade=400)
    return canvas.label(300, low + 16, scene.unchecked, width=560)[1]


# ── The content is exchanged ───────────────────────────────────


def _swap(canvas: Canvas, scene: SwapScene, labels: Labels) -> float:
    _, top = canvas.label(300, 4, scene.by, width=560)
    count = 3 if scene.holds == "several" else 1
    x, y, wide, high = 214.0, top + 10, 172.0, 212.0 if count > 1 else 172.0
    left, upper, across, down = canvas.frame(x, y, wide, high, scene.stays)
    row = (down - 16) / count
    rows = [upper + 8 + row * index for index in range(count)]
    if count == 1:
        canvas.brick(left + 22, rows[0] + 4, across - 44, row - 8, "blue", 100, radius=7)
        middle = (left + across / 2, rows[0] + row / 2)
        canvas.object(OBJECTS[scene.incoming.object][0], *middle, 66, "blue")
    for index, start in enumerate(rows if count > 1 else []):
        thing = scene.outgoing if index else scene.incoming
        hue: Hue = "ink" if index else "blue"
        shade = 300 if index else 500
        level = 0 if index else 1
        canvas.brick(left + 22, start + 4, across - 44, row - 8, hue, shade, radius=7, level=level)
        canvas.mark(OBJECTS[thing.object][1], left + across / 2, start + row / 2, row * 0.56)
    canvas.wire(curve([(134, y + 76), (left + 16, rows[0] + row / 2)]), "blue.600", 4.5)
    leaving = curve([(x + wide + 6, rows[-1] + row / 2), (468, y + 108)])
    canvas.wire(leaving, "ink.400", 3.5, dash=True)
    canvas.object(OBJECTS[scene.incoming.object][0], 86, y + 74, 78, "blue")
    canvas.object(OBJECTS[scene.outgoing.object][0], 516, y + 106, 72, "ink", 400)
    new, old = scene.incoming, scene.outgoing
    return max(
        canvas.label(86, y + 122, new.name, new.note, width=166, tone="blue")[1],
        canvas.label(514, y + 152, old.name, old.note, width=166, tone="muted")[1],
        y + high + 10,
    )


# ── Something becomes visible ──────────────────────────────────


def _insight(canvas: Canvas, scene: InsightScene, labels: Labels) -> float:
    count = len(scene.visible)
    space = _apart(canvas, scene.visible, 190, min(66.0, 224 / count), detail_lines=1)
    middle = max(112.0, space * count / 2)
    source, center, r = (86.0, middle - 8), (270.0, middle), 98.0
    canvas.object(OBJECTS[scene.subject.object][0], *source, 104, "ink", 400)
    clip = canvas.lens(*center, r, source, 38)
    gap = min(44.0, 148 / count)
    ends: list[Point] = []
    with canvas.group(clip):
        for index, entry in enumerate(scene.visible):
            away = gap * (index - (count - 1) / 2)
            half = math.sqrt(r * r - (abs(away) + 11) ** 2) - 18
            hue = HUES[entry.state]
            shade = 300 if hue == "ink" else 500
            top = center[1] + away - 11
            canvas.brick(center[0] - half, top, half * 2, 22, hue, shade, radius=6)
            ends.append((center[0] + half - 12, center[1] + away))
    for index, (entry, start) in enumerate(zip(scene.visible, ends)):
        y = center[1] + space * (index - (count - 1) / 2)
        canvas.pointer(start, (398, y), "ink.300")
        _name(canvas, entry, 406, y, 190, align="start", grow="both", detail_lines=1)
    lower = max(_name(canvas, scene.subject, source[0], middle + 58, 158), middle + 124)
    if not scene.hidden:
        return lower
    left = (WIDTH - min(500.0, canvas.text_width(scene.hidden, LABEL_SIZE)) - 40) / 2
    canvas.brick(left, lower + 9, 30, 18, "violet", 400, look="ghost", radius=5)
    options: dict[str, Any] = {"width": 510, "align": "start", "tone": "violet", "lines": 1}
    return canvas.label(left + 40, lower + 6, scene.hidden, **options)[1]


# ── Layers ─────────────────────────────────────────────────────


def _layers(canvas: Canvas, scene: LayersScene, labels: Labels) -> float:
    count = len(scene.layers)
    gap = {3: 58.0, 4: 50.0, 5: 46.0}[count]
    size, thick = 150.0, 13.0
    top = gap * (count - 1) + thick + 8
    stage = Stage(canvas, 152, top)
    for index, entry in enumerate(reversed(scene.layers)):
        hue = HUES[entry.state]
        solid = stage.slab(
            0,
            0,
            index * gap,
            size,
            size,
            thick,
            hue,
            {"ink": 200, "blue": 500, "violet": 300}[hue],
            r=16,
            look="hatch" if entry.state == "limited" else "solid",
            shadow=index == 0,
        )
        x, y = solid.right_corner[0] - 6, solid.right_corner[1] + 4
        canvas.pointer((x, y), (318, y), "ink.300")
        _name(canvas, entry, 326, y, 270, align="start", grow="both", lines=1, detail_lines=1)
    return top + size + 12


# ── Something fits ─────────────────────────────────────────────

_KEYS = (
    "M-22 0H22A22 22 0 0 1 -22 0Z",
    "M-20 0V18q0 4 4 4H16q4 0 4 -4V0Z",
    "M-24 0L0 25L24 0Z",
    "M-22 0V21H-7V0ZM7 0V21H22V0Z",
)


def _fit(canvas: Canvas, scene: FitScene, labels: Labels) -> float:
    count = len(scene.parts)
    blocked = any(part.state == "limited" for part in scene.parts)
    left, wide, high, deep = 14.0, WIDTH - 44.0, 66.0, 62.0
    base = 176.0 if blocked else 152.0
    step = wide / count
    body = min(108.0, step - 24)
    canvas.contact(300, base + deep + 4, wide / 2 + 20, 11, 0.26)
    canvas.block(left, base, wide, deep, "blue", 600)
    for index, part in enumerate(scene.parts):
        x, hue = left + step * (index + 0.5), HUES[part.state]
        shade = {"existing": 300, "new": 500, "limited": 400}[part.state]
        paint: Hue = "blue" if part.state == "existing" else hue
        up = 30.0 if part.state == "limited" else 0.0
        socket, plug = _KEYS[index % 4], _KEYS[(index + (1 if up else 0)) % 4]
        for key, y, tone in ((socket, base, "blue.900"), (plug, base - up - 1, f"{paint}.{shade}")):
            canvas.add(
                f'<path d="{key}" transform="translate({number(x)} {number(y)})" '
                f'fill="{color(tone)}"/>'
            )
        canvas.block(x - body / 2, base - up - high, body, high, paint, shade, depth=(13, 8))
        canvas.mark(OBJECTS[part.object][1], x, base - up - high / 2, 38, width=8)
        if part.state != "existing":
            badge = "cross" if up else "check"
            canvas.object(badge, x + body / 2 + 3, base - up - high - 2, 25, hue)
        _name(canvas, part, x + 4, base - up - high - 15, step - 6, grow="up")
    middle, room = left + wide / 2, wide - 40
    face = base + deep / 2 + 7
    canvas.label(middle, face, scene.platform, width=room, tone="white", lines=1, grow="both")
    return base + deep + 12


# ── Something is kept for a time ───────────────────────────────


def _phases(canvas: Canvas, scene: RetentionScene) -> float:
    """Periods that follow each other on one line, from the event to the end."""
    left, right, reach, floor = 132.0, 592.0, 344.0, 146.0
    whole = sum(entry.value for entry in scene.periods)
    canvas.brick(left - 8, floor, right - left + 8, 7, "ink", 200, radius=3.5)
    canvas.label(6, floor - 31, scene.event, width=left - 46, align="start", grow="both", lines=3)
    canvas.wire([(left - 32, floor - 31), (left - 8, floor - 31)], "ink.500", 3)
    least = 96.0  # room for a name; the rest is shared by length
    spare = reach - least * len(scene.periods)
    start, lower = left, floor
    for entry in scene.periods:
        wide = least + spare * entry.value / whole
        hue = HUES[entry.state]
        _stay(canvas, start, start + wide - 6, floor, hue)
        canvas.object("doc", start + wide / 2 - 3, floor - 26, 42, "blue" if hue == "ink" else hue)
        middle = start + wide / 2 - 3
        _value(canvas, middle, floor - 70, entry.value, scene.unit, TONES[entry.state], wide - 8)
        lower = max(lower, _name(canvas, entry, middle, floor + 13, wide - 10))
        start += wide
    span = [(left + 2, 40), (left + 2, 32), (start - 8, 32), (start - 8, 40)]
    canvas.wire(span, "ink.300", 2, head=False)
    canvas.label((left + start) / 2, 26, scene.during, width=reach, lines=1, grow="up")
    for x in (start + 22, start + 66):
        _afterwards(canvas, scene, x, floor)
    room = right - start + 14
    options: dict[str, Any] = {"align": "end", "tone": "violet"}
    return max(lower, canvas.label(right, floor + 13, scene.after, width=room, **options)[1])


def _afterwards(canvas: Canvas, scene: RetentionScene, x: float, floor: float) -> None:
    """What is left after the period: an empty place, or the same thing without its glass box."""
    if scene.ends_with == "gone":
        canvas.brick(x - 14, floor - 45, 28, 39, "ink", 300, look="ghost", radius=4)
    else:
        canvas.object("doc", x, floor - 26, 42, "ink", 400)


def _stay(canvas: Canvas, start: float, end: float, floor: float, hue: Hue) -> None:
    """Glass box over the time in which something is kept."""
    glass = canvas.linear([(0.0, f"{hue}.200", 0.75), (1.0, f"{hue}.50", 0.55)])
    canvas.add(
        f'<rect x="{number(start)}" y="{number(floor - 62)}" width="{number(end - start)}" '
        f'height="62" rx="9" fill="{glass}" stroke="{color(f"{hue}.300")}" stroke-width="1.8"/>'
    )


def _retention(canvas: Canvas, scene: RetentionScene, labels: Labels) -> float:
    if scene.order == "consecutive":
        return _phases(canvas, scene)
    left, right, reach = 150.0, 592.0, 266.0
    longest = max(entry.value for entry in scene.periods)
    # Up to seven units can be counted; more are shown as one stretch without a number of pages.
    countable = longest <= 7 and all(entry.value == int(entry.value) for entry in scene.periods)
    floor = end = 0.0
    for index, entry in enumerate(scene.periods):
        floor = 104.0 + index * 104
        end = left + max(40.0, reach * entry.value / longest)
        hue = HUES[entry.state]
        paint: Hue = "blue" if hue == "ink" else hue
        canvas.brick(left - 8, floor, right - left + 8, 7, "ink", 200, radius=3.5)
        _stay(canvas, left, end, floor, hue)
        cell = reach / longest if countable else 48.0
        for page in range(int(entry.value) if countable else 1):
            canvas.object("doc", left + cell * (page + 0.5), floor - 26, 42, paint)
        for page in range(int((right - end) / max(cell, 44.0)) if countable else 2):
            _afterwards(canvas, scene, end + max(cell, 44.0) * (page + 0.5), floor)
        tone = TONES[entry.state]
        _value(canvas, (left + end) / 2, floor - 70, entry.value, scene.unit, tone, reach)
        _name(canvas, entry, 6, floor - 28, left - 22, align="start", grow="both")
    share, low = (right - left) / (3 if countable else 2), floor + 13
    lower = max(
        canvas.label(left - 4, low, scene.event, width=share - 8, align="start")[1],
        canvas.label(right, low, scene.after, width=share - 8, align="end", tone="violet")[1],
    )
    tone = TONES[scene.periods[-1].state]
    if countable:
        middle = max(left + share * 1.5, (left + end) / 2)
        return max(lower, canvas.label(middle, low, scene.during, width=share, tone=tone)[1])
    options: dict[str, Any] = {"align": "start", "tone": tone, "grow": "both"}
    canvas.label(left + 52, floor - 31, scene.during, width=end - left - 62, **options)
    return lower


# ── Dates that count ───────────────────────────────────────────


def _dates(canvas: Canvas, scene: DatesScene, labels: Labels) -> float:
    count = len(scene.events)
    step = (WIDTH - 24) / count
    size, lines, high = (16.5, 1, 36.0) if count < 5 else (15.0, 2, 48.0)
    road = 76.0 + high
    way: Path = [(4, road), (WIDTH - 4, road)]
    spots = [(12 + step * (index + 0.5), road) for index in range(count)]
    canvas.road(way, 26, "ink")
    canvas.beads(
        way, gap=40, start=0.03, end=0.97, trail=18, r=5.5, hue="ink", shade=300, avoid=spots
    )
    lower = road
    for (x, _), event in zip(spots, scene.events):
        hue = HUES[event.state]
        shade = 500 if hue == "ink" else 600
        words = date_words(event.date, labels)
        wide = min(step - 6, canvas.text_width(words, size) + 24)
        canvas.contact(x + 3, road + 1, 22, 5.5, 0.32)
        canvas.brick(x - 3.5, 34, 7, road - 34, "ink", 500, radius=3)
        canvas.brick(x - wide / 2, 14, wide, high, hue, shade, radius=6, level=2)
        options: dict[str, Any] = {"tone": "white", "lines": lines, "size": size, "grow": "both"}
        canvas.label(x, 15 + high / 2, words, width=wide - 6, **options)
        lower = max(lower, _name(canvas, event, x, road + 20, step - 10))
    return lower


_PAINTERS: dict[str, Callable[..., float]] = {
    "end": _end,
    "growth": _growth,
    "route": _route,
    "split": _split,
    "copy": _copy,
    "filter": _filter,
    "swap": _swap,
    "insight": _insight,
    "layers": _layers,
    "fit": _fit,
    "retention": _retention,
    "dates": _dates,
}
