"""Widths and line breaks of labels, measured with the font that draws them.

The mail image is drawn with the font files in ``assets``. Their own tables tell how wide a text
gets, so a label that does not fit is noticed before anybody sees the picture.
"""

from __future__ import annotations

import re
import struct
from functools import lru_cache
from pathlib import Path
from typing import Callable, Literal, NamedTuple

Weight = Literal[400, 600]

ASSETS = Path(__file__).resolve().parent / "assets"
# Readers of the web page may have another font, which can be slightly wider.
SPARE = 1.03


class Typeface(NamedTuple):
    """Font of a language: the files that draw the mail image, and what a browser may use."""

    family: str
    stack: str
    regular: Path
    semibold: Path

    def file(self, weight: Weight) -> Path:
        """Font file of a weight."""
        return self.semibold if weight == 600 else self.regular


KOREAN = Typeface(
    "Noto Sans KR",
    # Windows knows the Apple font by its file. Malgun Gothic is for a device with neither font.
    "'Noto Sans KR','Apple SD Gothic Neo','AppleSDGothicNeoR00','Malgun Gothic',sans-serif",
    ASSETS / "NotoSansKR-Regular.ttf",
    ASSETS / "NotoSansKR-SemiBold.ttf",
)
# Korean fonts draw many Chinese characters in another shape and lack the Japanese ones.
JAPANESE = Typeface(
    "Noto Sans JP",
    "'Noto Sans JP','Yu Gothic','Hiragino Sans',Meiryo,sans-serif",
    ASSETS / "NotoSansJP-Regular.ttf",
    ASSETS / "NotoSansJP-SemiBold.ttf",
)


def typeface(language: str) -> Typeface:
    """Font for the texts of a language."""
    return JAPANESE if language == "ja" else KOREAN


_HIRAGANA, _KATAKANA, _KANJI = "\u3041-\u309f", "\u30a1-\u30fa\u30fc", "\u3005\u4e00-\u9fff"
_JAPANESE = re.compile(f"[{_HIRAGANA}{_KATAKANA}{_KANJI}]")
_OPENING, _CLOSING = "（「『【〔(", "、。，．・：；？！）」』】〕:,)"
_NEVER_FIRST = _CLOSING + "ーぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮ々"
# Japanese has no spaces. A line reads best when it ends with a phrase: after punctuation, after a
# particle or the ending of a verb, and where a word in another script begins.
_PHRASE_END = re.compile(
    f"(?<=[{_CLOSING}])(?![{_NEVER_FIRST}])"
    f"|(?:(?<=[のをにはがでとへもやてるたな])|(?<=[しな]い))(?=[{_KANJI}])(?!済)"
    f"|(?<=[{_HIRAGANA}])(?=[{_KATAKANA}A-Za-z])"
    f"|(?<=[{_KATAKANA}A-Za-z])(?=[{_KANJI}])"
    f"|(?<=[{_KANJI}])(?=[{_KATAKANA}A-Za-z])"
)
# It may also end after any character, except inside a katakana word or before a closing sign.
_CHARACTER = re.compile(
    f"[{_OPENING}]*(?:[{_KATAKANA}]+|[{_HIRAGANA}{_KANJI}]|"
    f"[^{_HIRAGANA}{_KATAKANA}{_KANJI}{_OPENING}]+)[{_NEVER_FIRST}]*|[{_OPENING}]+"
)
_BETWEEN_WORDS = re.compile(r"(?<=\s)|(?<=·)(?=\D)")  # "8·11·17" stays together
_INSIDE_WORD = re.compile(r"(?<=[/_.-])(?=\D)")


class _Font(NamedTuple):
    units: int
    advances: dict[int, int]


@lru_cache(maxsize=4)
def _font(file: Path) -> _Font:
    """Advance width of every character in a font file."""
    data = file.read_bytes()
    tables = {}
    for index in range(struct.unpack_from(">H", data, 4)[0]):
        tag, _, offset, _ = struct.unpack_from(">4sIII", data, 12 + index * 16)
        tables[tag.decode("ascii")] = offset
    units = struct.unpack_from(">H", data, tables["head"] + 18)[0]
    measured = struct.unpack_from(">H", data, tables["hhea"] + 34)[0]
    metrics = struct.unpack_from(f">{measured * 2}H", data, tables["hmtx"])[::2]

    cmap = tables["cmap"]
    subtables = [
        cmap + struct.unpack_from(">HHI", data, cmap + 4 + index * 8)[2]
        for index in range(struct.unpack_from(">H", data, cmap + 2)[0])
    ]
    segmented = next(at for at in subtables if struct.unpack_from(">H", data, at)[0] == 4)
    count = struct.unpack_from(">H", data, segmented + 6)[0] // 2
    ends = struct.unpack_from(f">{count}H", data, segmented + 14)
    starts = struct.unpack_from(f">{count}H", data, segmented + 16 + count * 2)
    deltas = struct.unpack_from(f">{count}h", data, segmented + 16 + count * 4)
    offsets_at = segmented + 16 + count * 6
    offsets = struct.unpack_from(f">{count}H", data, offsets_at)

    advances: dict[int, int] = {}
    for index, (start, end, delta, offset) in enumerate(zip(starts, ends, deltas, offsets)):
        for code in range(start, min(end, 0xFFFE) + 1):
            glyph = code + delta
            if offset:
                at = offsets_at + index * 2 + offset + (code - start) * 2
                glyph = struct.unpack_from(">H", data, at)[0]
                glyph = glyph + delta if glyph else 0
            glyph &= 0xFFFF
            if glyph:
                advances[code] = metrics[min(glyph, measured - 1)]
    return _Font(units, advances)


def missing_characters(text: str, face: Typeface) -> str:
    """Characters that the bundled font cannot draw, each once."""
    known = _font(face.regular).advances
    return "".join(dict.fromkeys(c for c in text if c != "\n" and ord(c) not in known))


def text_width(text: str, size: float, weight: Weight, face: Typeface) -> float:
    """Width of one line in pixels, with a little room for a wider font."""
    font = _font(face.file(weight))
    widest = max(font.units, 1)
    total = sum(font.advances.get(ord(character), widest) for character in text)
    return total / font.units * size * SPARE


def _pieces(text: str, fits: Callable[[str], bool], phrases: bool) -> list[str]:
    """Split a text where a line may end: between words, inside of one only when it is too long."""
    pieces: list[str] = []
    for word in _BETWEEN_WORDS.split(text):
        if _JAPANESE.search(word):
            for phrase in _PHRASE_END.split(word) if phrases else [word]:
                pieces += [phrase] if phrases and fits(phrase) else _CHARACTER.findall(phrase)
        elif fits(word):
            pieces.append(word)
        else:
            pieces += _INSIDE_WORD.split(word)
    return [piece for piece in pieces if piece]


def wrap(text: str, width: float, size: float, weight: Weight, face: Typeface) -> list[str]:
    """Break a label into as few and as even lines as possible.

    A text that does not fit gives more lines, or a line that is too wide. The canvas reports
    both when the label is placed.
    """
    text = " ".join(text.split())
    if not text:
        return []

    def fits(line: str) -> bool:
        return text_width(line.strip(), size, weight, face) <= width

    def fill(pieces: list[str], limit: float) -> list[str]:
        result = [""]
        for piece in pieces:
            candidate = result[-1] + piece
            if result[-1] and text_width(candidate.strip(), size, weight, face) > limit:
                result.append(piece)
            else:
                result[-1] = candidate
        return [line.strip() for line in result if line.strip()]

    def broken(phrases: bool) -> list[str]:
        pieces = _pieces(text, fits, phrases)
        best = fill(pieces, width)
        # A last line with a single short word looks like a mistake: narrow the lines while they
        # fit.
        for share in (0.9, 0.8, 0.7, 0.6, 0.55):
            narrower = fill(pieces, width * share)
            if len(narrower) != len(best) or not all(map(fits, narrower)):
                break
            best = narrower
        return best

    if fits(text):
        return [text]
    # Whole phrases, but not at the price of another line.
    return min(broken(phrases=True), broken(phrases=False), key=len)
