"""The digest email: every update in one list, full articles only where they matter.

An article is included when it asks for action, concerns existing resources, or is important in
itself, and always in a short digest. The rest is a headline and one sentence with a link.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Callable, Optional, Sequence

from src.agent.models import ImpactGroup, RoleFit, UpdateReport, retirement_countdowns
from src.i18n import get_language
from src.i18n.labels import get_labels
from src.report_html import (
    COLORS,
    EMAIL,
    FONT_STACK,
    LEVEL_COLORS,
    escape,
    portal_query_url,
    render_sections,
    render_text,
    safe_link,
)
from src.rss.parser import AzureUpdate

MAX_ARTICLES = 12
SHORT_DIGEST = 3
MAX_SUBJECT_CHARS = 120
_ASSETS = Path(__file__).resolve().parent / "assets"
_ORDER = {"high": 0, "medium": 1, "low": 2, "": 3}
_SECTIONS = ("action", "relevant", "other")


@dataclass(frozen=True)
class DigestItem:
    """One update as one recipient sees it; ``report`` is missing when unexplained."""

    update: AzureUpdate
    report: Optional[UpdateReport] = None
    archive_url: str = ""
    role_fit: Optional[RoleFit] = None


@dataclass(frozen=True)
class DigestMessage:
    """Rendered email parts."""

    subject: str
    html: str
    text: str


@lru_cache(maxsize=4)
def _css(name: str) -> str:
    return (_ASSETS / name).read_text(encoding="utf-8")


def _section(item: DigestItem) -> str:
    if item.report is None:
        return "other"
    if item.report.actions:
        return "action"
    return "relevant" if item.report.applies else "other"


def _rank(item: DigestItem) -> tuple[int, int, int, int]:
    report = item.report
    if report is None:
        return len(_SECTIONS), 3, 3, 3
    fit = item.role_fit.level if item.role_fit else ""
    return (
        _SECTIONS.index(_section(item)),
        _ORDER[fit],
        _ORDER[report.importance],
        _ORDER[report.impact_level],
    )


def build_digest(
    items: Sequence[DigestItem],
    *,
    date_range: str = "",
    language: str = "ko",
    today: Optional[date] = None,
) -> DigestMessage:
    """Render the digest of one period for one recipient.

    Args:
        items: Updates in any order.
        date_range: Period shown in the masthead and the subject.
        language: Language of the labels. Reports are rendered as they are.
        today: Reference day of the retirement countdown.

    Returns:
        Subject, HTML, and plain text.
    """
    labels = get_labels(language)
    ordered = sorted(items, key=_rank)
    articles = _articles(ordered)
    anchors = {id(item): f"article-{number}" for number, item in enumerate(articles, start=1)}
    counts = {name: sum(_section(item) == name for item in ordered) for name in _SECTIONS}
    summary = " · ".join(
        labels[f"digest_count_{name}"].format(count=number)
        for name, number in counts.items()
        if number
    )
    subject = f"[AzBrief] {summary}" + (f" | {date_range}" if date_range else "")
    countdown = _countdown(ordered, labels, today or datetime.now(timezone.utc).date())
    body = "".join(
        [
            _masthead(labels, date_range),
            _introduction(labels, len(ordered), summary),
            _contents(ordered, anchors, labels),
            countdown,
            *(_article(item, anchors[id(item)], labels) for item in articles),
            _footer(labels),
        ]
    )
    preheader = " / ".join(item.report.headline for item in ordered[:3] if item.report)
    return DigestMessage(
        subject=subject if len(subject) <= MAX_SUBJECT_CHARS else subject[:MAX_SUBJECT_CHARS] + "…",
        html=_document(body, labels["digest_title"], preheader, get_language(language).lang_attr),
        text=_text(ordered, articles, labels, date_range, summary),
    )


def _articles(items: Sequence[DigestItem]) -> list[DigestItem]:
    """Items shown in full; the limit never drops one that asks for action."""
    wanted = [
        item
        for item in items
        if item.report
        and (item.report.needs_full_text or not item.archive_url or len(items) <= SHORT_DIGEST)
    ]
    return [
        item
        for position, item in enumerate(wanted)
        if position < MAX_ARTICLES or (item.report and item.report.actions)
    ]


def _document(body: str, title: str, preheader: str, language: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="{escape(language)}">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="color-scheme" content="light only">
<title>{escape(title)}</title>
<style type="text/css">
{_css("client_compat.css")}
{_css("responsive.css")}
</style>
</head>
<body style="margin:0;padding:0;background-color:#ffffff;font-family:{FONT_STACK};font-size:14px;line-height:1.7;color:{COLORS['body']};-webkit-text-size-adjust:100%;">
<div aria-hidden="true" style="display:none;max-height:0;overflow:hidden;mso-hide:all;">{escape(preheader)}</div>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%"><tr><td align="center" class="azb-outer" style="padding:24px 10px 40px;">
<!--[if mso]><table role="presentation" cellspacing="0" cellpadding="0" border="0" width="640" align="center"><tr><td><![endif]-->
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" align="center" class="azb-card" style="max-width:640px;border-collapse:collapse;table-layout:fixed;">
{body}
</table>
<!--[if mso]></td></tr></table><![endif]-->
</td></tr></table>
</body>
</html>"""


def _row(content: str, padding: str = "0 20px 24px") -> str:
    return f'<tr><td class="azb-pad" style="padding:{padding};overflow-wrap:anywhere;">{content}</td></tr>'


def _masthead(labels: dict[str, str], date_range: str) -> str:
    return _row(
        '<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" '
        f'style="border-bottom:1px solid {COLORS["ink"]};"><tr>'
        f'<td style="padding:0 0 14px;font-size:26px;font-weight:700;line-height:1.2;color:{COLORS["ink"]};">AzBrief</td>'
        f'<td align="right" style="padding:0 0 14px;vertical-align:bottom;font-size:12px;line-height:1.6;color:{COLORS["muted"]};">'
        f'{escape(labels["email_report_label"])}<br>{escape(date_range)}</td></tr></table>',
        "20px 20px 0",
    )


def _introduction(labels: dict[str, str], total: int, summary: str) -> str:
    return _row(
        f'<h1 class="azb-title" style="margin:0 0 10px;font-size:32px;line-height:1.25;font-weight:700;color:{COLORS["ink"]};">'
        f'{escape(labels["digest_title"])}</h1>'
        f'<p style="margin:0;font-size:14px;line-height:1.7;color:{COLORS["body"]};">'
        f'{escape(labels["digest_total"].format(total=total))} · <strong>{escape(summary)}</strong></p>',
        "28px 20px 20px",
    )


def _contents(items: Sequence[DigestItem], anchors: dict[int, str], labels: dict[str, str]) -> str:
    parts = ['<a name="contents" id="contents"></a>']
    with_role = any(item.role_fit for item in items)
    current = ""
    for item in items:
        name = _section(item)
        if name != current:
            current = name
            parts.append(
                f'<h2 style="margin:20px 0 0;padding:0 0 8px;border-bottom:1px solid {COLORS["ink"]};'
                f'font-size:16px;line-height:1.4;font-weight:700;color:{COLORS["editorial"]};">'
                f'{escape(labels[f"digest_section_{name}"])}</h2>'
            )
        parts.append(_entry(item, anchors.get(id(item), ""), labels, with_role))
    return _row("".join(parts))


def _entry(item: DigestItem, anchor: str, labels: dict[str, str], with_role: bool) -> str:
    report = item.report
    title_style = f"color:{COLORS['ink']};font-size:16px;font-weight:700;line-height:1.5;text-decoration:none;"
    if report is None:
        link = safe_link(item.update.link)
        title = escape(item.update.title)
        copy = (f'<a href="{link}" style="{title_style}">{title}</a>' if link else title) + (
            f'<p style="margin:6px 0 0;font-size:13px;line-height:1.6;color:{COLORS["muted"]};">'
            f"{escape(labels['update_not_explained'])}</p>"
        )
        levels = ""
    else:
        target = f"#{anchor}" if anchor else escape(item.archive_url or item.update.link)
        copy = (
            f'<a href="{target}" style="{title_style}">{escape(report.headline)}</a>'
            f'<p style="margin:6px 0 0;font-size:14px;line-height:1.7;color:{COLORS["body"]};">'
            f"{escape(report.summary)}</p>"
        )
        if item.role_fit and item.role_fit.note:
            copy += (
                f'<p style="margin:6px 0 0;font-size:13px;line-height:1.6;color:{COLORS["accent"]};">'
                f'<strong>{escape(labels["role_note"])}</strong> {escape(item.role_fit.note)}</p>'
            )
        levels = _levels(item, labels, with_role)
    return (
        '<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" '
        f'class="azb-entry" style="border-bottom:1px solid {COLORS["line"]};"><tr>'
        f'<td class="azb-entry-copy" style="padding:14px 0;vertical-align:top;">{copy}</td>'
        f'<td class="azb-entry-levels" width="150" align="right" style="padding:14px 0 14px 12px;vertical-align:top;">{levels}</td>'
        "</tr></table>"
    )


def _levels(item: DigestItem, labels: dict[str, str], with_role: bool) -> str:
    report = item.report
    assert report is not None
    values = [("col_importance", report.importance), ("col_impact", report.impact_level)]
    if with_role:
        values.append(("col_job_relevance", item.role_fit.level if item.role_fit else ""))
    chips = []
    for key, level in values:
        if not level:
            continue
        color, background = LEVEL_COLORS[level]
        chips.append(
            f'<span class="azb-level" style="display:inline-block;margin:0 4px 4px 0;padding:3px 8px;'
            f'background-color:{background};font-size:12px;line-height:18px;white-space:nowrap;color:{COLORS["muted"]};">'
            f'{escape(labels[key])} <strong style="color:{color};">{escape(labels[f"level_{level}"])}</strong></span>'
        )
    return " ".join(chips)


def _countdown(items: Sequence[DigestItem], labels: dict[str, str], today: date) -> str:
    rows = retirement_countdowns([item.report for item in items if item.report], today)
    if not rows:
        return ""
    lines = []
    for days, report in rows[:8]:
        color = (
            COLORS["danger"]
            if days <= 90
            else COLORS["warning"] if days <= 365 else COLORS["success"]
        )
        mark = f"D-{days}" if days >= 0 else f"D+{-days}"
        lines.append(
            f'<tr><td width="76" style="padding:10px 10px 10px 0;border-bottom:1px solid {COLORS["line"]};'
            f'vertical-align:top;font-size:15px;font-weight:700;color:{color};white-space:nowrap;">{mark}</td>'
            f'<td style="padding:10px 0;border-bottom:1px solid {COLORS["line"]};font-size:14px;line-height:1.6;color:{COLORS["ink"]};">'
            f"{escape(report.headline)}<br>"
            f'<span style="font-size:12px;color:{COLORS["muted"]};">{escape(report.effective_date)}</span></td></tr>'
        )
    return _row(
        f'<h2 style="margin:0 0 4px;font-size:16px;font-weight:700;color:{COLORS["editorial"]};">'
        f'{escape(labels["retirement_countdown"])}</h2>'
        '<table cellspacing="0" cellpadding="0" border="0" width="100%" style="border-collapse:collapse;">'
        f"{''.join(lines)}</table>"
    )


def _article(item: DigestItem, anchor: str, labels: dict[str, str]) -> str:
    report = item.report
    assert report is not None
    published = item.update.published_date.date().isoformat() if item.update.published_date else ""
    source = safe_link(item.update.link)
    links = [f'<a href="#contents"{EMAIL("link")}>{escape(labels["email_back_to_contents"])}</a>']
    if source:
        links.insert(
            0, f'<a href="{source}"{EMAIL("link")}>{escape(labels["original_announcement"])}</a>'
        )
    if item.archive_url:
        links.insert(
            1,
            f'<a href="{escape(item.archive_url)}"{EMAIL("link")}>{escape(labels["open_in_archive"])}</a>',
        )
    meta = " · ".join(
        part
        for part in (
            published,
            ", ".join(item.update.azure_services[:3]),
            labels["reading_time"].format(minutes=report.reading_minutes),
        )
        if part
    )
    head = (
        f'<a name="{anchor}" id="{anchor}"></a>'
        f'<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="border-top:2px solid {COLORS["ink"]};"><tr>'
        f'<td style="padding:18px 0 0;">'
        f'<p style="margin:0 0 8px;font-size:12px;line-height:1.6;color:{COLORS["muted"]};">{escape(meta)}</p>'
        f'<h1 class="azb-title" style="margin:0 0 10px;font-size:26px;line-height:1.35;font-weight:700;color:{COLORS["ink"]};word-break:keep-all;overflow-wrap:anywhere;">'
        f"{escape(report.headline)}</h1>"
        f'<p style="margin:0 0 10px;font-size:16px;line-height:1.7;color:{COLORS["ink"]};">{escape(report.summary)}</p>'
        f'<p style="margin:0 0 6px;">{_levels(item, labels, item.role_fit is not None)}</p>'
        f'<p style="margin:0 0 18px;font-size:12px;line-height:1.7;color:{COLORS["muted"]};">{escape(item.update.title)}<br>{" · ".join(links)}</p>'
        "</td></tr></table>"
    )
    sections = "".join(
        (f'<h2{EMAIL("h2")}>{escape(heading)}</h2>' if heading else "") + content
        for _, heading, content in render_sections(report, labels, EMAIL, _full_list(item, labels))
    )
    return _row(head + sections, "8px 20px 28px")


def _full_list(item: DigestItem, labels: dict[str, str]) -> Callable[[ImpactGroup], str]:
    """Link below a large group: the Archive, or the query for readers without access to it."""

    def link(group: ImpactGroup) -> str:
        url, label = f"{item.archive_url}#environment", "group_full_list"
        if not item.archive_url:
            url, label = portal_query_url(group.kql), "archive_open_query"
        if not url:
            return ""
        return f'<p{EMAIL("small")}><a href="{escape(url)}"{EMAIL("link")}>{escape(labels[label])}</a></p>'

    return link


def _footer(labels: dict[str, str]) -> str:
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return _row(
        f'<p style="margin:0;padding:16px 0 0;border-top:1px solid {COLORS["line"]};font-size:12px;line-height:1.7;color:{COLORS["muted"]};">'
        f'{escape(labels["disclaimer_body"])}<br>AzBrief · {generated}</p>'
    )


def _text(
    items: Sequence[DigestItem],
    articles: Sequence[DigestItem],
    labels: dict[str, str],
    date_range: str,
    summary: str,
) -> str:
    lines = [f"AzBrief — {labels['digest_title']}", date_range, summary]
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
        lines += [f"- {item.report.headline}", f"  {item.report.summary}"]
        if item.role_fit and item.role_fit.note:
            lines.append(f"  {labels['role_note']}: {item.role_fit.note}")
        if item not in articles:
            lines.append(f"  {item.archive_url or item.update.link}")
    for item in articles:
        assert item.report is not None
        lines += ["", "=" * 60, "", render_text(item.report, labels), "", item.update.link]
        if item.archive_url:
            lines.append(f"{labels['open_in_archive']}: {item.archive_url}")
    return "\n".join([*lines, "", "-" * 60, labels["disclaimer_body"]])
