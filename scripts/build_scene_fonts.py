"""Cut the fonts of ``src/illustration/assets`` out of the Noto variable fonts.

    pip install fonttools
    python -m scripts.build_scene_fonts <folder with NotoSansKR and NotoSansJP [wght].ttf>

The sources are in https://github.com/google/fonts under ``ofl/notosanskr`` and
``ofl/notosansjp``. A picture needs two weights and no layout tables: Latin, all Korean syllables,
and for Japanese the kana and the kanji of JIS level 1. Run it again only for other characters.
"""

from __future__ import annotations

import argparse
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[1] / "src" / "illustration" / "assets"
WEIGHTS = {"Regular": 400, "SemiBold": 600}
# Latin with accents, punctuation, currency, arrows, comparison signs, circled numbers, forms.
COMMON = (
    (0x20, 0x7E),
    (0xA0, 0x17F),
    (0x2010, 0x203B),
    (0x20A9, 0x20AC),
    (0x2103, 0x2122),
    (0x2190, 0x2194),
    (0x21D2, 0x21D2),
    (0x2212, 0x2265),
    (0x2460, 0x2473),
    (0x25A0, 0x25CF),
    (0x2713, 0x2713),
    (0x3000, 0x3015),
    (0xFF01, 0xFF5E),
)
HANGUL = ((0x3131, 0x318E), (0xAC00, 0xD7A3))
KANA = ((0x3041, 0x30FF),)


def characters(*spans: tuple[int, int]) -> set[int]:
    """Code points of inclusive ranges."""
    return {code for first, last in spans for code in range(first, last + 1)}


def kanji() -> set[int]:
    """The 2,965 kanji of JIS X 0208 level 1, which cover ordinary technical texts."""
    pairs = (bytes([row + 0xA0, cell + 0xA0]) for row in range(16, 48) for cell in range(1, 95))
    return {ord(sign) for pair in pairs for sign in pair.decode("euc_jp", "ignore")}


def build(source: Path, name: str, weight: int, wanted: set[int]) -> None:
    """Write one weight of a variable font with the wanted characters only."""
    from fontTools import subset
    from fontTools.ttLib import TTFont
    from fontTools.varLib import instancer

    font = instancer.instantiateVariableFont(TTFont(source), {"wght": weight}, updateFontNames=True)
    options = subset.Options(
        hinting=False,
        name_IDs=["*"],
        drop_tables=["vhea", "vmtx", "VORG", "BASE", "STAT", "GSUB", "GPOS", "GDEF", "gasp"],
    )
    subsetter = subset.Subsetter(options)
    subsetter.populate(unicodes=wanted)
    subsetter.subset(font)
    path = ASSETS / f"{name}.ttf"
    font.save(path)
    print(f"{path.name}: {len(font.getBestCmap()):,} characters, {path.stat().st_size:,} bytes")


def main() -> None:
    """Build both weights of the Korean and the Japanese font."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path)
    folder = parser.parse_args().folder
    fonts = {
        "NotoSansKR": characters(*COMMON, *HANGUL),
        "NotoSansJP": characters(*COMMON, *KANA) | kanji(),
    }
    for family, wanted in fonts.items():
        source = next(folder.glob(f"{family}*.ttf"))
        for style, weight in WEIGHTS.items():
            build(source, f"{family}-{style}", weight, wanted)


if __name__ == "__main__":
    main()
