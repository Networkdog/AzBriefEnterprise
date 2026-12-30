"""Illustration step: pictures for what is hard to say in words.

The illustrator reads the finished article with its sources, decides which idea needs a picture,
and fills in a scene. The drawing is code (``src/illustration``). Everything a picture claims is
therefore text first and is compared with the sources like the text of the article. What the
number, order, and connection of its parts say cannot be compared by code; the reviewer does that.
"""

from __future__ import annotations

import re
from typing import Any, Collection, Literal, Union

from pydantic import BaseModel, ConfigDict, Field

from src.agent.checks import (
    as_title,
    missing_names,
    missing_numbers,
    text_issues,
    tidy_text,
    title_issues,
)
from src.agent.documents import Document, DocumentLibrary, Visual
from src.agent.instructions import label_rules
from src.agent.models import Figure, UpdateReport
from src.illustration.describing import describe
from src.illustration.models import (
    GrowthScene,
    RetentionScene,
    Scene,
    dates,
    structure_problems,
    words,
)
from src.illustration.scenes import draw

MAX_FIGURES = 3
MAX_LISTED_VISUALS = 40
DOCUMENT_CHARS = 60_000
SHORTEST_QUOTE = 12

_BLOCKS = re.compile(r"\n\s*\n")
_HEADING = re.compile(r"#{1,6} .*")
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_MARKUP = re.compile(r"[*`_|\\\u00a0]|<[^>]+>")
# Rows of a table and items of a list are quoted without the ones between them.
_OMISSION = re.compile(r"\s*(?:\.\.\.|…|\[…\]|\n)\s*")
_QUOTES = str.maketrans("‘’“”–—", "''\"\"--")
_UNKNOWN_CELL = re.compile(
    r"\W*|.*(?:미기재|미명시|정보 없음|자료에|문서에 없|not (?:stated|specified|documented)|unknown|"
    r"n/a|記載なし|不明).*",
    re.IGNORECASE,
)


class _Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OfficialImage(_Answer):
    """A diagram or screenshot from the list of official images."""

    kind: Literal["image"]
    image: str = Field(description="Its id, such as V3.")


class Comparison(_Answer):
    """A table beside a scene, for options that differ in several respects at once and among which
    the reader has to choose, or for several things that end and what replaces each of them."""

    kind: Literal["comparison"]
    columns: list[str] = Field(
        description="Two to four headers. The first one stands above the names of the rows."
    )
    rows: list[list[str]] = Field(
        description="Two to six rows with one cell per header, the first of which names the row. "
        "A row whose cells the sources do not all fill is left out."
    )


class Illustration(_Answer):
    """One picture for the article."""

    statement: str = Field(
        description="What the picture has to say, as one sentence: what becomes how, but with "
        "which limit. Its verb selects the scene."
    )
    evidence: list[str] = Field(
        description="One to three passages of the announcement or the documents that state this, "
        "copied word for word."
    )
    misreading: str = Field(
        description="What someone who sees only the picture could wrongly conclude from the "
        "number, order, place or colour of its parts, and what in the content prevents it."
    )
    content: Union[Scene, OfficialImage, Comparison]
    paragraph: str = Field(description="Id of the paragraph it belongs below, such as P2.")
    title: str = Field(description="What the picture shows, as a title and not as a sentence.")
    caption: str = Field(description="One sentence that says what to notice.")


class Illustrations(_Answer):
    """Answer of the illustrator."""

    figures: list[Illustration]


class IllustrationDesk:
    """Hands an article to the illustrator, checks the answer, and places the pictures."""

    def __init__(
        self,
        report: UpdateReport,
        *,
        announcement: str,
        library: DocumentLibrary,
        documents: list[Document],
        material: str,
    ):
        cited = {reference.url for reference in report.references}
        ordered = sorted(documents, key=lambda document: document.url not in cited)
        self.report = report
        self._announcement = announcement
        self._library = library
        self._documents = library.writer_text(ordered, DOCUMENT_CHARS)
        self._visuals = {item.id: item for item in library.visuals_of(documents)}
        # A smaller budget can select other sections of a page than the writer got.
        self._sources = f"{material}\n\n{self._documents}"
        self._quotable = _plain(self._sources)
        self._blocks = [block.strip() for block in _BLOCKS.split(report.body) if block.strip()]
        # Paragraph id to the position of its block; headings cannot carry a picture.
        places = [
            index for index, block in enumerate(self._blocks) if not _HEADING.fullmatch(block)
        ]
        self._places = {f"P{number}": index for number, index in enumerate(places, start=1)}

    def request(self) -> str:
        """Request for the illustrator."""
        names = {index: name for name, index in self._places.items()}
        body = "\n\n".join(
            (f"[{names[index]}] " if index in names else "") + _LINK.sub(r"\1", block)
            for index, block in enumerate(self._blocks)
        )
        sections = [
            ("Words in the pictures", label_rules(self.report.language)),
            *self._source_sections(),
            ("Official images", _visual_list(list(self._visuals.values())) or "None."),
            ("Article", f"# {self.report.headline}\n{self.report.summary}\n\n{body}"),
            ("What it means for this organization", self.report.environment),
        ]
        return "\n\n".join(f"## {title}\n{text}" for title, text in sections)

    def _source_sections(self) -> list[tuple[str, str]]:
        return [
            ("Azure Update", self._announcement),
            ("Documents", self._documents or "No document could be read."),
        ]

    def find_problems(self, answer: Illustrations) -> list[str]:
        """What code can tell to be wrong, phrased as corrections for the illustrator."""
        problems = [
            f"Picture {number} ({item.content.kind}): {problem}"
            for number, item in enumerate(answer.figures, start=1)
            for problem in [
                *self._check(item, answer.figures[: number - 1]),
                *self._unsupported_quotes(item.evidence),
                *title_issues([item.title], self.report.language),
            ]
        ]
        if len(answer.figures) > MAX_FIGURES:
            problems.append(
                f"There are {len(answer.figures)} pictures; keep the {MAX_FIGURES} best."
            )
        forms = {item.content.kind for item in answer.figures}
        if forms and forms <= {"image", "comparison"}:
            problems.append(
                "A table or an official image only accompanies a scene. Show the central idea in a "
                "scene first, and keep the other form only if the reader still needs it."
            )
        return problems

    def fact_check_request(self, answer: Illustrations) -> str:
        """Ask the reviewer what the pictures say; empty when nothing was drawn."""
        pictures = []
        for number, item in enumerate(answer.figures, start=1):
            content = item.content
            if isinstance(content, OfficialImage):
                continue
            statements = (
                [" | ".join(row) for row in [content.columns, *content.rows]]
                if isinstance(content, Comparison)
                else describe(content, self.report.language)
            )
            lines = [f"### Picture {number}: {item.title}", *(f"- {line}" for line in statements)]
            claim = " ".join((type(content).__doc__ or "").split())
            pictures.append(
                "\n".join(lines) + f"\nCaption: {item.caption}\nKind of picture: {claim}\n"
                f"As it is drawn: {content.model_dump_json()}"
            )
        if not pictures:
            return ""
        sections = [("Pictures", "\n\n".join(pictures)), *self._source_sections()]
        return (
            "## Task\nCompare the pictures below with the sources. Answer with the JSON object "
            '{"errors": [{"picture": 1, "error": "what is wrong and what is true instead", '
            '"source": "the passage that shows it", "false": true or false}]}; the list is empty '
            "when all are right. false is true when a passage says the opposite of what the picture "
            "says, and false when the picture is right but could be misunderstood.\n\n"
            + "\n\n".join(f"## {title}\n{text}" for title, text in sections)
        )

    @staticmethod
    def misstatements(
        answer: Illustrations, verdict: dict[str, Any], *, only_false: bool
    ) -> dict[int, str]:
        """Errors found by the reviewer, by the number of the picture.

        Args:
            answer: The pictures that were reviewed.
            verdict: Answer of the reviewer.
            only_false: Leave out what is right but could be misunderstood. Worth one correction,
                but not worth losing the picture.
        """
        errors: dict[int, str] = {}
        for entry in verdict.get("errors") or []:
            if not isinstance(entry, dict) or not str(entry.get("error") or "").strip():
                continue
            if only_false and entry.get("false") is False:
                continue
            number = re.sub(r"\D", "", str(entry.get("picture")))
            if number and 1 <= int(number) <= len(answer.figures):
                source = str(entry.get("source") or "").strip()
                told = f"{str(entry['error']).strip()}" + (f" Source: {source}" if source else "")
                errors[int(number)] = " ".join(filter(None, [errors.get(int(number)), told]))
        return errors

    @staticmethod
    def correction(problems: Collection[str]) -> str:
        """Tell the illustrator what is wrong; empty when nothing is."""
        if not problems:
            return ""
        return (
            "Return the complete answer again with these problems solved. Leave out a picture "
            "that the sources do not support.\n" + "\n".join(f"- {item}" for item in problems)
        )

    def illustrate(
        self, answer: Illustrations, misstatements: dict[int, str]
    ) -> tuple[UpdateReport, list[str]]:
        """Place every picture that passed the checks below its paragraph.

        An inaccurate quotation is worth a correction, not the picture; whether the picture is
        right has been compared with the sources.

        Returns:
            The illustrated report and the reasons why pictures were left out.
        """
        chosen: list[Illustration] = []
        dropped: list[str] = []
        for number, item in enumerate(answer.figures, start=1):
            problems = self._check(item, chosen)
            if number in misstatements:
                problems.append(misstatements[number])
            if not problems and len(chosen) == MAX_FIGURES:
                problems = ["there are enough pictures"]
            if problems:
                dropped.append(f"{item.content.kind}: {' '.join(problems)}")
            else:
                chosen.append(item)
        last = len(self._blocks) - 1
        chosen.sort(key=lambda item: self._places.get(_bare(item.paragraph), last))

        figures = [self._figure(item, f"F{number}") for number, item in enumerate(chosen, 1)]
        below: dict[int, list[str]] = {}
        for item, figure in zip(chosen, figures):
            place = self._places.get(_bare(item.paragraph), last)
            below.setdefault(place, []).append(f"[[{figure.id}]]")
        blocks = [
            part
            for index, block in enumerate(self._blocks)
            for part in (block, *below.get(index, []))
        ]
        body = "\n\n".join(blocks)
        return self.report.model_copy(update={"body": body, "figures": figures}), dropped

    # ── Checks ─────────────────────────────────────────────────

    def _check(self, item: Illustration, others: list[Illustration]) -> list[str]:
        """What keeps one picture from being published."""
        content = item.content
        texts = [item.title, item.caption]
        problems: list[str] = []
        if any(other.content.kind == content.kind for other in others):
            problems.append("another picture already has this form; merge them or choose another.")
        if isinstance(content, OfficialImage):
            if _bare(content.image) not in self._visuals:
                problems.append(f"'{content.image}' is not in the list of official images.")
        elif isinstance(content, Comparison):
            texts += [*content.columns, *(cell for row in content.rows for cell in row)]
            problems += _table_problems(content)
        else:
            texts += words(content)
            problems += structure_problems(content)
            if not problems:  # the drawing relies on the number of entries
                problems += draw(content, self.report.language).check()
            problems += self._unsupported_values(content)
        text = "\n".join(texts)
        problems += text_issues(text, self._sources, self.report.language)
        article = f"{self._sources}\n{self.report.headline}\n{self.report.body}"
        unknown = [*missing_names(text, article), *missing_numbers(text, article)]
        problems += [
            f"'{value}' is neither in the sources nor in the article; use what they say."
            for value in unknown
        ]
        return list(dict.fromkeys(problems))

    def _unsupported_values(self, scene: Scene) -> list[str]:
        """Dates and quantities that are fields of a scene instead of words."""
        problems = text_issues(" ".join(dates(scene)), self._sources, "")
        entries = (
            scene.amounts
            if isinstance(scene, GrowthScene)
            else scene.periods if isinstance(scene, RetentionScene) else []
        )
        for entry in entries:
            if missing_numbers(f"{entry.value:.10g}", self._sources, smallest=0):
                problems.append(f"the value {entry.value:.10g} does not appear in the sources.")
        return problems

    def _unsupported_quotes(self, evidence: list[str]) -> list[str]:
        pieces = {
            piece.strip(): _plain(piece).strip(" .,;:'\"-")
            for quote in evidence
            for piece in _OMISSION.split(quote)
        }
        if max(map(len, pieces.values()), default=0) < SHORTEST_QUOTE:
            return ["evidence is empty; copy the passage that states it."]
        return [
            f"the evidence '{piece[:80]}' is not in the material; copy a passage word for word."
            for piece, text in pieces.items()
            if not self._quoted(text)
        ]

    def _quoted(self, text: str) -> bool:
        """Whether the material says this, give or take a word or the seam of two sentences."""
        words = text.split()
        runs = [" ".join(words[at : at + 4]) for at in range(len(words) - 3)]
        found = sum(run in self._quotable for run in runs)
        return text in self._quotable or bool(runs) and found >= len(runs) * 0.6

    # ── Conversion ─────────────────────────────────────────────

    def _figure(self, item: Illustration, figure_id: str) -> Figure:
        content = item.content
        details: dict[str, Any]
        if isinstance(content, OfficialImage):
            visual = self._visuals[_bare(content.image)]
            source = self._library.documents[visual.document]
            details = {
                "kind": "image",
                "image_url": visual.url,
                "image_alt": visual.alt,
                "source_title": source.title,
                "source_url": source.url,
            }
        elif isinstance(content, Comparison):
            details = {"kind": "comparison", "columns": content.columns, "rows": content.rows}
        else:
            details = {"kind": "scene", "scene": content}
        language = self.report.language
        title = as_title(item.title, language)
        figure = Figure(id=figure_id, title=title, caption=item.caption.strip(), **details)
        return figure.with_texts([tidy_text(text, language) for text in figure.texts])


def scene_problems(figure: Figure, language: str) -> list[str]:
    """Why the picture of a finished figure is not readable in a language."""
    return draw(figure.scene, language).check() if figure.scene else []


def _bare(value: str) -> str:
    return value.strip("[] ")


def _plain(text: str) -> str:
    """Text without markup, so that a quotation is found wherever it was formatted."""
    text = _MARKUP.sub(" ", _LINK.sub(r"\1", text)).translate(_QUOTES)
    return " ".join(text.split()).casefold()


def _table_problems(table: Comparison) -> list[str]:
    if not 2 <= len(table.columns) <= 4 or not 2 <= len(table.rows) <= 6:
        return ["a comparison needs two to four columns and two to six rows."]
    if any(len(row) != len(table.columns) for row in table.rows):
        return ["every row needs one cell per column."]
    if any(_UNKNOWN_CELL.fullmatch(cell) for row in table.rows for cell in row):
        return ["a cell does not say anything; leave out the row or choose another form."]
    return []


def _visual_list(visuals: list[Visual]) -> str:
    lines = []
    for visual in visuals[:MAX_LISTED_VISUALS]:
        caption = f" Caption: {visual.caption}" if visual.caption else ""
        lines.append(
            f"- [{visual.id}] in {visual.document}, section '{visual.section}': "
            f"{visual.alt[:300]}{caption}"
        )
    return "\n".join(lines)
