"""Scenes: every kind can be drawn and told, and what does not fit is noticed before a reader."""

import re
import sys
import xml.etree.ElementTree as ElementTree
from struct import unpack
from typing import Any, get_args
from zlib import crc32

import pytest
from pydantic import TypeAdapter

from src.illustration.describing import describe
from src.illustration.models import Scene, structure_problems
from src.illustration.motion import moving_picture
from src.illustration.raster import PictureError, render_png
from src.illustration.scenes import OBJECTS, draw
from src.illustration.typography import typeface, wrap


def _thing(name: str, state: str = "existing", look: str = "app", note: str = "") -> dict[str, str]:
    return {"name": name, "note": note, "object": look, "state": state}


SCENES: dict[str, dict[str, Any]] = {
    "end": {
        "ending": "Java 17",
        "end_date": "2027-09-01",
        "afterwards": "runs_unsupported",
        "consequence": "No updates",
        "successor": "Java 25",
        "successor_until": "2029-05",
        "move": "Rebuild",
    },
    "growth": {
        "unit": "TiB",
        "amounts": [
            {"name": "SSD", "value": 32.0},
            {"name": "SSD v2", "value": 1024.5, "state": "new"},
        ],
    },
    "route": {
        "start": _thing("Client", look="laptop"),
        "destination": _thing("App"),
        "routes": [
            {
                "name": "Public",
                "through": [_thing("Firewall", "limited", "shield")],
                "state": "limited",
            },
            {"name": "Private", "note": "VNet only", "through": [], "state": "new"},
        ],
    },
    "split": {
        "source": _thing("Requests", look="message"),
        "rule": "By path",
        "targets": [_thing("Orders", "new"), _thing("Old", "limited"), _thing("Stock")],
    },
    "copy": {
        "original": _thing("Primary", look="database"),
        "copies": [_thing("Replica", "new", "database", "read-only")] * 3,
        "how": "asynchronous",
        "failure": "A replica takes over",
    },
    "filter": {
        "gate": _thing("WAF", "new", "shield", "looks at bots"),
        "passes": "People",
        "stopped": "Crawlers",
        "unchecked": "Other domains",
    },
    "swap": {
        "stays": "Rule",
        "incoming": _thing("Tag", "new", "cloud"),
        "outgoing": _thing("IP list", look="document"),
        "by": "Microsoft updates it",
    },
    "insight": {
        "subject": _thing("WAF", look="chart"),
        "visible": [{"name": "Rules", "state": "new"}, {"name": "Requests"}],
        "hidden": "Bodies",
    },
    "layers": {
        "layers": [{"name": "App"}, {"name": "Runtime", "state": "new"}, {"name": "Host"}],
    },
    "fit": {
        "platform": "Functions",
        "parts": [_thing("Java"), _thing("Go", "new"), _thing("Perl", "limited")],
    },
    "retention": {
        "event": "Deleted",
        "unit": "days",
        "order": "consecutive",
        "periods": [
            {"name": "Kept", "note": "usable", "value": 7, "state": "new"},
            {"name": "Grace", "note": "restore only", "value": 14},
        ],
        "during": "Can be restored",
        "after": "Gone",
    },
    "dates": {
        "events": [
            {"date": "2026-11", "name": "Preview"},
            {"date": "2027-04-30", "name": "End", "state": "limited"},
        ],
    },
}


def _scene(kind: str, **changes: Any) -> Any:
    values = {"kind": kind, "limit": "Premium only", **SCENES[kind], **changes}
    return TypeAdapter(Scene).validate_python(values)


def test_the_samples_cover_every_scene() -> None:
    kinds = {get_args(scene.model_fields["kind"].annotation)[0] for scene in get_args(Scene)}
    assert set(SCENES) == kinds


@pytest.mark.parametrize("kind", SCENES)
def test_a_scene_is_drawn_and_told_in_every_language(kind: str) -> None:
    scene = _scene(kind)
    assert structure_problems(scene) == []
    for language in ("ko", "en", "ja"):
        canvas = draw(scene, language, "scene-F1")
        assert canvas.check() == []
        statements = describe(scene, language)
        root = ElementTree.fromstring(canvas.svg("; ".join(statements)))

        assert root.get("aria-label") == "; ".join(statements)
        assert statements[-1] == "⚠ Premium only"
        # Several pictures share a page, whose policy forbids style attributes.
        names = [node.get("id") for node in root.iter() if node.get("id")]
        assert len(names) == len(set(names)) and all(name.startswith("scene-F1-") for name in names)
        assert not any(node.get("style") for node in root.iter())
        used = set(re.findall(r"url\(#([^)]+)\)", canvas.svg("")))
        assert used <= set(names)


@pytest.mark.parametrize(
    ("kind", "changes"),
    [
        ("end", {"afterwards": "stops"}),
        ("end", {"successor": "", "successor_until": "", "move": "Export"}),
        ("swap", {"holds": "one"}),
        ("split", {"division": "new"}),
        ("retention", {"ends_with": "unprotected"}),
        ("retention", {"order": "alternatives", "periods": SCENES["retention"]["periods"][:1]}),
    ],
)
def test_a_variant_of_a_scene_looks_different(kind: str, changes: dict[str, Any]) -> None:
    variant = draw(_scene(kind, **changes), "en")
    assert variant.check() == []
    assert variant.svg("") != draw(_scene(kind), "en").svg("")


def test_every_object_the_illustrator_can_name_is_drawn() -> None:
    for look in OBJECTS:
        scene = _scene("fit", parts=[_thing("A", look=look), _thing("B", "new", look)])
        assert draw(scene, "en").svg("")
        assert draw(_scene("split", source=_thing("A", look=look)), "en").svg("")


def test_the_words_tell_direction_amounts_and_what_is_closed() -> None:
    def told(kind: str, language: str = "ko", **changes: Any) -> str:
        return "\n".join(describe(_scene(kind, **changes), language))

    assert "Public: Client → Firewall ✕ App" in told("route")
    assert "Private (VNet only): Client → App" in told("route")
    assert "SSD v2: 1,024.5 TiB" in told("growth")
    assert "Primary → 3 × Replica (read-only)" in told("copy")
    assert "Deleted → Kept (usable): 7 days → Grace (restore only): 14 days → Gone" in told(
        "retention"
    )
    assert "7일" in told("retention", unit="일")
    assert "Java 17: 2027년 9월 1일 지원 종료 → No updates" in told("end")
    assert "Ends Sep 1, 2027" in told("end", "en", afterwards="stops")


@pytest.mark.parametrize(
    ("kind", "changes", "problem"),
    [
        ("split", {"targets": [_thing("A", "new")] * 6}, "targets needs 2 to 5 entries, not 6"),
        (
            "route",
            {"routes": [{"name": "A", "through": [_thing("x", "new")] * 3}] * 2},
            "at most 2",
        ),
        (
            "growth",
            {"amounts": [{"name": "A", "value": 0}, {"name": "B", "value": 1}]},
            "above zero",
        ),
        ("growth", {"unit": "% of what is allocated"}, "names only the unit"),
        ("fit", {"parts": [_thing("A"), _thing("B")]}, "nothing is marked as new or limited"),
        ("route", {"limit": "Public Firewall"}, "limit repeats the labels"),
        ("end", {"end_date": "2027년 9월"}, "is not a date"),
        ("end", {"successor": ""}, "successor_until needs a successor"),
        ("dates", {"events": SCENES["dates"]["events"][::-1]}, "in the order of their dates"),
        (
            "retention",
            {"order": "alternatives", "periods": [{"name": "A", "value": 1}] * 3},
            "1 or 2",
        ),
    ],
)
def test_a_scene_that_cannot_be_drawn_is_explained(kind, changes, problem) -> None:
    assert problem in " ".join(structure_problems(_scene(kind, **changes)))


def test_a_stream_can_be_divided_anew_among_targets_that_were_there() -> None:
    targets = [_thing("A"), _thing("B")]
    assert structure_problems(_scene("split", targets=targets, division="new")) == []
    assert "no change" in structure_problems(_scene("split", targets=targets))[0]


def test_a_label_without_room_is_reported_with_the_room_there_is() -> None:
    scene = _scene("swap", stays="The inbound rule that nobody has touched since the migration")
    [problem] = draw(scene, "en").check()
    assert (
        problem.startswith('"The inbound rule that nobody') and "it has room for about" in problem
    )


def test_japanese_is_drawn_with_a_font_that_knows_its_characters() -> None:
    scene = _scene("swap", by="変更を反映")
    assert draw(scene, "ja").check() == []
    assert 'no "変' in " ".join(draw(scene, "ko").check())


def test_lines_break_between_words_and_evenly() -> None:
    korean, japanese = typeface("ko"), typeface("ja")
    assert wrap("보안 업데이트와 고객 지원 없음", 150, 19, 600, korean) == [
        "보안 업데이트와",
        "고객 지원 없음",
    ]
    assert wrap("アドレス変更を反映", 100, 19, 600, japanese)[0].startswith("アドレス")
    # Phrases stay whole, and no line begins with a comma.
    assert wrap("学習用の確認済みクローラー", 134, 14.5, 400, japanese)[1] == "クローラー"
    first, _ = wrap("セキュリティ更新、パッチ、技術サポートの停止", 230, 17, 600, japanese)
    assert first.endswith("、")


@pytest.mark.parametrize(
    ("kind", "field", "note"),
    [
        ("split", "targets", "and a note that needs two lines"),
        ("copy", "copies", "and a note that needs two lines"),
        ("insight", "visible", "and one line below"),
    ],
)
def test_labels_below_each_other_keep_their_distance(kind: str, field: str, note: str) -> None:
    entries = [_thing(f"Number {number} needs two lines", "new", note=note) for number in range(4)]
    assert draw(_scene(kind, **{field: entries}), "en").check() == []


@pytest.mark.parametrize("kind", SCENES)
def test_only_what_travels_moves(kind: str) -> None:
    still, later = (draw(_scene(kind), "en", "x", phase) for phase in (0.0, 0.5))
    box = later.moving_box()
    travels = kind in ("end", "route", "split", "copy", "filter", "dates")
    assert (box is not None) == travels and still.moving_box() == box
    # The words are the statement of the picture and never move.
    texts = [re.findall(r"<text.*?</text>", canvas.svg("")) for canvas in (still, later)]
    assert texts[0] == texts[1]
    assert (still.svg("") != later.svg("")) == travels
    if box is not None:
        ElementTree.fromstring(later.moving_part(box))


def test_what_is_stuck_or_gone_does_not_start_to_move() -> None:
    assert draw(_scene("end", afterwards="stops"), "en").moving_box() is None
    closed = [{"name": "Public", "through": [], "state": "limited"}]
    before, behind = 300.0, 540.0  # the way is closed in the middle, nothing arrives behind it
    for phase in (0.0, 0.3, 0.9):
        drawing = draw(_scene("route", routes=closed), "en", "x", phase).svg("")
        beads = [
            float(x) for x in re.findall(r'<circle cx="([\d.]+)" cy="[\d.]+" r="6.5"', drawing)
        ]
        assert beads and not [x for x in beads if before < x < behind]


def test_a_moving_picture_starts_as_the_still_one_and_comes_to_rest() -> None:
    def chunks(png: bytes) -> list[tuple[bytes, bytes]]:
        found, at = [], 8
        while at < len(png):
            size = int.from_bytes(png[at : at + 4], "big")
            kind, data = png[at + 4 : at + 8], png[at + 8 : at + 8 + size]
            assert int.from_bytes(png[at + 8 + size : at + 12 + size], "big") == crc32(kind + data)
            found.append((kind, data))
            at += size + 12
        return found

    scene = _scene("route")
    still = render_png(draw(scene, "en", "x").svg(""), 600, "en")
    moving = moving_picture(still, scene.model_dump_json(), "en", "x", 600)
    assert moving is not None
    parts = chunks(moving)
    # Outlook on Windows shows the first image only.
    assert [part for part in parts if part[0] == b"IDAT"] == [
        part for part in chunks(still) if part[0] == b"IDAT"
    ]
    frames = [unpack(">IIIIIHHBB", data) for kind, data in parts if kind == b"fcTL"]
    [(count, plays)] = [unpack(">II", data) for kind, data in parts if kind == b"acTL"]
    assert count == len(frames) == 8
    # Motion that nobody can stop has to end within five seconds.
    assert plays and plays * sum(frame[5] / frame[6] for frame in frames) <= 5
    orders = [data[:4] for kind, data in parts if kind in (b"fcTL", b"fdAT")]
    assert [int.from_bytes(order, "big") for order in orders] == list(range(len(orders)))
    _, width, height, *_ = frames[0]
    assert all(
        left + wide <= width and top + high <= height for _, wide, high, left, top, *_ in frames
    )

    scene = _scene("growth")
    assert moving_picture(still, scene.model_dump_json(), "en", "x", 600) is None


def test_a_picture_is_a_png_and_a_missing_renderer_is_an_error_of_its_own(monkeypatch) -> None:
    drawing = draw(_scene("fit"), "en").svg("")
    assert render_png(drawing, 1200, "en").startswith(b"\x89PNG")

    render_png.cache_clear()
    monkeypatch.setitem(sys.modules, "resvg_py", None)
    with pytest.raises(PictureError, match="ModuleNotFoundError"):
        render_png(drawing, 1200, "en")
