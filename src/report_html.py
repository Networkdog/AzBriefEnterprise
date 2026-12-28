"""One renderer for finished explainers, shared by the digest email and the Archive.

The markup is table based because Outlook lays out nothing else. A :class:`Theme` supplies the
styling: CSS classes alone for the Archive, classes plus inline styles for email clients.
Reports contain model output and text from documents, so every value is escaped before any
markup is added and links are limited to official hosts.
"""

from __future__ import annotations

import html
import re
from typing import Callable, Mapping, Optional, Sequence
from urllib.parse import quote, urlsplit

from src.agent.models import (
    FIGURE_MARK,
    ActionItem,
    AffectedResource,
    Figure,
    ImpactGroup,
    UpdateReport,
)
from src.services.microsoft_learn import ALLOWED_FETCH_DOMAINS, DOCUMENTATION_REDIRECT_DOMAINS

LINK_HOSTS = ALLOWED_FETCH_DOMAINS | DOCUMENTATION_REDIRECT_DOMAINS | {"portal.azure.com"}
LISTED_RESOURCES = 12
EXAMPLES_PER_SUBSCRIPTION = 2
MAX_PORTAL_URL = 2_000  # Outlook cuts off longer links

_INLINE = re.compile(r"(`[^`\n]+`)|\[([^\]\n]+)\]\(([^)\s]+)\)|\*\*(.+?)\*\*")
_HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*$")
_LIST_ITEM = re.compile(r"^\s*(?:[-*•]|(\d+)[.)])\s+(.+)$")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)*\|?\s*$")
_EMAIL_IMAGES = (".png", ".jpg", ".jpeg", ".gif")

COLORS = {
    "ink": "#202124",
    "body": "#404348",
    "muted": "#62666d",
    "line": "#dedfe3",
    "wash": "#f6f6f7",
    "accent": "#365b8c",
    "accent_wash": "#eef2f7",
    "editorial": "#a92336",
    "danger": "#a2383e",
    "warning": "#805e1c",
    "success": "#356651",
}
LEVEL_COLORS = {
    "high": (COLORS["danger"], "#faecee"),
    "medium": (COLORS["warning"], "#faf3e4"),
    "low": (COLORS["success"], "#edf4ef"),
}
FONT_STACK = (
    "'Noto Sans KR', 'AppleSDGothicR00', 'Malgun Gothic', 'Dotum', Arial, Helvetica, sans-serif"
)
MONO_STACK = "Consolas, Menlo, 'DejaVu Sans Mono', 'Courier New', monospace"

_CELL = f"padding:8px 10px;border-bottom:1px solid {COLORS['line']};vertical-align:top;"
EMAIL_STYLES: dict[str, str] = {
    "p": f"margin:0 0 14px;font-size:14px;line-height:1.8;color:{COLORS['body']};",
    "h3": f"margin:22px 0 8px;font-size:17px;line-height:1.45;font-weight:700;color:{COLORS['ink']};",
    "h2": f"margin:28px 0 10px;padding-top:16px;border-top:1px solid {COLORS['line']};"
    f"font-size:20px;line-height:1.35;font-weight:700;color:{COLORS['editorial']};",
    "list": f"margin:0 0 14px;padding-left:22px;font-size:14px;line-height:1.8;color:{COLORS['body']};",
    "li": "margin:0 0 4px;",
    "quote": f"margin:0 0 14px;padding:10px 14px;border-left:2px solid {COLORS['accent']};"
    f"background-color:{COLORS['wash']};font-size:14px;line-height:1.8;color:{COLORS['body']};",
    "link": f"color:{COLORS['accent']};text-decoration:underline;",
    "code": f"font-family:{MONO_STACK};font-size:13px;background-color:{COLORS['wash']};"
    "padding:1px 4px;word-break:break-word;overflow-wrap:anywhere;",
    "pre": f"margin:0 0 14px;padding:12px 14px;background-color:{COLORS['ink']};color:#f6f6f7;"
    f"font-family:{MONO_STACK};font-size:12px;line-height:1.7;white-space:pre-wrap;"
    "word-break:break-word;overflow-wrap:anywhere;",
    "small": f"margin:0 0 8px;font-size:12px;line-height:1.7;color:{COLORS['muted']};",
    "table": "width:100%;border-collapse:collapse;table-layout:fixed;margin:0 0 14px;",
    "th": f"padding:8px 10px;border-bottom:1px solid {COLORS['ink']};text-align:left;"
    f"vertical-align:bottom;font-size:12px;font-weight:700;color:{COLORS['ink']};",
    "td": f"{_CELL}font-size:13px;line-height:1.6;color:{COLORS['body']};overflow-wrap:anywhere;",
    "td-key": f"{_CELL}font-size:13px;line-height:1.6;font-weight:700;color:{COLORS['ink']};"
    "overflow-wrap:anywhere;",
    "th-number": f"padding:8px 10px;border-bottom:1px solid {COLORS['ink']};text-align:right;"
    f"vertical-align:bottom;font-size:12px;font-weight:700;color:{COLORS['ink']};",
    "name": "display:inline-block;",
    "td-number": f"{_CELL}font-size:13px;line-height:1.6;color:{COLORS['ink']};text-align:right;"
    "white-space:nowrap;",
    "figure": f"margin:4px 0 18px;padding:16px;border:1px solid {COLORS['line']};",
    "figure-title": f"margin:0 0 10px;font-size:14px;font-weight:700;line-height:1.5;color:{COLORS['ink']};",
    "figure-caption": f"margin:10px 0 0;font-size:12px;line-height:1.7;color:{COLORS['muted']};",
    "image": "display:block;width:100%;max-width:100%;height:auto;border:0;",
    "flow": "width:100%;border-collapse:separate;border-spacing:0;table-layout:fixed;",
    "lane": "padding:0 6px;vertical-align:top;",
    "lane-name": f"margin:0 0 8px;font-size:12px;font-weight:700;text-align:center;color:{COLORS['accent']};",
    "step": f"margin:0;padding:9px 10px;border:1px solid {COLORS['accent']};"
    f"background-color:{COLORS['accent_wash']};text-align:center;",
    "step-label": f"display:block;font-size:13px;line-height:1.45;font-weight:700;color:{COLORS['ink']};",
    "step-detail": f"display:block;margin-top:2px;font-size:12px;line-height:1.5;color:{COLORS['body']};",
    "arrow": f"margin:0;padding:3px 0;font-size:14px;line-height:1;text-align:center;color:{COLORS['accent']};",
    "bar-track": f"width:100%;border-collapse:collapse;background-color:{COLORS['wash']};",
    "bar": f"height:12px;font-size:0;line-height:0;background-color:{COLORS['accent']};",
    "group": f"margin:0 0 4px;font-size:15px;font-weight:700;line-height:1.5;color:{COLORS['ink']};",
    "action-title": f"margin:0 0 6px;font-size:16px;font-weight:700;line-height:1.5;color:{COLORS['ink']};",
    "action-number": f"width:36px;vertical-align:top;font-size:20px;font-weight:700;line-height:1.3;color:{COLORS['editorial']};",
    "action-body": "vertical-align:top;",
    "caution": f"margin:0 0 10px;padding:8px 12px;border-left:2px solid {COLORS['warning']};"
    f"font-size:13px;line-height:1.7;color:{COLORS['body']};",
}


class Theme:
    """Turns an element name into HTML attributes for one output channel."""

    def __init__(self, *, email: bool, listed_subscriptions: int):
        self.email = email
        self.listed_subscriptions = listed_subscriptions

    def __call__(self, name: str, *more: str) -> str:
        """Attributes of an element, including the leading space; ``more`` adds class names."""
        style = f' style="{EMAIL_STYLES[name]}"' if self.email else ""
        return f' class="{" ".join(f"az-{item}" for item in (name, *more))}"{style}'


WEB = Theme(email=False, listed_subscriptions=10)
EMAIL = Theme(email=True, listed_subscriptions=5)


def escape(value: object) -> str:
    """Escape text for element content and quoted attributes."""
    return html.escape(str(value or ""), quote=True)


def safe_link(url: str, hosts: frozenset[str] = LINK_HOSTS) -> str:
    """Return an escaped HTTPS URL on an official host, or an empty string."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return ""
    if (
        parts.scheme != "https"
        or parts.username
        or parts.password
        or port not in (None, 443)
        or (parts.hostname or "").lower() not in hosts
        or re.search(r"[\x00-\x20\\]", url)
    ):
        return ""
    return escape(url)


def render_inline(text: str, theme: Theme) -> str:
    """Escape one line and format its code spans, links, and bold text."""
    parts: list[str] = []
    position = 0
    for match in _INLINE.finditer(text):
        parts.append(escape(text[position : match.start()]))
        code, label, url, bold = match.groups()
        if code:
            parts.append(f"<code{theme('code')}>{escape(code.strip('`'))}</code>")
        elif bold:
            parts.append(f"<strong>{render_inline(bold, theme)}</strong>")
        else:
            target = safe_link(url)
            words = render_inline(label, theme)
            parts.append(f'<a href="{target}"{theme("link")}>{words}</a>' if target else words)
        position = match.end()
    parts.append(escape(text[position:]))
    return "".join(parts)


def render_markdown(text: str, theme: Theme, figures: Optional[Mapping[str, str]] = None) -> str:
    """Render the restricted Markdown of a report; ``[[F1]]`` lines become figures."""
    lines = (text or "").replace("\r\n", "\n").split("\n")
    blocks: list[str] = []
    index = 0

    def collect(accept) -> list[str]:
        nonlocal index
        taken = []
        while index < len(lines) and accept(lines[index]):
            taken.append(lines[index])
            index += 1
        return taken

    while index < len(lines):
        line = lines[index]
        mark = FIGURE_MARK.fullmatch(line)
        heading = _HEADING.match(line)
        if not line.strip():
            index += 1
        elif mark:
            blocks.append((figures or {}).get(mark[1], ""))
            index += 1
        elif line.lstrip().startswith("```"):
            index += 1
            code = collect(lambda item: not item.lstrip().startswith("```"))
            index += 1
            blocks.append(f"<pre{theme('pre')}>{escape(chr(10).join(code))}</pre>")
        elif heading:
            blocks.append(f"<h3{theme('h3')}>{render_inline(heading[1], theme)}</h3>")
            index += 1
        elif (
            line.lstrip().startswith("|")
            and index + 1 < len(lines)
            and _TABLE_RULE.match(lines[index + 1])
        ):
            rows = [
                [cell.strip() for cell in row.strip().strip("|").split("|")]
                for row in collect(lambda item: item.lstrip().startswith("|"))
                if not _TABLE_RULE.match(row)
            ]
            blocks.append(_table(rows[0], rows[1:], theme))
        elif _LIST_ITEM.match(line):
            ordered = bool(_LIST_ITEM.match(line)[1])
            items = []
            for row in collect(lambda item: bool(item.strip()) and not _HEADING.match(item)):
                item = _LIST_ITEM.match(row)
                if item:
                    items.append(item[2])
                elif items:
                    items[-1] += " " + row.strip()
            blocks.append(_list(items, theme, ordered=ordered))
        elif line.lstrip().startswith(">"):
            quoted = collect(lambda item: item.lstrip().startswith(">"))
            content = "<br>".join(
                render_inline(row.lstrip().lstrip(">").strip(), theme) for row in quoted
            )
            blocks.append(f"<div{theme('quote')}>{content}</div>")
        else:
            paragraph = collect(
                lambda item: bool(item.strip())
                and not _HEADING.match(item)
                and not FIGURE_MARK.fullmatch(item)
                and not item.lstrip().startswith((">", "|", "```"))
                and not _LIST_ITEM.match(item)
            )
            if not paragraph:
                paragraph = [lines[index]]
                index += 1
            joined = " ".join(row.strip() for row in paragraph)
            blocks.append(f"<p{theme('p')}>{render_inline(joined, theme)}</p>")
    return "\n".join(block for block in blocks if block)


def _list(items: Sequence[str], theme: Theme, *, ordered: bool = False) -> str:
    tag = "ol" if ordered else "ul"
    rows = "".join(f"<li{theme('li')}>{render_inline(item, theme)}</li>" for item in items)
    return f"<{tag}{theme('list')}>{rows}</{tag}>"


def _table(columns: Sequence[str], rows: Sequence[Sequence[str]], theme: Theme) -> str:
    head = "".join(
        f'<th scope="col"{theme("th")}>{render_inline(item, theme)}</th>' for item in columns
    )
    body = "".join(
        "<tr>"
        + "".join(
            f"<td{theme('td' if position else 'td-key')}>{render_inline(cell, theme)}</td>"
            for position, cell in enumerate(row)
        )
        + "</tr>"
        for row in rows
    )
    return (
        f'<table cellspacing="0" cellpadding="0" border="0"{theme("table")}>'
        f"<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"
    )


# ── Figures ────────────────────────────────────────────────────


def render_figure(figure: Figure, labels: Mapping[str, str], theme: Theme) -> str:
    """Render one illustration with its title, caption, and source."""
    content = {
        "image": _image,
        "comparison": lambda item, _, look: _table(item.columns, item.rows, look),
        "flow": _flow,
        "timeline": _timeline,
        "bars": _bars,
    }[figure.kind](figure, labels, theme)
    if not content:
        return ""
    caption = render_inline(figure.caption, theme)
    source = safe_link(figure.source_url)
    if source:
        name = escape(figure.source_title or labels["figure_source"])
        caption += (
            f"{' ' if caption else ''}{escape(labels['figure_source'])}: "
            f'<a href="{source}"{theme("link")}>{name}</a>'
        )
    return (
        f'<div role="figure" aria-label="{escape(figure.title)}"{theme("figure")}>'
        f"<p{theme('figure-title')}>{render_inline(figure.title, theme)}</p>{content}"
        + (f"<p{theme('figure-caption')}>{caption}</p>" if caption else "")
        + "</div>"
    )


def _image(figure: Figure, labels: Mapping[str, str], theme: Theme) -> str:
    url = safe_link(figure.image_url, ALLOWED_FETCH_DOMAINS)
    if not url:
        return ""
    path = urlsplit(figure.image_url).path.lower()
    if theme.email and not path.endswith(_EMAIL_IMAGES):
        # 메일 클라이언트는 SVG를 표시하지 못하므로 원본 링크로 대신한다.
        return f'<p{theme("small")}><a href="{url}"{theme("link")}>{escape(labels["figure_open"])}</a></p>'
    size = ' width="100%"' if theme.email else ' loading="lazy" referrerpolicy="no-referrer"'
    return (
        f'<a href="{url}"><img src="{url}" alt="{escape(figure.image_alt)}"{size}'
        f"{theme('image')}></a>"
    )


def _flow(figure: Figure, _: Mapping[str, str], theme: Theme) -> str:
    width = round(100 / max(len(figure.lanes), 1))
    lanes = []
    for lane in figure.lanes:
        steps = f"<p{theme('arrow')} aria-hidden=\"true\">&#8595;</p>".join(
            f"<div{theme('step')}><span{theme('step-label')}>{escape(step.label)}</span>"
            + (f"<span{theme('step-detail')}>{escape(step.detail)}</span>" if step.detail else "")
            + "</div>"
            for step in lane.steps
        )
        name = f"<p{theme('lane-name')}>{escape(lane.name)}</p>" if lane.name else ""
        lanes.append(f'<td width="{width}%"{theme("lane")}>{name}{steps}</td>')
    return (
        f'<table role="presentation" cellspacing="0" cellpadding="0" border="0"{theme("flow")}>'
        f"<tr>{''.join(lanes)}</tr></table>"
    )


def _timeline(figure: Figure, _: Mapping[str, str], theme: Theme) -> str:
    rows = "".join(
        f'<tr><td width="32%"{theme("td-key")}>{escape(point.label)}</td>'
        f"<td{theme('td')}>{escape(point.detail)}</td></tr>"
        for point in figure.points
    )
    return f'<table cellspacing="0" cellpadding="0" border="0"{theme("table")}>{rows}</table>'


def _bars(figure: Figure, _: Mapping[str, str], theme: Theme) -> str:
    values = [point for point in figure.points if point.value is not None and point.value >= 0]
    largest = max((point.value or 0 for point in values), default=0)
    if not largest:
        return ""
    rows = []
    for point in values:
        share = max(1, round(100 * (point.value or 0) / largest))
        rest = f'<td width="{100 - share}%"></td>' if share < 100 else ""
        number = f"{point.value:,.10g}"
        rows.append(
            f'<tr><td width="34%"{theme("td-key")}>{escape(point.label)}</td>'
            f"<td{theme('td')}>"
            f'<table role="presentation" cellspacing="0" cellpadding="0" border="0"{theme("bar-track")}>'
            f'<tr><td width="{share}%"{theme("bar")}>&nbsp;</td>{rest}</tr></table></td>'
            f'<td width="22%"{theme("td-number")}>{escape(number)} {escape(figure.unit)}</td></tr>'
        )
    return (
        f'<table cellspacing="0" cellpadding="0" border="0"{theme("table")}>{"".join(rows)}</table>'
    )


# ── Impact groups ──────────────────────────────────────────────


def group_size(group: ImpactGroup, labels: Mapping[str, str]) -> str:
    """Size of a group in words, e.g. ``2,079 resources · 684 subscriptions``."""
    return labels["group_size"].format(
        resources=f"{group.resource_count:,}", subscriptions=f"{group.subscription_count:,}"
    )


def _breakdown(group: ImpactGroup, labels: Mapping[str, str]) -> str:
    shares = ", ".join(f"{name} {count:,}" for name, count in group.name_breakdown)
    return labels["group_breakdown"].format(shares=shares)


def resource_names(resources: Sequence[AffectedResource]) -> list[str]:
    """``subscription / resource`` names in display order."""
    return [resource.display_name for resource in resources]


def _settings(resource: AffectedResource) -> str:
    return ", ".join(f"{name}: {value}" for name, value in resource.settings.items())


def fully_listed(group: ImpactGroup) -> bool:
    """Whether a group is short enough to show every resource."""
    return group.complete and group.resource_count <= LISTED_RESOURCES


def render_impact_groups(
    groups: Sequence[ImpactGroup],
    labels: Mapping[str, str],
    theme: Theme,
    full_list: Optional[Callable[[ImpactGroup], str]] = None,
) -> str:
    """List small groups resource by resource and large ones by subscription.

    ``full_list`` supplies the markup that leads to every resource of a large group.
    """
    parts: list[str] = []
    for group in groups:
        parts.append(
            f"<p{theme('group')}>{render_inline(group.label, theme)}</p>"
            f"<p{theme('small')}>{escape(group_size(group, labels))}</p>"
        )
        if group.name_breakdown:
            parts.append(f"<p{theme('small')}>{escape(_breakdown(group, labels))}</p>")
        if fully_listed(group):
            parts.append(_resource_table(group.resources, labels, theme))
            continue
        parts.append(_subscription_table(group, labels, theme))
        hidden = group.subscription_count - theme.listed_subscriptions
        if hidden > 0:
            note = labels["group_more_subscriptions"].format(count=f"{hidden:,}")
            parts.append(f"<p{theme('small')}>{escape(note)}</p>")
        if full_list:
            parts.append(full_list(group))
    return "".join(parts)


def _resource_table(
    resources: Sequence[AffectedResource], labels: Mapping[str, str], theme: Theme
) -> str:
    rows = "".join(
        f"<tr><td{theme('td-key')}>{_owner_name(resource, theme)}</td>"
        f"<td{theme('td')}>{escape(_settings(resource)) or '-'}</td>"
        f"<td{theme('td')}>{escape(resource.resource_group) or '-'}</td></tr>"
        for resource in resources
    )
    return resource_table(rows, labels, theme)


def resource_table(rows: str, labels: Mapping[str, str], theme: Theme) -> str:
    """Table of single resources; each row becomes a block of its own on a narrow screen."""
    columns = (("col_owner_resource", 38), ("col_settings", 40), ("resource_group", 22))
    head = "".join(
        f'<th scope="col" width="{width}%"{theme("th")}>{escape(labels[key])}</th>'
        for key, width in columns
    )
    return (
        f'<table cellspacing="0" cellpadding="0" border="0"{theme("table", "resources")}>'
        f"<thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>"
    )


def portal_resource_url(resource_id: str) -> str:
    """Portal page of a resource, or empty when the value is not an ARM ID."""
    if not resource_id.lower().startswith("/subscriptions/"):
        return ""
    return "https://portal.azure.com/#resource" + quote(resource_id, safe="/-_.()")


def _owner_name(resource: AffectedResource, theme: Theme) -> str:
    """Subscription and resource name, linked to the resource in the Portal."""
    owner = resource.subscription_name or resource.subscription_id
    name = escape(resource.name)
    target = portal_resource_url(resource.id)
    if target:
        name = f'<a href="{escape(target)}"{theme("link")}>{name}</a>'
    return f"{escape(owner)} / {name}" if owner else name


def _subscription_table(group: ImpactGroup, labels: Mapping[str, str], theme: Theme) -> str:
    examples: dict[str, list[str]] = {}
    for resource in group.resources:
        names = examples.setdefault(resource.subscription_id.casefold(), [])
        if len(names) < EXAMPLES_PER_SUBSCRIPTION:
            names.append(resource.name)
    head = (
        f'<th scope="col" width="38%"{theme("th")}>{escape(labels["subscription"])}</th>'
        f'<th scope="col" width="14%"{theme("th-number")}>{escape(labels["col_count"])}</th>'
        f'<th scope="col" width="48%"{theme("th")}>{escape(labels["col_examples"])}</th>'
    )
    rows = "".join(
        f"<tr><td{theme('td-key')}>{escape(share.name)}</td>"
        f"<td{theme('td-number')}>{share.resources:,}</td>"
        f"<td{theme('td')}>{_name_list(examples.get(share.id.casefold(), []), theme)}</td></tr>"
        for share in group.subscriptions[: theme.listed_subscriptions]
    )
    return (
        f'<table cellspacing="0" cellpadding="0" border="0"{theme("table")}>'
        f"<thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>"
    )


def _name_list(names: Sequence[str], theme: Theme) -> str:
    """Names that wrap as a whole instead of at their hyphens."""
    last = len(names) - 1
    return (
        " ".join(
            f"<span{theme('name')}>{escape(name)}{',' if index < last else ''}</span>"
            for index, name in enumerate(names)
        )
        or "-"
    )


def portal_query_url(kql: str) -> str:
    """Resource Graph Explorer with the group's query filled in, or empty when too long."""
    if not kql:
        return ""
    url = "https://portal.azure.com/#blade/HubsExtension/ArgQueryBlade/query/" + quote(kql, safe="")
    return url if len(url) <= MAX_PORTAL_URL else ""


# ── Actions and closing sections ───────────────────────────────


def action_targets(action: ActionItem, report: UpdateReport, labels: Mapping[str, str]) -> str:
    """Resources of an action: names for up to three, otherwise the group and its size."""
    groups = {group.id: group for group in report.impact_groups}
    parts = []
    for target in action.targets:
        group = groups.get(target)
        if group is None:
            parts.append(target)
        elif group.resource_count <= 3 and group.complete:
            parts += resource_names(group.resources)
        else:
            parts.append(f"{group.label} ({group_size(group, labels)})")
    return ", ".join(parts)


def render_actions(report: UpdateReport, labels: Mapping[str, str], theme: Theme) -> str:
    """Numbered tasks with deadline, targets, steps, and precautions."""
    parts = []
    for number, action in enumerate(report.actions, start=1):
        facts = []
        if action.deadline:
            facts.append(
                f"{escape(labels['deadline'])}: <strong>{escape(action.deadline)}</strong>"
            )
        targets = action_targets(action, report, labels)
        if targets:
            facts.append(f"{escape(labels['target'])}: {escape(targets)}")
        body = [f"<p{theme('action-title')}>{render_inline(action.task, theme)}</p>"]
        if facts:
            body.append(f"<p{theme('small')}>{' &middot; '.join(facts)}</p>")
        if action.why:
            body.append(f"<p{theme('p')}>{render_inline(action.why, theme)}</p>")
        if action.steps:
            body.append(_list(action.steps, theme, ordered=True))
        if action.command:
            body.append(f"<pre{theme('pre')}>{escape(action.command)}</pre>")
        if action.command_withheld:
            body.append(f"<p{theme('small')}>{escape(labels['command_withheld'])}</p>")
        for key, text in (("precaution", action.caution), ("rollback", action.rollback)):
            if text:
                body.append(
                    f"<p{theme('caution')}><strong>{escape(labels[key])}</strong> "
                    f"{render_inline(text, theme)}</p>"
                )
        reference = safe_link(action.reference_url)
        if reference:
            body.append(
                f'<p{theme("small")}><a href="{reference}"{theme("link")}>'
                f"{escape(labels['action_reference'])}</a></p>"
            )
        parts.append(
            '<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">'
            f'<tr><td width="36"{theme("action-number")}>{number}</td>'
            f"<td{theme('action-body')}>{''.join(body)}</td></tr></table>"
        )
    return "".join(parts)


def _references(report: UpdateReport, theme: Theme) -> str:
    items = []
    for reference in report.references:
        target = safe_link(reference.url)
        title = escape(reference.title)
        name = f'<a href="{target}"{theme("link")}>{title}</a>' if target else title
        note = f" — {escape(reference.note)}" if reference.note else ""
        items.append(f"<li{theme('li')}>{name}{note}</li>")
    return f"<ul{theme('list')}>{''.join(items)}</ul>" if items else ""


def render_sections(
    report: UpdateReport,
    labels: Mapping[str, str],
    theme: Theme,
    full_list: Optional[Callable[[ImpactGroup], str]] = None,
) -> list[tuple[str, str, str]]:
    """Sections of an article as ``(anchor, heading, html)``; the first one has no heading."""
    figures = {figure.id: render_figure(figure, labels, theme) for figure in report.figures}
    environment = render_markdown(report.environment, theme) + render_impact_groups(
        report.impact_groups, labels, theme, full_list
    )
    sections = [
        ("article", "", render_markdown(report.body, theme, figures)),
        ("environment", labels["section_environment"], environment),
        ("actions", labels["section_actions"], render_actions(report, labels, theme)),
        (
            "questions",
            labels["section_questions"],
            _list(report.open_questions, theme) if report.open_questions else "",
        ),
        ("references", labels["section_references"], _references(report, theme)),
    ]
    return [section for section in sections if section[2]]


# ── Plain text ─────────────────────────────────────────────────


def plain_text(text: str) -> str:
    """Drop Markdown marks and keep link targets readable."""
    text = FIGURE_MARK.sub("", text)
    text = re.sub(r"\[([^\]\n]+)\]\(([^)\s]+)\)", r"\1 (\2)", text)
    text = re.sub(r"(?m)^#{1,6}\s+", "", text)
    text = re.sub(r"\*\*(.+?)\*\*|`([^`\n]+)`", lambda match: match[1] or match[2], text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _figure_text(figure: Figure) -> str:
    lines = [f"[{figure.title}]"]
    if figure.kind == "comparison":
        lines += [" | ".join(row) for row in [figure.columns, *figure.rows]]
    elif figure.kind == "flow":
        for lane in figure.lanes:
            path = " -> ".join(step.label for step in lane.steps)
            lines.append(f"{lane.name}: {path}" if lane.name else path)
    elif figure.kind == "timeline":
        lines += [f"{point.label}: {point.detail}" for point in figure.points]
    elif figure.kind == "bars":
        lines += [
            f"{point.label}: {point.value:,.10g} {figure.unit}"
            for point in figure.points
            if point.value is not None
        ]
    else:
        lines.append(figure.image_url)
    return "\n".join([*lines, figure.caption] if figure.caption else lines)


def render_text(report: UpdateReport, labels: Mapping[str, str]) -> str:
    """Complete article for the plain-text part of an email."""
    parts = [report.headline, report.summary, plain_text(report.body)]
    parts += [_figure_text(figure) for figure in report.figures]
    parts.append(f"{labels['section_environment']}\n{plain_text(report.environment)}")
    for group in report.impact_groups:
        lines = [f"- {group.label}: {group_size(group, labels)}"]
        lines += [f"    {_breakdown(group, labels)}"] if group.name_breakdown else []
        if fully_listed(group):
            lines += [f"    {name}" for name in resource_names(group.resources)]
        else:
            lines += [
                f"    {share.name}: {share.resources:,}"
                for share in group.subscriptions[: EMAIL.listed_subscriptions]
            ]
        parts.append("\n".join(lines))
    if report.actions:
        lines = [labels["section_actions"]]
        for number, action in enumerate(report.actions, start=1):
            deadline = f" ({labels['deadline']}: {action.deadline})" if action.deadline else ""
            lines.append(f"{number}. {plain_text(action.task)}{deadline}")
            targets = action_targets(action, report, labels)
            lines += [f"   {labels['target']}: {targets}"] if targets else []
            lines += [f"   - {plain_text(step)}" for step in action.steps]
            lines += [f"   {action.command}"] if action.command else []
            for key, text in (("precaution", action.caution), ("rollback", action.rollback)):
                lines += [f"   {labels[key]}: {plain_text(text)}"] if text else []
        parts.append("\n".join(lines))
    if report.open_questions:
        questions = "\n".join(f"- {plain_text(item)}" for item in report.open_questions)
        parts.append(f"{labels['section_questions']}\n{questions}")
    if report.references:
        links = "\n".join(f"- {item.title}: {item.url}" for item in report.references)
        parts.append(f"{labels['section_references']}\n{links}")
    return "\n\n".join(part for part in parts if part.strip())
