"""Language of a finished report: an editor judges every sentence and rewrites the weak ones.

A writer that has to get facts, structure, and length right at the same time falls back on the
phrasing of its English sources. The same model recognizes these sentences when it only has to
read them. Its verdicts give a score, and a rewrite is taken over when code finds the same
numbers, names, links, and negations in it.

The pipeline edits each report once. ``scripts.test_local`` uses the same request and the same
score to compare versions of the instructions.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from dataclasses import field as attribute
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from src.agent.checks import (
    as_title,
    heading_issues,
    missing_names,
    phrase_issues,
    settle_titles,
    text_length,
    tidy_text,
    title_issues,
)
from src.agent.illustrating import scene_problems
from src.agent.instructions import editing_criteria
from src.agent.models import FIGURE_MARK, Figure, UpdateReport
from src.agent.writing import linked_words
from src.i18n import get_language

PENALTY = {"major": 5, "minor": 1}
# What the penalty refers to: characters, or words where a language separates them.
_PENALTY_LENGTH = {"ko": 1_000, "ja": 1_000, "": 450}

_TITLES = ("headline", "task", "group", "picture")
_PHRASES = ("part", "reference")  # no sentences either, but not the title of anything
_LINK = re.compile(r"\]\(([^)\s]+)\)")
_CODE = re.compile(r"`[^`\n]+`")
_NUMBER = re.compile(r"\d+(?:[.,:]\d+)*")
_KOREAN_NUMERALS = {
    word: str(n) for n, word in enumerate("두 세 네 다섯 여섯 일곱 여덟 아홉 열".split(), 2)
}
_KOREAN_NUMERAL = re.compile(rf"(?<![가-힣])({'|'.join(_KOREAN_NUMERALS)}) ")
_OWN_SCRIPT = re.compile(r"[가-힣ぁ-ヿ一-鿿]")
_NEGATION = {
    "ko": re.compile(
        r"않|없|못|(?<!뿐 )(?<!뿐만 )아니|아닌|아닙|아님|안 [되돼됩됨된]|불가|어긋|"
        r"(?<![가-힣])[비미](?:지원|권장|준수|호환|적용|사용|설정|충족)"
    ),
    "ja": re.compile(r"ない|ません|なく|なし|ず|不可|未対応|非対応"),
    "": re.compile(
        r"\b(?:not|no|none|never|cannot|without|nor|neither|un\w+able)\b|n['’]t\b", re.I
    ),
}
# What is on or off: 꺼져 있다, 비활성화되어 있다, and 활성화되어 있지 않다 say the same.
_SWITCH = re.compile(
    r"(?:(?P<off>비활성화?|(?<![가-힣])(?:꺼(?![내리려])|끄(?![덕집])|끈(?= )|끌(?= )|끕|끔))"
    r"|활성화|(?<![가-힣])[켜켠켤켭켬])"
    r"(?P<undone>[가-힣]{0,3}(?: 있)?지(?:는|도)? (?:않|못))?"
)
_STOPPED = re.compile(r"중지|정지|차단|해제|제거|숨[기긴김겨]")  # other words for off
_WRITTEN = "말할 때 쓰는 낱말입니다. 활성화·비활성화, 시작·중지, 사용 가운데 맞는 글말로 씁니다"
_SENTENCE_END = re.compile(r"(?<!e\.g\.)(?<!i\.e\.)(?<=[^\s\d][.!?])\s+(?=\S)|(?<=。)(?=\S)")
# What stands in front of the words of a line: heading, list item, quotation.
_LEAD = re.compile(r"\s*(?:#+ |[-*+] |\d+[.)] |> )?")
_SKIPPED_LINE = re.compile(r"\s*(?:$|\||```)")

Category = Literal["", "grammar", "wording", "translation", "flow", "tone", "terms", "title"]


class Verdict(BaseModel):
    """What the editor says about one sentence."""

    model_config = ConfigDict(extra="forbid")

    n: int = Field(description="Number of the sentence.")
    severity: Literal["none", "minor", "major"]
    category: Category = Field(description="Empty for none.")
    problem: str = Field(description="What a reader stumbles over, a few words. Empty for none.")
    rewrite: str = Field(description="The new sentence and nothing else. Empty for none.")


class Verdicts(BaseModel):
    """Answer of the editor."""

    model_config = ConfigDict(extra="forbid")

    sentences: list[Verdict] = Field(description="One entry for every number, in order.")


@dataclass(frozen=True)
class LanguageReview:
    """What the editor found in a report, before anything was changed.

    Attributes:
        score: 100 less the penalty for every 1,000 characters, or 450 words.
        major: Sentences a reader stumbles over.
        minor: Sentences that are clear, but not written as a native would.
        categories: Number of findings by kind.
        rewritten: Findings whose rewrite was taken over.
        refused: Number of rewrites that were not, by the reason.
        findings: Sentence, severity, category, problem, and rewrite; not for logs.
    """

    score: float
    major: int
    minor: int
    categories: dict[str, int]
    rewritten: int = 0
    refused: dict[str, int] = attribute(default_factory=dict)
    findings: list[dict[str, str]] = attribute(default_factory=list)


@dataclass(frozen=True)
class _Sentence:
    text: int  # position among the texts of the report
    start: int
    end: int
    words: str
    title: bool
    opens: bool  # first sentence of a paragraph


class CopyDesk:
    """Presents one report to the editor and takes over what the editor improves."""

    def __init__(self, report: UpdateReport):
        self.report = report
        self._urls: list[str] = []
        self._texts: list[tuple[str, str]] = []

        def note(kind: str, text: str) -> str:
            self._texts.append((kind, _LINK.sub(self._shorten, text)))
            return text

        report.map_prose(note)
        self._known = "\n".join(text for _, text in self._texts)
        self._sentences = [
            sentence
            for index, (kind, text) in enumerate(self._texts)
            # A picture repeats its labels, and one that is only a name has no language.
            if kind != "part" or (self._texts.index((kind, text)) == index and self._worded(text))
            for sentence in _sentences(index, kind, text)
        ]

    def request(self) -> str:
        """Every sentence of the report under its number, and what to ask of it."""
        lines: list[str] = []
        shown = -1
        for number, sentence in enumerate(self._sentences, start=1):
            kind = self._texts[sentence.text][0]
            if sentence.text != shown:
                lines.append(f"<{kind}>")
            elif sentence.opens:
                lines.append("")
            shown = sentence.text
            heading = "### " if kind == "body" and sentence.title else ""
            lines.append(f"[{number}] {heading}{sentence.words}")
        language = self.report.language
        certain = [
            f"[{number}] {issue}"
            for number, sentence in enumerate(self._sentences, start=1)
            for issue in _weak_spots(sentence.words, language)
        ]
        sections = [
            ("Announcement", self.report.update_title),
            ("Language", get_language(language).english_name),
            ("What to ask of every sentence", editing_criteria(language)),
            (
                "Found by a program",
                "\n".join(["These sentences are never none.", *certain]) if certain else "",
            ),
            ("Article", "\n".join(lines)),
        ]
        return "\n\n".join(f"## {title}\n{text}" for title, text in sections if text)

    def read(self, answer: str) -> LanguageReview:
        """Score the report by the verdicts of the editor.

        Raises:
            ValueError: The answer does not have the requested form.
        """
        return self._review(self._verdicts(answer))

    def edit(self, answer: str) -> tuple[UpdateReport, LanguageReview]:
        """Take over every rewrite that says the same as the original.

        Raises:
            ValueError: The answer does not have the requested form.
        """
        verdicts = self._verdicts(answer)
        texts = [text for _, text in self._texts]
        parts: dict[str, str] = {}
        rewritten = 0
        refused: Counter[str] = Counter()
        for number in sorted(verdicts, reverse=True):  # from the end, so that positions stay valid
            sentence = self._sentences[number - 1]
            new = self._cleaned(verdicts[number].rewrite, sentence)
            objection = self._objection(sentence, new)
            if objection:
                refused[objection] += 1
                continue
            text = texts[sentence.text]
            texts[sentence.text] = text[: sentence.start] + new + text[sentence.end :]
            if self._texts[sentence.text][0] == "part":
                parts[text] = new
            rewritten += 1
        for index, (kind, text) in enumerate(self._texts):
            if kind == "part":
                texts[index] = parts.get(text, text)

        language = self.report.language
        rest = iter(texts)
        edited = self.report.map_prose(
            lambda *_: tidy_text(_LINK.sub(self._restore, next(rest)), language)
        )
        figures = [
            _as_far_as_it_fits(before, after, language)
            for before, after in zip(self.report.figures, edited.figures)
        ]
        edited = settle_titles(edited.model_copy(update={"figures": figures}))
        return edited, self._review(verdicts, rewritten, dict(refused))

    # ── Reading the answer ─────────────────────────────────────

    def _verdicts(self, answer: str) -> dict[int, Verdict]:
        """Every sentence with a finding, by its number."""
        try:
            entries = Verdicts.model_validate_json(answer).sentences
        except ValidationError as exc:
            raise ValueError("The editor's answer does not have the requested form") from exc
        return {
            entry.n: entry
            for entry in entries
            if entry.severity != "none" and 1 <= entry.n <= len(self._sentences)
        }

    def _review(
        self,
        verdicts: dict[int, Verdict],
        rewritten: int = 0,
        refused: Optional[dict[str, int]] = None,
    ) -> LanguageReview:
        severities = Counter(verdict.severity for verdict in verdicts.values())
        penalty = sum(PENALTY[severity] * count for severity, count in severities.items())
        language = self.report.language
        size = sum(text_length(sentence.words, language) for sentence in self._sentences)
        unit = _PENALTY_LENGTH.get(language, _PENALTY_LENGTH[""])
        score = 100 - penalty * unit / max(size, 1)
        return LanguageReview(
            score=round(max(score, 0.0), 1),
            major=severities["major"],
            minor=severities["minor"],
            categories=dict(Counter(verdict.category or "other" for verdict in verdicts.values())),
            rewritten=rewritten,
            refused=refused or {},
            findings=[
                {
                    "sentence": self._sentences[number - 1].words,
                    **verdict.model_dump(exclude={"n"}),
                }
                for number, verdict in sorted(verdicts.items())
            ],
        )

    # ── Taking over a rewrite ──────────────────────────────────

    def _cleaned(self, rewrite: str, sentence: _Sentence) -> str:
        """The rewrite without what belongs to the form of the request."""
        text = " ".join(rewrite.split())
        text = re.sub(r"^\[\d+\]\s*(?!\()", "", text)
        text = re.sub(rf"^<?{self._texts[sentence.text][0]}(?:>|:)\s*", "", text)
        text = re.sub(r"^#+\s*", "", text)
        if sentence.title:
            return text.rstrip(".。")
        links = _LINK.findall(sentence.words)
        return self._linked(text, links[0]) if len(links) == 1 and "](" not in text else text

    def _linked(self, text: str, link: str) -> str:
        """Give the first sentence of a rewrite the link that the editor forgot to keep."""
        end = _SENTENCE_END.search(text)
        first = text[: end.start()] if end else text
        words = first.rstrip(".。!? ")
        if not words or "[" in words:
            return text
        lead, linked = linked_words(words, self.report.language)
        return f"{lead}[{linked}]({link}){first[len(words):]}{text[len(first):]}"

    def _objection(self, sentence: _Sentence, new: str) -> str:
        """Why a rewrite is not taken over, or an empty string."""
        old, language = sentence.words, self.report.language
        if not new:
            return "empty"
        if new == old:
            return "same"
        if sorted(_LINK.findall(old)) != sorted(_LINK.findall(new)):
            return "link"
        if sorted(_CODE.findall(old)) != sorted(_CODE.findall(new)):
            return "code"
        old, new = (_LINK.sub("]", text) for text in (old, new))
        if _numbers(old) != _numbers(new) and _numbers(old, True) != _numbers(new, True):
            return "number"
        if missing_names(old, new) or missing_names(new, self._known):
            return "name"
        if _turned(old, new, language):
            return "negation"
        kind = self._texts[sentence.text][0]
        prose = not sentence.title and kind not in _PHRASES
        if len(new) > max(len(old) * (1.7 if prose else 1.3), len(old) + (40 if prose else 15)):
            return "length"

        def weak(text: str) -> bool:
            issues = _weak_spots(text, language)
            if sentence.title:
                issues += title_issues([as_title(text, language)], language)
                issues += heading_issues(f"### {text}", language) if kind == "body" else []
            return bool(issues)

        return "phrase" if weak(new) and not weak(old) else ""

    def _worded(self, text: str) -> bool:
        """Whether a label holds words of the report language and not only names."""
        return self.report.language not in ("ko", "ja") or bool(_OWN_SCRIPT.search(text))

    def _shorten(self, link: re.Match[str]) -> str:
        if link[1] not in self._urls:
            self._urls.append(link[1])
        return f"](L{self._urls.index(link[1]) + 1})"

    def _restore(self, link: re.Match[str]) -> str:
        return f"]({self._urls[int(link[1][1:]) - 1]})"


def _sentences(index: int, kind: str, text: str) -> list[_Sentence]:
    """Split one text of a report; lines that hold no prose are left out."""
    if kind in _TITLES or kind in _PHRASES:
        return [_Sentence(index, 0, len(text), text, kind in _TITLES, True)]
    found: list[_Sentence] = []
    position = 0
    fenced = False
    for line in text.split("\n"):
        offset, position = position, position + len(line) + 1
        fence = line.lstrip().startswith("```")
        fenced ^= fence
        if fenced or fence or _SKIPPED_LINE.match(line) or FIGURE_MARK.fullmatch(line):
            continue
        title = line.lstrip().startswith("#")
        lead = _LEAD.match(line)
        begin = lead.end() if lead else 0
        opens = True
        stops = [] if title else [end.span() for end in _SENTENCE_END.finditer(line, begin)]
        for stop, following in [*stops, (len(line.rstrip()), len(line))]:
            words = line[begin:stop]
            if words:
                start = offset + begin
                found.append(_Sentence(index, start, start + len(words), words, title, opens))
                opens = False
            begin = following
    return found


def _weak_spots(text: str, language: str) -> list[str]:
    """What code recognizes as weak for certain, with the way out."""
    issues = phrase_issues(text, language)
    if language == "ko":
        spoken = [f'"{word[0]}"' for word in _SWITCH.finditer(text) if "활성" not in word[0]]
        issues += [f"{_WRITTEN}: {', '.join(spoken)}"] if spoken else []
    return issues


def _turned(old: str, new: str, language: str) -> bool:
    """Whether a rewrite denies what the sentence says, or switches on what is off."""
    if language != "ko":
        negation = _NEGATION.get(language, _NEGATION[""])
        return bool(negation.search(old)) != bool(negation.search(new))
    (off, denied), (now_off, now_denied) = _stance(old), _stance(new)
    changed = denied != now_denied
    if len(off) == len(now_off) == 1:
        # 켜지는 것은 아니다 became 활성화되지 않는다: with both changed, the meaning is the same.
        return (off != now_off) != changed
    if (True in off) != (True in now_off):
        # Only one of them says "off" with a word for it, the other one as in 해제하다 or 쓰지 않다.
        other, denies = (new, now_denied) if True in off else (old, denied)
        return changed if _STOPPED.search(other) else not denies
    return changed


def _stance(text: str) -> tuple[set[bool], bool]:
    """Whether a Korean sentence says that something is off, and whether it denies the rest."""
    off = {bool(word["off"]) != bool(word["undone"]) for word in _SWITCH.finditer(text)}
    return off, bool(_NEGATION["ko"].search(_SWITCH.sub("", text)))


def _numbers(text: str, spelled_out: bool = False) -> list[str]:
    """Numbers of a sentence; on request also Korean numerals, as in 여섯 리전 for 6개 리전."""
    if spelled_out:
        text = _KOREAN_NUMERAL.sub(lambda word: f"{_KOREAN_NUMERALS[word[1]]} ", text)
    return sorted(_NUMBER.findall(text))


def _as_far_as_it_fits(before: Figure, after: Figure, language: str) -> Figure:
    """The edited picture; its labels stay as they were when the new ones do not fit."""
    if before.texts == after.texts or not scene_problems(after, language):
        return after
    around = 1 + bool(before.caption)
    titled = before.with_texts([*after.texts[:around], *before.texts[around:]])
    return before if scene_problems(titled, language) else titled
