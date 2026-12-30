"""The digest email: a front page with every update, followed by the report of each one.

The front page is laid out like that of a newspaper. The update that matters most leads, other
updates that ask for action follow in pairs, the rest stands in columns. What lies outside the work
of a subscriber is not left out but folded into one line at the end, and its report comes last.

Every headline leads to its report further down in the same mail. Many reports follow each other,
so each opens with a band that carries its number and closes with a line that names what ended.
"""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Callable, Mapping, Optional, Sequence

from src.agent.models import ImpactGroup, RoleFit, UpdateReport
from src.email.pictures import InlineImage, PictureKey, draw_pictures
from src.i18n import get_language
from src.i18n.labels import get_labels
from src.illustration.scenes import date_words
from src.report_html import (
    COLORS,
    EMAIL,
    countdown,
    escape,
    font_stack,
    group_names,
    portal_query_url,
    prose,
    render_columns,
    render_facts,
    render_sections,
    render_switch,
    render_text,
    resource_total,
    safe_link,
)
from src.rss.parser import AzureUpdate

MAX_ARTICLES = 30
MAX_SUBJECT_CHARS = 120
_ASSETS = Path(__file__).resolve().parent / "assets"
_ORDER = {"high": 0, "medium": 1, "low": 2, "": 3}
_SECTIONS = ("action", "relevant", "other", "aside")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")

_INK, _BODY, _MUTED = COLORS["ink"], COLORS["body"], COLORS["muted"]
_SMALL = f"font-size:12.5px;line-height:20px;color:{_MUTED};"
_LINE = "font-size:13.5px;line-height:22px;"
# Headline and text of a story by its place on the front page.
_STORIES = {
    "lead": (
        "margin:0 0 10px;font-size:30.5px;line-height:41px;letter-spacing:-1.3px;",
        f"margin:0 0 10px;font-size:16px;line-height:28px;color:{_BODY};",
    ),
    "wide": (
        "margin:0 0 6px;font-size:21.5px;line-height:30px;letter-spacing:-.7px;",
        f"margin:0 0 8px;font-size:14.5px;line-height:25px;color:{_BODY};",
    ),
    "half": (
        "margin:0 0 6px;font-size:19px;line-height:27px;letter-spacing:-.6px;",
        f"margin:0 0 8px;font-size:14.5px;line-height:25px;color:{_BODY};",
    ),
    "column": (
        "margin:0 0 6px;font-size:16px;line-height:24px;letter-spacing:-.4px;",
        f"margin:0 0 7px;{_LINE}color:{_BODY};",
    ),
}
# The width of the mail. It follows the pane of the reader up to this limit; Outlook on Windows
# lays out one fixed width, which has to fit into the pane of a laptop.
_WIDTH, _OUTLOOK_WIDTH = 828, 740


@dataclass(frozen=True)
class DigestItem:
    """One update as one recipient sees it; ``report`` is missing when unexplained."""

    update: AzureUpdate
    report: Optional[UpdateReport] = None
    archive_url: str = ""
    role_fit: Optional[RoleFit] = None

    @property
    def folded(self) -> bool:
        """Whether the update belongs to the work of others and is shown as one closed line."""
        return bool(self.report and self.role_fit and self.role_fit.level == "low")


@dataclass(frozen=True)
class DigestMessage:
    """Rendered email parts."""

    subject: str
    html: str
    text: str
    images: tuple[InlineImage, ...] = ()

    def standalone_html(self) -> str:
        """HTML that carries its images itself, to be opened in a browser."""
        html = self.html
        for image in self.images:
            data = base64.b64encode(image.content).decode("ascii")
            html = html.replace(f"cid:{image.content_id}", f"data:image/png;base64,{data}")
        return html


@lru_cache(maxsize=4)
def _css(name: str) -> str:
    """Style sheet without its comments, because every mail carries it."""
    text = (_ASSETS / name).read_text(encoding="utf-8")
    return re.sub(r"(?s)/\*.*?\*/\s*", "", text).strip()


def _section(item: DigestItem) -> str:
    if item.report is None:
        return "other"
    if item.folded:
        return "aside"
    if item.report.actions:
        return "action"
    return "relevant" if item.report.applies else "other"


def _rank(item: DigestItem) -> tuple[int, int, int, int, int]:
    report, section = item.report, _SECTIONS.index(_section(item))
    if report is None:
        return section, 1, len(_ORDER), 0, 0
    fit = item.role_fit.level if item.role_fit else ""
    return (
        section,
        0 if report.actions else 1,
        _ORDER[fit],
        _ORDER[report.importance],
        _ORDER[report.impact_level],
    )


@dataclass(frozen=True)
class _Edition:
    """What the parts of one digest have in common."""

    labels: dict[str, str]
    today: date
    numbers: dict[int, int]  # place of a report in the mail by the id() of its item
    pictures: Mapping[PictureKey, InlineImage]

    def target(self, item: DigestItem) -> tuple[str, str]:
        """Where a headline leads and the words for it: the report below, the Archive, the source."""
        number = self.numbers.get(id(item))
        if number:
            return f"#article-{number}", f"{escape(self.labels['digest_read'])} &darr;"
        if item.report and item.archive_url:
            words = escape(self.labels["open_in_archive"])
            return escape(item.archive_url), f"{words} &rarr;"
        words = escape(self.labels["original_announcement"])
        return safe_link(item.update.link), f"{words} &rarr;"

    def place(self, item: DigestItem) -> str:
        """Anchor of a story, to which the end of its report leads back."""
        number = self.numbers.get(id(item))
        return f'<a name="story-{number}" id="story-{number}"></a>' if number else ""


def build_digest(
    items: Sequence[DigestItem],
    *,
    date_range: str = "",
    language: str = "ko",
    today: Optional[date] = None,
    with_pictures: bool = True,
) -> DigestMessage:
    """Render the digest of one period for one recipient.

    Args:
        items: Updates in any order.
        date_range: Period of the digest, for example ``2026-12-14 ~ 2026-12-20``.
        language: Language of the labels. Reports are rendered as they are.
        today: Reference day of the countdown to a deadline.
        with_pictures: Whether the mail can carry images. Otherwise scenes are told in words.

    Returns:
        Subject, HTML, plain text, and the images the HTML refers to.
    """
    labels = get_labels(language)
    ordered = sorted(items, key=_rank)
    articles = _articles(ordered)
    edition = _Edition(
        labels,
        today or datetime.now(timezone.utc).date(),
        {id(item): number for number, item in enumerate(articles, start=1)},
        draw_pictures([item.report for item in articles if item.report]) if with_pictures else {},
    )
    counts = {name: sum(_section(item) == name for item in ordered) for name in _SECTIONS}
    summary = " · ".join(
        labels[f"digest_count_{name}"].format(count=number)
        for name, number in counts.items()
        if number
    )
    issue, period = _period(date_range, labels)
    subject = f"[AzBrief] {summary}" + (f" | {period}" if period else "")
    # A paper carries its date where it has no number.
    issue = issue or date_words(edition.today.isoformat(), labels)
    status = ["" if period == issue else period, labels["digest_total"].format(total=len(items))]
    if counts["action"]:
        status.append(labels["digest_count_action"].format(count=counts["action"]))
    deadlines = [item.report.deadline for item in ordered if item.report and not item.folded]
    first = min((day for day in deadlines if day), default="")
    deadline = (
        labels["digest_first_deadline"].format(date=date_words(first, labels)) if first else ""
    )
    body = "".join(
        [
            _masthead(labels, issue, status, deadline),
            _front_page(ordered, edition),
            *(_article(item, edition) for item in articles),
            _footer(labels),
        ]
    )
    preheader = " / ".join(item.report.headline for item in ordered[:3] if item.report)
    return DigestMessage(
        subject=subject if len(subject) <= MAX_SUBJECT_CHARS else subject[:MAX_SUBJECT_CHARS] + "…",
        html=_document(body, labels["digest_title"], preheader, language),
        text=_text(ordered, articles, labels, period, summary),
        images=tuple(edition.pictures.values()),
    )


def _period(date_range: str, labels: Mapping[str, str]) -> tuple[str, str]:
    """Number of the week and the days of a digest in the words of the language."""
    try:
        days = [date.fromisoformat(day) for day in _DAY.findall(date_range)]
    except ValueError:
        days = []
    if not days:
        return "", date_range
    first, last = days[0], days[-1]
    week = first.isocalendar()
    if week.weekday != 1 or last - first != timedelta(days=6):
        return "", " – ".join(date_words(day.isoformat(), labels) for day in days)
    key = "digest_period_month" if first.month == last.month else "digest_period"
    period = labels[key].format(
        month=first.month,
        day=first.day,
        name=first.strftime("%B"),
        to_month=last.month,
        to_day=last.day,
        to_name=last.strftime("%B"),
    )
    return labels["digest_issue"].format(year=week.year, week=week.week), period


def _articles(items: Sequence[DigestItem]) -> list[DigestItem]:
    """Updates whose report is part of the mail, in the order of the front page.

    That is every explained one. The limit is for the week of a large conference. Behind it stay
    those that ask for action, and folded ones that are not in the Archive, because the front page
    tells nothing but their title.
    """
    explained = [item for item in items if item.report]
    return [
        item
        for position, item in enumerate(explained)
        if position < MAX_ARTICLES
        or (not item.archive_url if item.folded else item.report and item.report.actions)
    ]


def _document(body: str, title: str, preheader: str, language: str) -> str:
    font = font_stack(language)
    # Korean lines break between words, not inside of them. Japanese has no spaces to break at.
    breaks = "word-break:keep-all;" if language == "ko" else ""
    compatibility = _css("client_compat.css").replace("__FONT_STACK__", font)
    return f"""<!DOCTYPE html>
<html lang="{escape(get_language(language).lang_attr)}">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="color-scheme" content="light only">
<title>{escape(title)}</title>
<style type="text/css">
{_css("responsive.css")}
</style>
<style type="text/css">
{compatibility}
</style>
<!--[if !mso]><!--><style type="text/css">
{_css("interaction.css")}
</style><!--<![endif]-->
</head>
<body style="margin:0;padding:0;background-color:#ffffff;font-family:{font};-webkit-text-size-adjust:100%;">
<div aria-hidden="true" style="display:none;max-height:0;overflow:hidden;mso-hide:all;">{escape(preheader)}</div>
<table role="presentation" cellspacing="0" cellpadding="0" width="100%"><tr><td align="center" class="azb-outer" style="padding:28px 10px 40px;font-family:{font};font-size:14.5px;line-height:26px;color:{_BODY};{breaks}word-wrap:break-word;overflow-wrap:anywhere;">
<!--[if mso]><table role="presentation" cellspacing="0" cellpadding="0" width="{_OUTLOOK_WIDTH}" align="center"><tr><td><![endif]-->
<div style="max-width:{_WIDTH}px;margin:0 auto;text-align:left;">
<table role="presentation" cellspacing="0" cellpadding="0" width="100%" style="border-collapse:collapse;table-layout:fixed;">
{body}
</table>
</div>
<!--[if mso]></td></tr></table><![endif]-->
</td></tr></table>
</body>
</html>"""


def _row(content: str, padding: str = "0 20px", style: str = "") -> str:
    return f'<tr><td class="azb-pad" style="padding:{padding};{style}">{content}</td></tr>'


def _unbroken(text: str) -> str:
    """Words that stay on one line, in Outlook as well."""
    return escape(text).replace(" ", "&nbsp;")


def _ruled(content: str, space: int, below: int = 0) -> str:
    """Content below a thin line across the page."""
    return (
        '<table role="presentation" cellspacing="0" cellpadding="0" width="100%"><tr>'
        f'<td style="border-top:1px solid {_INK};padding:{space}px 0 {below}px;">{content}</td></tr></table>'
    )


def _double_rule() -> str:
    """A thick and a thin line, which open the paper."""
    return (
        '<table role="presentation" cellspacing="0" cellpadding="0" width="100%"><tr>'
        f'<td height="3" style="border-top:3px solid {_INK};border-bottom:1px solid {_INK};'
        'font-size:1px;line-height:3px;mso-line-height-rule:exactly;">&nbsp;</td></tr></table>'
    )


def _masthead(labels: Mapping[str, str], issue: str, status: Sequence[str], deadline: str) -> str:
    side = f"vertical-align:bottom;{_SMALL}"
    facts = " · ".join(
        f'<span style="white-space:nowrap;">{escape(part)}</span>' for part in status if part
    )
    if deadline:  # on a phone in a line of its own
        facts += (
            '<span class="azb-dot"> · </span>'
            f'<span class="azb-own" style="white-space:nowrap;">{escape(deadline)}</span>'
        )
    return _row(
        '<a name="top" id="top"></a>'
        '<table role="presentation" cellspacing="0" cellpadding="0" width="100%"><tr>'
        f'<td class="azb-wide" width="32%" style="padding:0 10px 14px 0;{side}">{escape(issue)}</td>'
        '<td align="center" style="padding:0 0 10px;">'
        f'<h1 class="azb-name" style="margin:0;font-size:41.5px;line-height:50px;font-weight:700;letter-spacing:-1.6px;white-space:nowrap;color:{_INK};">AzBrief</h1></td>'
        f'<td class="azb-wide" width="32%" align="right" style="padding:0 0 14px 10px;{side}">{escape(labels["digest_title"])}</td>'
        f"</tr></table>{_double_rule()}"
        '<table role="presentation" cellspacing="0" cellpadding="0" width="100%"><tr>'
        f'<td align="center" style="padding:9px 0;border-bottom:1px solid {COLORS["line"]};">'
        f'<p style="margin:0;{_LINE}color:{_BODY};">{facts}</p>'
        "</td></tr></table>"
    )


# ── Front page ─────────────────────────────────────────────────


def _front_page(items: Sequence[DigestItem], edition: _Edition) -> str:
    """Every update by weight: the lead, what else asks for action, columns, closed lines."""
    stories = [item for item in items if not item.folded]
    folded = [item for item in items if item.folded]
    parts = []
    if stories and stories[0].report:
        lead, *stories = stories
        parts.append(_row(_story(lead, "lead", edition), "28px 20px 18px"))
    elif folded and not any(item.report for item in stories):
        note = escape(edition.labels["digest_all_aside"])
        style = f"margin:0;font-size:14.5px;line-height:26px;color:{_BODY};"
        parts.append(_row(f'<p style="{style}">{note}</p>', "24px 20px"))
    urgent = [item for item in stories if _section(item) == "action"]
    first = len(urgent) % 2  # of an odd number, the most important one gets the whole width
    for row in [urgent[:first], *(urgent[at : at + 2] for at in range(first, len(urgent), 2))]:
        if row:
            parts.append(_row(_story_row(row, "half", edition)))
    for row in _columns([item for item in stories if _section(item) != "action"]):
        parts.append(_row(_story_row(row, "column", edition)))
    if folded:
        parts.append(_row(_folded_list(folded, edition), "4px 20px 0"))
    return "".join(parts)


def _columns(items: Sequence[DigestItem]) -> list[Sequence[DigestItem]]:
    """Rows of up to three stories without a single one left over at the end."""
    rows = []
    while items:
        size = 2 if len(items) in (2, 4) else min(3, len(items))
        rows.append(items[:size])
        items = items[size:]
    return rows


def _story_row(row: Sequence[DigestItem], size: str, edition: _Edition) -> str:
    """Stories next to each other, each below its own line, so that they can also follow in turn."""
    if len(row) == 1 and row[0].report:
        size = "wide"
    return render_columns(
        [_ruled(_story(item, size, edition), 15, 20) for item in row],
        EMAIL,
        "trio" if len(row) == 3 else "pair",
        outlook=True,
    )


def _kind(item: DigestItem, edition: _Edition) -> tuple[str, list[str]]:
    """Color and words for the kind of news; the accent is for what someone has to act on."""
    report, labels = item.report, edition.labels
    if report is None:
        return _MUTED, [labels["digest_unexplained"]]
    words = [labels["digest_needs_action"]] if report.actions else []
    if not report.actions and report.applies:
        words.append(labels["digest_concerns_us"])
    words.append(labels.get(f"archive_category_{report.category}", report.category))
    return (COLORS["accent"] if report.actions else _MUTED), words


def _story(item: DigestItem, size: str, edition: _Edition) -> str:
    """One update on the front page."""
    report, labels = item.report, edition.labels
    headline_style, text_style = _STORIES[size]
    color, kind = _kind(item, edition)
    target, more = edition.target(item)
    headline, text, details = item.update.title, labels["update_not_explained"], ""
    if report is not None:
        headline, text = report.headline, report.summary
        kind.append(countdown(report.deadline, edition.today, labels))
        note = item.role_fit.note if item.role_fit else ""
        if note:
            details = (
                f'<p style="margin:0 0 7px;{_LINE}color:{_BODY};">'
                f'<strong style="color:{_INK};">{escape(labels["role_note"])}</strong> '
                f"{prose(note)}</p>"
            )
        known = [(labels["col_count"], resource_total(report, labels))]
        if report.deadline and size != "column":
            known.insert(0, (labels["deadline"], date_words(report.deadline, labels)))
        facts = " &nbsp;·&nbsp; ".join(
            f'{escape(name)} <strong style="color:{_INK};">{escape(value)}</strong>'
            for name, value in known
        )
        details += f'<p style="margin:0 0 7px;{_SMALL}">{facts}</p>'
    title = prose(headline)
    if target:
        title = f'<a href="{target}" style="color:{_INK};text-decoration:none;">{title}</a>'
        details += f'<p style="margin:0;{_LINE}"><a href="{target}"{EMAIL("more")}>{more}</a></p>'
    name = ' class="azb-lead"' if size == "lead" else ""
    summary = f'<p style="{text_style}">{prose(text)}</p>'
    return (
        f'<p style="margin:0 0 5px;{_SMALL}font-weight:700;color:{color};">{edition.place(item)}'
        f'{escape(" · ".join(word for word in kind if word))}</p>'
        f'<h2{name} style="{headline_style}font-weight:700;color:{_INK};">{title}</h2>'
        + (
            render_columns([summary, details], EMAIL, "pair", outlook=True)
            if size in ("lead", "wide")
            else summary + details
        )
    )


def _folded_list(items: Sequence[DigestItem], edition: _Edition) -> str:
    labels = edition.labels
    rows = "".join(
        f'<tr><td style="padding:9px 0;border-top:1px solid {COLORS["line"]};">'
        f"{_folded_entry(item, edition)}</td></tr>"
        for item in items
    )
    return _ruled(
        f'<h2 style="margin:0 0 2px;font-size:16px;line-height:24px;letter-spacing:-.4px;font-weight:700;color:{_INK};">'
        f'{escape(labels["digest_section_aside"])}</h2>'
        f'<p style="margin:0 0 9px;{_SMALL}">{escape(labels["digest_aside_note"])}</p>'
        f'<table role="presentation" cellspacing="0" cellpadding="0" width="100%">{rows}</table>',
        15,
    )


def _folded_entry(item: DigestItem, edition: _Edition) -> str:
    """The title of an update that others work with; its summary can be opened in place."""
    report, labels = item.report, edition.labels
    assert report is not None
    target, more = edition.target(item)
    small = "font-size:12.5px;font-weight:700;"
    urgent = ""
    if report.actions:
        urgent = (
            f' <strong style="{small}color:{COLORS["accent"]};">'
            f'{_unbroken(labels["digest_needs_action"])}</strong>'
        )
    count = f"{labels['col_count']} {resource_total(report, labels)}"
    summary = f"{prose(report.summary)} {_unbroken(f'({count})')}"
    return (
        f'<p style="margin:0;font-size:14.5px;line-height:23px;">{edition.place(item)}'
        f'<a href="{target}" style="color:{_INK};text-decoration:none;">{prose(report.headline)}</a>'
        f'{urgent}&nbsp; <a href="{target}" style="{small}color:{COLORS["accent"]};text-decoration:none;">'
        f'{more.replace(" ", "&nbsp;")}</a> {render_switch("summary", labels, summary)}</p>'
    )


# ── Reports ────────────────────────────────────────────────────


def _article(item: DigestItem, edition: _Edition) -> str:
    """The whole explainer between its header and its footer.

    The summary stands on the front page and is not repeated, except for a folded update.
    """
    report, labels, number = item.report, edition.labels, edition.numbers[id(item)]
    assert report is not None
    about = [
        escape(", ".join(item.update.azure_services[:3])),
        escape(labels["reading_time"].format(minutes=report.reading_minutes)),
    ]
    source = safe_link(item.update.link)
    if source:
        name = labels["original_announcement"]
        if item.update.published_date:
            day = item.update.published_date.date().isoformat()
            name = labels["announced"].format(date=date_words(day, labels))
        about.append(f'<a href="{source}"{EMAIL("link")}>{_unbroken(name)}</a>')
    if item.archive_url:
        url = escape(item.archive_url)
        about.append(f'<a href="{url}"{EMAIL("link")}>{_unbroken(labels["open_in_archive"])}</a>')
    lead = f'<p style="{_STORIES["lead"][1]}">{prose(report.summary)}</p>' if item.folded else ""
    images = {
        figure.id: f"cid:{edition.pictures[report.update_id, figure.id].content_id}"
        for figure in report.figures
        if (report.update_id, figure.id) in edition.pictures
    }
    role_level = item.role_fit.level if item.role_fit else ""
    content = "".join(
        (f'<h2{EMAIL("h2")}>{escape(heading)}</h2>' if heading else "") + section
        for _, heading, section in render_sections(
            report, labels, EMAIL, _full_list(item, labels), images
        )
    )
    anchor = f'<a name="article-{number}" id="article-{number}"></a>'
    return _row(
        # The anchor stands above the band, so that a mail app does not cover it with its toolbar.
        f'<p style="margin:0;font-size:1px;line-height:24px;">{anchor}&nbsp;</p>'
        f"{_opening(item, edition)}"
        f'<h1 class="azb-title" style="margin:18px 0 8px;font-size:27px;line-height:38px;letter-spacing:-1px;font-weight:700;color:{_INK};">'
        f"{prose(report.headline)}</h1>{lead}"
        f'<p style="margin:0 0 18px;{_SMALL}">{" · ".join(part for part in about if part)}</p>'
        f"{render_facts(report, labels, EMAIL, edition.today, role_level)}{content}"
        f"{_closing(item, edition)}",
        "32px 20px 0",
        f"font-size:14.5px;line-height:26px;color:{_BODY};",
    )


def _band_color(item: DigestItem) -> str:
    return COLORS["accent"] if item.report and item.report.actions else _INK


def _opening(item: DigestItem, edition: _Edition) -> str:
    """Header of a report: its number among the reports of the mail, and what kind of news it is."""
    labels, color = edition.labels, _band_color(item)
    number = labels["report_number"].format(
        number=edition.numbers[id(item)], total=len(edition.numbers)
    )
    kind = _kind(item, edition)[1]
    if item.folded:
        kind.insert(0, labels["digest_outside"])
    cell = (
        f'bgcolor="{color}" style="background-color:{color};padding:8px 14px;font-size:12.5px;'
        'line-height:20px;font-weight:700;color:#ffffff;"'
    )
    return (
        '<table role="presentation" cellspacing="0" cellpadding="0" width="100%"><tr>'
        f"<td {cell}>{_unbroken(number)}</td>"
        f'<td align="right" {cell}>{escape(" · ".join(kind))}</td></tr></table>'
    )


def _closing(item: DigestItem, edition: _Edition) -> str:
    """Footer of a report: what ended here, and the way back to its story on the front page."""
    assert item.report is not None
    labels, number = edition.labels, edition.numbers[id(item)]
    cell = (
        f'style="padding:11px 0 12px;border-top:1px solid {_INK};'
        f'border-bottom:4px solid {_band_color(item)};vertical-align:top;"'
    )
    return (
        f"{EMAIL.gap(24)}"
        '<table role="presentation" cellspacing="0" cellpadding="0" width="100%"><tr>'
        f'<td {cell}><p style="margin:0;{_SMALL}"><strong style="color:{_INK};">'
        f'{_unbroken(labels["report_end"].format(number=number))}</strong> · '
        f"{prose(item.report.headline)}</p></td>"
        f'<td width="96" align="right" {cell}><p style="margin:0;font-size:12.5px;line-height:20px;">'
        f'<a href="#story-{number}"{EMAIL("more")}>{_unbroken(labels["report_back"])}&nbsp;&uarr;</a>'
        "</p></td></tr></table>"
    )


def _full_list(
    item: DigestItem, labels: Mapping[str, str]
) -> Callable[[Sequence[ImpactGroup]], str]:
    """Link below large groups: the Archive, or the queries for readers without access to it."""

    def links(groups: Sequence[ImpactGroup]) -> str:
        targets = [(f"{item.archive_url}#environment", labels["group_full_list"])]
        if not item.archive_url:
            name, kinds = labels["archive_open_query"], group_names(groups)
            targets = [
                (
                    portal_query_url(group.kql),
                    f"{name} ({kinds[group.id]})" if len(groups) > 1 else name,
                )
                for group in groups
            ]
        return "".join(
            f'<p style="margin:0 0 12px;{_LINE}"><a href="{escape(url)}"{EMAIL("more")}>'
            f"{escape(name)} &rarr;</a></p>"
            for url, name in targets
            if url
        )

    return links


def _footer(labels: Mapping[str, str]) -> str:
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    note = escape(labels["disclaimer_body"])
    return _row(f'<p style="margin:0;{_SMALL}">{note}<br>AzBrief · {generated}</p>', "44px 20px 0")


def _text(
    items: Sequence[DigestItem],
    articles: Sequence[DigestItem],
    labels: Mapping[str, str],
    period: str,
    summary: str,
) -> str:
    lines = [f"AzBrief — {labels['digest_title']}", period, summary]
    current = ""
    for item in items:
        name = _section(item)
        if name != current:
            current = name
            lines += ["", f"[{labels[f'digest_section_{name}']}]"]
        if item.report is None:
            lines += [
                f"- {item.update.title}",
                f"  {labels['update_not_explained']}",
                f"  {item.update.link}",
            ]
            continue
        if item.folded:
            urgent = f" ({labels['digest_needs_action']})" if item.report.actions else ""
            lines += [f"- {item.report.headline}{urgent}"]
            if item not in articles:
                lines.append(f"  {item.archive_url or item.update.link}")
            continue
        lines += [f"- {item.report.headline}", f"  {item.report.summary}"]
        if item.role_fit and item.role_fit.note:
            lines.append(f"  {labels['role_note']}: {item.role_fit.note}")
        if item not in articles:
            lines.append(f"  {item.archive_url or item.update.link}")
    for number, item in enumerate(articles, start=1):
        assert item.report is not None
        opening = labels["report_number"].format(number=number, total=len(articles))
        lines += ["", "", "=" * 60, opening, "=" * 60, "", render_text(item.report, labels)]
        lines += ["", item.update.link]
        if item.archive_url:
            lines.append(f"{labels['open_in_archive']}: {item.archive_url}")
        lines += ["", f"--- {labels['report_end'].format(number=number)} ---"]
    return "\n".join([*lines, "", "-" * 60, labels["disclaimer_body"]])
