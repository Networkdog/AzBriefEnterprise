"""One renderer for finished explainers, shared by the digest email and the Archive.

The markup is table based because Outlook lays out nothing else. A :class:`Theme` supplies the
styling: CSS classes alone for the Archive, inline styles for email clients.
Reports contain model output and text from documents, so every value is escaped before any
markup is added and links are limited to official hosts.
"""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Callable, Mapping, Optional, Sequence
from urllib.parse import quote, urlsplit

from src.agent.models import (
    FIGURE_MARK,
    ActionItem,
    AffectedResource,
    Figure,
    ImpactGroup,
    RelevanceStatus,
    UpdateReport,
    parse_effective_date,
)
from src.illustration.describing import describe
from src.illustration.scenes import date_words, draw
from src.illustration.typography import typeface
from src.services.microsoft_learn import ALLOWED_FETCH_DOMAINS, DOCUMENTATION_REDIRECT_DOMAINS

LINK_HOSTS = ALLOWED_FETCH_DOMAINS | DOCUMENTATION_REDIRECT_DOMAINS | {"portal.azure.com"}
LISTED_RESOURCES = 12
MORE_SUBSCRIPTIONS = 15  # that a reader can open in a mail below the listed ones
EXAMPLES_PER_SUBSCRIPTION = 2
MAX_PORTAL_URL = 2_000  # Outlook cuts off longer links
# Outlook on Windows knows only this attribute and takes a percentage of the size of the file;
# everything else follows the style.
EMAIL_IMAGE_WIDTH = 540

_INLINE = re.compile(r"(`[^`\n]+`)|\[([^\]\n]+)\]\(([^)\s]+)\)|\*\*(.+?)\*\*")
_HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*$")
_LIST_ITEM = re.compile(r"^\s*(?:[-*•]|(\d+)[.)])\s+(.+)$")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)*\|?\s*$")
_EMAIL_IMAGES = (".png", ".jpg", ".jpeg", ".gif")
# The stage is part of the subscription name in most naming rules, as in sub-az01-og0001-prd-order.
_PRODUCTION = re.compile(
    r"(?:^|[-_ .])(?:prd|prod|production|live|운영)\d*(?:$|[-_ .])", re.IGNORECASE
)
_GROUP_NAME = 40
# Short words that a middle dot joins, as in 인증·연결. A browser would begin the next line with the dot.
_JOINED = re.compile(r"(?=[\w·]*(?:[가-힣]·|·[가-힣]))(?<![\w·])\w+(?:·\w+)+(?![\w·])")
_JOINED_CHARS = 10
# Spaces at which no line may end: before the version of a name, as in Java 25, and before a short
# noun that depends on the word in front of it, as in 할 수 and 구독 간.
_KEPT_SPACE = re.compile(
    r"(?<=[A-Za-z]) (?=\d)|(?<=[가-힣\d]) (?=(?:간|수|것|등|뿐|중|내|때|뒤|후|전|채|데|줄)"
    r"(?:에|에서|에는|에도|의|은|는|이|가|을|를|도|만|까지|부터|으로|로|인)?(?![가-힣]))"
)

# Print colors: ink on white, one accent for what is urgent and for what can be clicked.
COLORS = {
    "ink": "#1d1915",
    "body": "#443d35",
    "muted": "#71675b",
    "line": "#d9d0c1",
    "wash": "#f7f3ec",
    "accent": "#9b1c1c",
}

# Word, which lays out mails for Outlook, ignores ``display:block`` on inline elements, padding of a
# block without a border, and the margin of a table. Lines are therefore paragraphs, boxes belong to
# table cells, and ``Theme.gap()`` keeps the distance to a table. What a style can leave out, it
# leaves out: a mail carries it many times, and Gmail cuts off what lies behind 102 KB.
_READING = f"font-size:14.5px;line-height:26px;color:{COLORS['body']};"
_SMALL = f"font-size:12.5px;line-height:20px;color:{COLORS['muted']};"
_HEAD = (
    f"border-bottom:1px solid {COLORS['ink']};vertical-align:bottom;font-size:12.5px;"
    f"line-height:20px;font-weight:700;color:{COLORS['ink']};"
)
_CELL = f"border-bottom:1px solid {COLORS['line']};font-size:13.5px;line-height:22px;"
_STRONG = f"font-weight:700;color:{COLORS['ink']};"
_OWNER = f"font-size:14.5px;line-height:22px;{_STRONG}"
_AMOUNT = f"text-align:right;white-space:nowrap;font-size:17px;line-height:22px;{_STRONG}"
_RULE = f"column-rule:1px solid {COLORS['line']};"
EMAIL_STYLES: dict[str, str] = {
    "p": "margin:0 0 14px;",  # size and color come from the cell, in Outlook from the style sheet
    "h3": f"margin:26px 0 7px;font-size:17px;line-height:26px;{_STRONG}",
    "h3-first": f"margin:0 0 7px;font-size:17px;line-height:26px;{_STRONG}",
    "h2": f"margin:24px 0 12px;padding:14px 0 0;border-top:1px solid {COLORS['ink']};"
    f"font-size:20.5px;line-height:30px;letter-spacing:-.6px;{_STRONG}",
    "list": f"margin:0 0 14px;padding-left:22px;{_READING}",
    "li": "margin:0 0 6px;",
    "quote": f"margin:0 0 14px;padding:0 0 0 14px;border-left:3px solid {COLORS['line']};{_READING}",
    "link": f"color:{COLORS['ink']};",  # underlined by every client, the style sheet adds the rest
    "more": f"font-weight:700;color:{COLORS['accent']};text-decoration:none;",
    "code": f"font-weight:600;color:{COLORS['ink']};",
    "pre": f"margin:0 0 14px;padding:12px 14px;border:1px solid {COLORS['line']};"
    f"background-color:{COLORS['wash']};font-size:12.5px;line-height:21px;color:{COLORS['ink']};"
    "white-space:pre-wrap;overflow-wrap:anywhere;",
    "small": f"margin:0 0 9px;{_SMALL}",
    "note": f"margin:0;{_SMALL}",
    # Blocks side by side as far as the pane has room for the given width, see render_columns().
    "pair": f"columns:290px 2;column-gap:36px;{_RULE}",
    "trio": f"columns:186px 3;column-gap:32px;{_RULE}",
    "tables": "columns:340px 2;column-gap:32px;",
    "names": "columns:290px 2;column-gap:32px;",
    "block": "display:inline-block;width:100%;",  # Word lowers the text with vertical-align
    "table": "width:100%;border-collapse:collapse;table-layout:fixed;",
    "th": f"padding:0 10px 7px 0;text-align:left;{_HEAD}",
    "th-number": f"padding:0 0 7px;text-align:right;{_HEAD}",
    "td": f"padding:10px 10px 10px 0;{_CELL}color:{COLORS['body']};",
    "td-key": f"padding:10px 10px 10px 0;{_CELL}{_STRONG}",
    "td-number": f"padding:10px 0;{_CELL}text-align:right;white-space:nowrap;color:{COLORS['ink']};",
    "row": f"padding:10px 6px 10px 0;border-bottom:1px solid {COLORS['line']};{_OWNER}",
    "row-number": f"padding:10px 0;border-bottom:1px solid {COLORS['line']};{_AMOUNT}",
    "row-note": f"margin:0;font-weight:400;{_SMALL}",
    "head": f"padding:10px 6px 0 0;{_OWNER}",
    "head-number": f"padding:10px 0 0;{_AMOUNT}",
    "resources-of": f"padding:0 0 11px;border-bottom:1px solid {COLORS['line']};",
    "aside": f"font-weight:400;color:{COLORS['muted']};",
    "item": f"margin:7px 0 0;font-size:13.5px;line-height:21px;color:{COLORS['ink']};",
    "reference": f"margin:0 0 9px;{_SMALL}",
    "group": f"margin:0 0 2px;font-size:14.5px;line-height:23px;{_STRONG}",
    "figure": "width:100%;border-collapse:collapse;",
    "frame": f"padding:18px 16px 14px;border:1px solid {COLORS['line']};",
    "figure-title": f"margin:0 0 12px;font-size:14.5px;line-height:22px;{_STRONG}",
    "figure-caption": f"margin:10px 0 0;{_SMALL}",
    # The caption stands beside the picture where the frame has room for both, otherwise below it.
    "figure-side": "float:left;width:100%;max-width:540px;margin:0 24px 0 0;",
    "figure-words": "overflow:hidden;min-width:150px;",
    "image": "display:block;width:100%;max-width:100%;height:auto;border:0;",
    "picture": "display:block;width:100%;max-width:540px;height:auto;border:0;",
    "flow": "width:100%;border-collapse:separate;border-spacing:0;table-layout:fixed;",
    "lane": "padding:0 6px;",
    "lane-name": f"margin:0 0 7px;font-size:12.5px;line-height:20px;text-align:center;{_STRONG}",
    "step": f"margin:0;padding:8px 9px;border:1px solid {COLORS['ink']};text-align:center;",
    "step-label": f"margin:0;font-size:12.5px;line-height:19px;{_STRONG}",
    "step-detail": f"margin:0;font-size:12px;line-height:18px;color:{COLORS['body']};",
    "arrow": f"margin:0;padding:3px 0;font-size:12.5px;line-height:16px;text-align:center;color:{COLORS['ink']};",
    "bar-track": "width:100%;border-collapse:collapse;",
    "bar": f"height:11px;font-size:0;line-height:0;background-color:{COLORS['ink']};",
    "facts": f"width:100%;border-top:1px solid {COLORS['ink']};",
    "fact": f"padding:10px 8px 11px 0;border-bottom:1px solid {COLORS['line']};",
    "fact-next": f"padding:10px 0 11px 12px;border-left:1px solid {COLORS['line']};"
    f"border-bottom:1px solid {COLORS['line']};",
    "fact-value": f"margin:0;font-size:16px;line-height:25px;{_STRONG}",
    "action-title": f"margin:0 0 10px;font-size:16px;line-height:25px;{_STRONG}",
    "terms": "border-collapse:collapse;",
    "term": f"width:48px;padding:0 10px 5px 0;white-space:nowrap;{_SMALL}line-height:24px;",
    "term-text": f"padding:0 0 5px;font-size:14.5px;line-height:24px;color:{COLORS['ink']};",
    "steps": "width:100%;border-collapse:collapse;",
    "step-number": f"width:28px;padding:0 0 10px;font-size:16px;line-height:26px;"
    f"font-weight:700;color:{COLORS['accent']};",
    "step-text": f"padding:0 0 10px;{_READING}",
    "advice": "width:100%;border-collapse:collapse;",
    "advice-text": f"padding:13px 16px 6px;border:1px solid {COLORS['ink']};",
    "advice-line": f"margin:0 0 7px;font-size:13.5px;line-height:23px;color:{COLORS['body']};",
    "advice-name": f"padding-right:4px;{_STRONG}",
}


class Theme:
    """Turns an element name into HTML attributes for one output channel."""

    def __init__(self, *, email: bool, listed_subscriptions: int):
        self.email = email
        self.listed_subscriptions = listed_subscriptions

    def __call__(self, name: str, *more: str) -> str:
        """Attributes of an element, including the leading space; ``more`` adds class names.

        A mail carries class names only where its style sheet needs them. Gmail cuts off a message
        of more than 102 KB.
        """
        names = [f"az-{item}" for item in dict.fromkeys(more if self.email else (name, *more))]
        attributes = f' class="{" ".join(names)}"' if names else ""
        return attributes + (f' style="{EMAIL_STYLES[name]}"' if self.email else "")

    @property
    def row(self) -> str:
        """Start of a table row whose cells begin at the top."""
        return '<tr valign="top">' if self.email else "<tr>"

    def gap(self, height: int) -> str:
        """Space next to a table in a mail; the page has margins."""
        if not self.email:
            return ""
        return f'<p style="margin:0;font-size:1px;line-height:{height}px;">&nbsp;</p>'


WEB = Theme(email=False, listed_subscriptions=10)
EMAIL = Theme(email=True, listed_subscriptions=5)


def render_columns(
    blocks: Sequence[str], theme: Theme, style: str = "pair", *, outlook: bool = False
) -> str:
    """Blocks next to each other as long as there is room for them, otherwise one below the other.

    A mail app shows a message in a pane of its window, but a media query sees the window only.
    CSS columns follow the pane, and they work without a style sheet. Outlook on Windows does not
    know them: it stacks the blocks, or shows them in a table with ``outlook``.
    """
    if len(blocks) < 2:
        return "".join(blocks)
    parts = []
    width = round(100 / len(blocks))
    for position, block in enumerate(blocks):
        if theme.email and outlook:
            opening = (
                "</td>"
                if position
                else '<table role="presentation" cellspacing="0" cellpadding="0" '
                'width="100%"><tr>'
            )
            right = "16px" if position < len(blocks) - 1 else "0"
            left = f"16px;border-left:1px solid {COLORS['line']}" if position else "0"
            parts.append(
                f'<!--[if mso]>{opening}<td width="{width}%" valign="top" '
                f'style="padding:0 {right} 0 {left};"><![endif]-->'
            )
        # The outer element lets a column begin here: lines of one element stay together in pairs.
        parts.append(f"<div><div{theme('block')}>{block}</div></div>")
    if theme.email and outlook:
        parts.append("<!--[if mso]></td></tr></table><![endif]-->")
    return f"<div{theme(style)}>{''.join(parts)}</div>"


def render_switch(
    key: str, labels: Mapping[str, str], content: str, *, count: int = 0, tag: str = "span"
) -> str:
    """Something extra that a reader opens in place, in mail apps that can do it.

    A check box holds the state, the label around it takes the click, and ``interaction.css`` does
    the rest. Without that sheet nothing of it appears; where only ``:checked`` is unknown, as in
    Gmail, the content stands open. Outlook on Windows prints check boxes as text and gets none of
    it. ``<details>`` is no way out: the new Outlook removes it with everything inside.

    Args:
        key: Label of the content; with ``_open`` and ``_hide`` those of the two actions.
        labels: Labels of the language.
        content: Markup without inline styles.
        count: Number for the labels.
        tag: Element around all of it, ``div`` when the content is more than text.
    """
    name, opening, hiding = (
        escape(labels[key + action].format(count=count)) for action in ("", "_open", "_hide")
    )
    off = ' style="display:none"'
    place = "az-more" if tag == "div" else "az-inline"
    # A label inside of the label: a click into the content must not close it again.
    return (
        f'<!--[if !mso]><!--><{tag} class="{place}"><label>'
        f'<input type="checkbox" checked class="az-in" aria-label="{hiding}"{off}>'
        f'<span class="az-open"{off}>{opening}&nbsp;+</span>'
        f'<span class="az-name"{off}>{name}&nbsp;&minus;</span>'
        f'<label class="az-panel"{off}>{content}</label></label></{tag}><!--<![endif]-->'
    )


def font_stack(language: str) -> str:
    """Fonts for the text of a report, the same ones that draw its pictures."""
    return typeface(language).stack


def escape(value: object) -> str:
    """Escape text for element content and quoted attributes."""
    return html.escape(str(value or ""), quote=True)


def prose(text: str) -> str:
    """Escape text for reading and keep together what should not part at the end of a line."""

    def join(match: re.Match[str]) -> str:
        words = match[0]
        return words if len(words) > _JOINED_CHARS else f'<span class="az-joined">{words}</span>'

    return _JOINED.sub(join, _KEPT_SPACE.sub("\u00a0", escape(text)))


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
        parts.append(prose(text[position : match.start()]))
        code, label, url, bold = match.groups()
        if code:
            tag = "span" if theme.email else "code"  # Outlook sets <code> in Courier New
            parts.append(f"<{tag}{theme('code')}>{escape(code.strip('`'))}</{tag}>")
        elif bold:
            parts.append(f"<strong>{render_inline(bold, theme)}</strong>")
        else:
            target = safe_link(url)
            words = render_inline(label, theme)
            parts.append(f'<a href="{target}"{theme("link")}>{words}</a>' if target else words)
        position = match.end()
    parts.append(prose(text[position:]))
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
            style = "h3" if blocks or not theme.email else "h3-first"
            blocks.append(f"<h3{theme(style)}>{render_inline(heading[1], theme)}</h3>")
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
            blocks.append(_table(rows[0], rows[1:], theme) + theme.gap(16))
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
        theme.row
        + "".join(
            f"<td{theme('td' if position else 'td-key')}>{render_inline(cell, theme)}</td>"
            for position, cell in enumerate(row)
        )
        + "</tr>"
        for row in rows
    )
    return (
        f'<table cellspacing="0" cellpadding="0"{theme("table")}>'
        f"<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"
    )


# ── Figures ────────────────────────────────────────────────────


def render_figure(
    figure: Figure,
    labels: Mapping[str, str],
    theme: Theme,
    language: str,
    pictures: Optional[Mapping[str, str]] = None,
) -> str:
    """Render one illustration with its title, caption, and source.

    Args:
        figure: Figure of an article.
        labels: Labels of the language.
        theme: Output channel.
        language: Language of the words in a scene.
        pictures: Image sources of scenes by figure id, for a mail. Without it a scene becomes
            SVG; a scene that is missing there is told in words.
    """
    if figure.scene:
        content = _scene(figure, theme, language, pictures)
    else:
        content = {
            "image": _image,
            "comparison": lambda item, _, look: _table(item.columns, item.rows, look),
            "flow": _flow,
            "timeline": _timeline,
            "bars": _bars,
        }[figure.kind](figure, labels, theme)
    if not content:
        return ""
    drawn = "<img" in content or "<svg" in content
    caption = render_inline(figure.caption, theme)
    source = safe_link(figure.source_url)
    if source:
        name = escape(figure.source_title or labels["figure_source"])
        caption += (
            f"{' ' if caption else ''}{escape(labels['figure_source'])}: "
            f'<a href="{source}"{theme("link")}>{name}</a>'
        )
    if caption:
        caption = f"<p{theme('figure-caption')}>{caption}</p>"
        if drawn:
            content = f"<div{theme('figure-side')}>{content}</div>"
            caption = f"<div{theme('figure-words')}>{caption}</div>"
    # Word divides a mail into pages and would leave the title of a picture on the one before.
    together = ' style="page-break-inside:avoid;"' if theme.email else ""
    return (
        f'<div role="figure" aria-label="{escape(figure.title)}">'
        '<table role="presentation" cellspacing="0" cellpadding="0" width="100%"'
        f'{theme("figure")}><tr{together}><td{theme("frame", "frame")}>'
        f"<p{theme('figure-title', 'title')}>{render_inline(figure.title, theme)}</p>"
        f"{content}{caption}</td></tr></table></div>{theme.gap(18)}"
    )


def scene_prefix(figure: Figure) -> str:
    """Start of the names inside of a drawing; several drawings share one page."""
    return f"scene-{figure.id}"


def scene_svg(figure: Figure, language: str) -> str:
    """Drawing of a scene, or nothing when a translation is too long for its places."""
    if figure.scene is None:
        return ""
    canvas = draw(figure.scene, language, scene_prefix(figure))
    return "" if canvas.check() else canvas.svg("; ".join(describe(figure.scene, language)))


def _scene(
    figure: Figure, theme: Theme, language: str, pictures: Optional[Mapping[str, str]]
) -> str:
    assert figure.scene is not None
    statements = describe(figure.scene, language)
    if pictures is None:
        drawing = scene_svg(figure, language)
        if drawing:
            return f"<div{theme('scene')}>{drawing}</div>"
    elif figure.id in pictures:
        return (
            f'<img src="{escape(pictures[figure.id])}" width="{EMAIL_IMAGE_WIDTH}" '
            f'alt="{escape("; ".join(statements))}"{theme("picture")}>'
        )
    return _list(statements, theme)


def _image(figure: Figure, labels: Mapping[str, str], theme: Theme) -> str:
    url = safe_link(figure.image_url, ALLOWED_FETCH_DOMAINS)
    if not url:
        return ""
    path = urlsplit(figure.image_url).path.lower()
    if theme.email and not path.endswith(_EMAIL_IMAGES):
        # 메일 클라이언트는 SVG를 표시하지 못하므로 원본 링크로 대신한다.
        return f'<p{theme("small")}><a href="{url}"{theme("link")}>{escape(labels["figure_open"])}</a></p>'
    size = (
        f' width="{EMAIL_IMAGE_WIDTH}"'
        if theme.email
        else ' loading="lazy" referrerpolicy="no-referrer"'
    )
    return (
        f'<a href="{url}"><img src="{url}" alt="{escape(figure.image_alt)}"{size}'
        f"{theme('image')}></a>"
    )


def _flow(figure: Figure, _: Mapping[str, str], theme: Theme) -> str:
    width = round(100 / max(len(figure.lanes), 1))
    lanes = []
    for lane in figure.lanes:
        steps = f"<p{theme('arrow')} aria-hidden=\"true\">&#8595;</p>".join(
            f"<div{theme('step')}><p{theme('step-label')}>{escape(step.label)}</p>"
            + (f"<p{theme('step-detail')}>{escape(step.detail)}</p>" if step.detail else "")
            + "</div>"
            for step in lane.steps
        )
        name = f"<p{theme('lane-name')}>{escape(lane.name)}</p>" if lane.name else ""
        lanes.append(f'<td width="{width}%"{theme("lane")}>{name}{steps}</td>')
    return (
        f'<table role="presentation" cellspacing="0" cellpadding="0"{theme("flow")}>'
        f"{theme.row}{''.join(lanes)}</tr></table>"
    )


def _timeline(figure: Figure, _: Mapping[str, str], theme: Theme) -> str:
    rows = "".join(
        f'{theme.row}<td width="32%"{theme("td-key")}>{escape(point.label)}</td>'
        f"<td{theme('td')}>{escape(point.detail)}</td></tr>"
        for point in figure.points
    )
    return f'<table cellspacing="0" cellpadding="0"{theme("table")}>{rows}</table>'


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
            f'{theme.row}<td width="34%"{theme("td-key")}>{escape(point.label)}</td>'
            f"<td{theme('td')}>"
            f'<table role="presentation" cellspacing="0" cellpadding="0"{theme("bar-track")}>'
            f'<tr><td width="{share}%"{theme("bar")}>&nbsp;</td>{rest}</tr></table></td>'
            f'<td width="22%"{theme("td-number")}>{escape(number)} {escape(figure.unit)}</td></tr>'
        )
    return f'<table cellspacing="0" cellpadding="0"{theme("table")}>{"".join(rows)}</table>'


# ── Impact groups ──────────────────────────────────────────────


@dataclass
class Holding:
    """What one subscription holds of the impact groups."""

    name: str
    counts: dict[str, int] = field(default_factory=dict)  # resources by group id
    resources: list[tuple[ImpactGroup, AffectedResource]] = field(default_factory=list)

    @property
    def total(self) -> int:
        """Resources in all groups."""
        return sum(self.counts.values())


def holdings(groups: Sequence[ImpactGroup]) -> list[Holding]:
    """Impact groups by subscription, because owners know their workload by its name.

    Production comes first where the names tell the stage, then the subscriptions with the most
    resources.
    """
    found: dict[str, Holding] = {}
    for group in groups:
        for share in group.subscriptions:
            found.setdefault(share.id.casefold(), Holding(share.name)).counts[
                group.id
            ] = share.resources
        counted = {share.id.casefold() for share in group.subscriptions}
        for resource in group.resources:
            key = resource.subscription_id.casefold()
            name = resource.subscription_name or resource.subscription_id
            holding = found.setdefault(key, Holding(name))
            holding.resources.append((group, resource))
            if key not in counted:
                holding.counts[group.id] = holding.counts.get(group.id, 0) + 1
    rows = list(found.values())
    staged = names_a_stage(groups)
    return sorted(
        rows,
        key=lambda row: (staged and not _PRODUCTION.search(row.name), -row.total, row.name),
    )


def names_a_stage(groups: Sequence[ImpactGroup]) -> bool:
    """Whether some of the subscriptions, but not all, are production by their name."""
    names = {share.name for group in groups for share in group.subscriptions}
    return 0 < sum(bool(_PRODUCTION.search(name)) for name in names) < len(names)


def group_names(groups: Sequence[ImpactGroup]) -> dict[str, str]:
    """Short names by group id, as ``Java 11`` for ``Java 11 (Linux): support ends in May``.

    The consequence after the colon is left out, what stands in brackets as well, as long as the
    names still tell the groups apart, and the words that all of them end with: ``Linux`` and
    ``Windows`` for two groups of function apps.
    """
    labels = {group.id: group.label for group in groups}
    names = {key: re.split(r"[:：]", label, maxsplit=1)[0].strip() for key, label in labels.items()}
    bare = {key: re.sub(r"\s*\([^()]*\)\s*$", "", name) for key, name in names.items()}
    distinct = (found for found in (bare, names) if len(set(found.values())) == len(found))
    words = {key: name.split() for key, name in next(distinct, labels).items()}
    while len(words) > 1 and min(map(len, words.values())) > 1:
        if len({name[-1] for name in words.values()}) > 1:
            break
        words = {key: name[:-1] for key, name in words.items()}
    names = {key: " ".join(name) for key, name in words.items()}
    return {
        key: name if len(name) <= _GROUP_NAME else f"{name[:_GROUP_NAME].rstrip()}…"
        for key, name in names.items()
    }


def group_size(group: ImpactGroup, labels: Mapping[str, str]) -> str:
    """Size of a group, e.g. ``2,079 resources (prd: 700, dev: 1,379) · 684 subscriptions``."""
    size = labels["group_resources"].format(count=f"{group.resource_count:,}")
    stages = _breakdown(group, labels)
    subscriptions = labels["subscription_count"].format(count=f"{group.subscription_count:,}")
    return f"{size} ({stages}) · {subscriptions}" if stages else f"{size} · {subscriptions}"


def _breakdown(group: ImpactGroup, labels: Mapping[str, str]) -> str:
    """Stages or units in the names of the subscriptions, production first."""
    shares = group.name_breakdown  # largest first
    if any(_PRODUCTION.search(name) for name, _ in shares):
        # prd, stg, dev: behind production, the usual names of stages run backwards.
        shares = sorted(
            shares, key=lambda item: (bool(_PRODUCTION.search(item[0])), item[0]), reverse=True
        )
    return ", ".join(
        labels["stage_share"].format(name=name, count=f"{count:,}") for name, count in shares
    )


def _shares(holding: Holding, groups: Sequence[ImpactGroup], labels: Mapping[str, str]) -> str:
    """Resources of a subscription per group, or examples when there is only one group."""
    if len(groups) > 1:
        kinds = group_names(groups)
        return " · ".join(
            labels["group_share"].format(
                name=kinds[group.id], count=f"{holding.counts[group.id]:,}"
            )
            for group in groups
            if holding.counts.get(group.id)
        )
    names = [resource.name for _, resource in holding.resources[:EXAMPLES_PER_SUBSCRIPTION]]
    rest = holding.total - len(names)
    more = labels["more_resources"].format(count=f"{rest:,}") if names and rest else ""
    return " ".join(part for part in (", ".join(names), more) if part)


def resource_names(resources: Sequence[AffectedResource]) -> list[str]:
    """``subscription / resource`` names in display order."""
    return [resource.display_name for resource in resources]


def _setting(value: str) -> str:
    """Value of a setting; tags arrive as a JSON object."""
    try:
        parsed = json.loads(value) if value.startswith("{") else None
    except json.JSONDecodeError:
        parsed = None
    if not isinstance(parsed, dict):
        return value
    return ", ".join(f"{name}={item}" for name, item in parsed.items())


def setting_words(settings: Mapping[str, str]) -> str:
    """Settings of a resource in one line."""
    return " · ".join(f"{name}: {_setting(value)}" for name, value in settings.items())


def fully_listed(group: ImpactGroup) -> bool:
    """Whether a group is short enough to show every resource."""
    return group.complete and group.resource_count <= LISTED_RESOURCES


def _separable(groups: Sequence[ImpactGroup]) -> list[list[ImpactGroup]]:
    """All groups together, or each alone when a resource in two of them would count twice."""
    seen: set[str] = set()
    for group in groups:
        ids = {resource.id.casefold() for resource in group.resources if resource.id}
        if seen & ids:
            return [[item] for item in groups]
        seen |= ids
    return [list(groups)]


def render_impact_groups(
    groups: Sequence[ImpactGroup],
    labels: Mapping[str, str],
    theme: Theme,
    full_list: Optional[Callable[[Sequence[ImpactGroup]], str]] = None,
) -> str:
    """List resources by subscription: every one of a small group, the number of a large one.

    ``full_list`` supplies the markup that leads to every resource of the large groups.
    """
    large = [group for group in groups if not fully_listed(group)]
    small = [group for group in groups if fully_listed(group)]
    parts: list[str] = []
    tables = _separable(large) if large else []
    for together in tables:
        kinds = _group_table(together, labels, theme) + theme.gap(24)
        owners = _subscription_table(together, labels, theme)
        below = full_list(large) if together is tables[-1] and full_list else ""
        # A link in a mail ends the list of subscriptions, the search of the page needs the width.
        if theme.email:
            owners, below = owners + below, ""
        parts.append(render_columns([kinds, owners], theme, "tables") + below)
    if small:
        name = _group_name(small[0], labels, theme) if len(small) == 1 else ""
        parts.append(name + _resource_table(small, labels, theme))
    if not parts:
        return ""
    if not theme.email:
        return "".join(f"<div{theme('impact')}>{part}</div>" for part in parts)
    return theme.gap(6) + theme.gap(26).join(parts)


def _group_name(group: ImpactGroup, labels: Mapping[str, str], theme: Theme) -> str:
    return (
        f"<p{theme('group', 'title')}>{render_inline(group.label, theme)}</p>"
        f"<p{theme('small')}>{escape(group_size(group, labels))}</p>"
    )


def _amount(count: int, labels: Mapping[str, str], theme: Theme, cell: str = "row-number") -> str:
    return f"<td{theme(cell)}>{escape(labels['resource_count'].format(count=f'{count:,}'))}</td>"


def _amount_table(name: str, note: str, rows: str, labels: Mapping[str, str], theme: Theme) -> str:
    """Names on the left, numbers of resources on the right."""
    if note:
        name = f'{escape(name)} <span{theme("aside")}>{escape(note)}</span>'
    else:
        name = escape(name)
    return (
        f'<table cellspacing="0" cellpadding="0"{theme("table", "rows")}><thead><tr>'
        f'<th scope="col"{theme("th")}>{name}</th>'
        f'<th scope="col" width="76"{theme("th-number")}>{escape(labels["col_count"])}</th>'
        f"</tr></thead><tbody>{rows}</tbody></table>"
    )


def _group_table(groups: Sequence[ImpactGroup], labels: Mapping[str, str], theme: Theme) -> str:
    """Exact size of every kind of impact."""
    rows = ""
    for group in groups:
        subscriptions = labels["subscription_count"].format(count=f"{group.subscription_count:,}")
        # The stages come first, because they divide the number of resources on the right.
        details = " · ".join(part for part in (_breakdown(group, labels), subscriptions) if part)
        rows += (
            f"{theme.row}<td{theme('row', 'title')}>{render_inline(group.label, theme)}"
            f"<p{theme('row-note')}>{escape(details)}</p></td>"
            f"{_amount(group.resource_count, labels, theme)}</tr>"
        )
    return _amount_table(labels["col_impact_kind"], "", rows, labels, theme)


def _subscription_table(
    groups: Sequence[ImpactGroup], labels: Mapping[str, str], theme: Theme
) -> str:
    owners = holdings(groups)
    rows = "".join(
        f"{theme.row}<td{theme('row', 'owner')}>{escape(owner.name) or '-'}"
        f"<p{theme('row-note')}>{prose(_shares(owner, groups, labels))}</p></td>"
        f"{_amount(owner.total, labels, theme)}</tr>"
        for owner in owners[: theme.listed_subscriptions]
    )
    order = labels["order_production" if names_a_stage(groups) else "order_size"]
    table = _amount_table(labels["col_subscription"], order, rows, labels, theme)
    hidden = owners[theme.listed_subscriptions :]
    if hidden:
        note = labels["group_more_subscriptions"].format(count=f"{len(hidden):,}")
        table += f"{theme.gap(10)}<p{theme('small')}>{escape(note)}</p>"
        if theme.email:
            table += _more_subscriptions(hidden[:MORE_SUBSCRIPTIONS], groups, labels)
    return table


def _more_subscriptions(
    owners: Sequence[Holding], groups: Sequence[ImpactGroup], labels: Mapping[str, str]
) -> str:
    """Further subscriptions in a box that scrolls; its style is that of the sheet alone."""
    rows = "".join(
        f"<tr><td>{escape(owner.name) or '-'}<p>{prose(_shares(owner, groups, labels))}</p></td>"
        f"<td>{escape(labels['resource_count'].format(count=f'{owner.total:,}'))}</td></tr>"
        for owner in owners
    )
    box = f'<div class="az-scroll"><table cellspacing="0" cellpadding="0">{rows}</table></div>'
    return render_switch("more_subscriptions", labels, box, count=len(owners), tag="div")


def _resource_table(groups: Sequence[ImpactGroup], labels: Mapping[str, str], theme: Theme) -> str:
    """Every resource below the subscription it belongs to."""
    rows = ""
    for owner in holdings(groups):
        items = []
        for group, resource in owner.resources:
            name = escape(resource.name)
            target = portal_resource_url(resource.id)
            if target:
                name = f'<a href="{escape(target)}"{theme("link")}>{name}</a>'
            place = (
                labels["resource_group_name"].format(name=resource.resource_group)
                if resource.resource_group
                else ""
            )
            details = [group.label] if len(groups) > 1 else []
            details += [setting_words(resource.settings), place]
            notes = (f"<p{theme('note')}>{escape(line)}</p>" for line in details if line)
            items.append(f"<p{theme('item')}>{name}</p>{''.join(notes)}")
        # The resources use the full width below the name and the number of their subscription.
        rows += (
            f"{theme.row}<td{theme('head', 'owner')}>{escape(owner.name) or '-'}</td>"
            f"{_amount(owner.total, labels, theme, 'head-number')}</tr>"
            f'<tr><td colspan="2"{theme("resources-of")}>{render_columns(items, theme, "names")}</td></tr>'
        )
    return _amount_table(labels["col_subscription"], "", rows, labels, theme)


def portal_resource_url(resource_id: str) -> str:
    """Portal page of a resource, or empty when the value is not an ARM ID."""
    if not resource_id.lower().startswith("/subscriptions/"):
        return ""
    return "https://portal.azure.com/#resource" + quote(resource_id, safe="/-_.()")


def portal_query_url(kql: str) -> str:
    """Resource Graph Explorer with the group's query filled in, or empty when too long."""
    if not kql:
        return ""
    url = "https://portal.azure.com/#blade/HubsExtension/ArgQueryBlade/query/" + quote(kql, safe="")
    return url if len(url) <= MAX_PORTAL_URL else ""


# ── Facts ──────────────────────────────────────────────────────


def countdown(day: str, today: date, labels: Mapping[str, str]) -> str:
    """Days until a date in the words of the language; empty when it is not a date."""
    target = parse_effective_date(day)
    if target is None:
        return ""
    days = (target - today).days
    if days == 0:
        return labels["days_today"]
    return labels["days_left" if days > 0 else "days_passed"].format(days=f"{abs(days):,}")


def resource_total(report: UpdateReport, labels: Mapping[str, str]) -> str:
    """Resources concerned by a change, or what is known instead of their number."""
    if report.impact_groups:
        return labels["resource_count"].format(count=f"{report.resource_count:,}")
    if report.relevance == RelevanceStatus.NOT_RELEVANT:
        return labels["none"]
    return labels[f"relevance_{report.relevance.value}"]


def render_facts(
    report: UpdateReport,
    labels: Mapping[str, str],
    theme: Theme,
    today: date,
    role_level: str = "",
) -> str:
    """What decides whether to read on: the day, the resources, and the effect."""
    cells = []
    if report.deadline:
        cells.append(
            (
                labels["deadline"],
                escape(date_words(report.deadline, labels)),
                escape(countdown(report.deadline, today, labels)),
            )
        )
    elif report.effective_date:
        day = escape(date_words(report.effective_date, labels))
        cells.append((labels["effective_date"], day, ""))
    subscriptions = labels["subscription_count"].format(count=f"{report.subscription_count:,}")
    cells.append(
        (
            labels["col_count"],
            escape(resource_total(report, labels)),
            escape(subscriptions) if report.subscription_count else "",
        )
    )
    importance = f"{labels['col_importance']}\u00a0{labels['level_' + report.importance]}"
    levels = [_explained(importance, labels["tip_importance_" + report.importance])]
    if role_level:
        relevance = f"{labels['col_job_relevance']}\u00a0{labels['level_' + role_level]}"
        levels.append(_explained(relevance, labels["tip_job_relevance"]))
    impact = _explained(
        labels["level_" + report.impact_level], labels["tip_impact_" + report.impact_level]
    )
    cells.append((labels["col_impact"], impact, ", ".join(levels)))
    widths = (33, 27, 40) if len(cells) == 3 else (50, 50)
    columns = "".join(
        f'<td width="{widths[index]}%"{theme("fact-next" if index else "fact")}>'
        f"<p{theme('note')}>{escape(name)}</p>"
        f"<p{theme('fact-value', 'value')}>{value}</p>"
        f"<p{theme('note')}>{detail or '&nbsp;'}</p></td>"
        for index, (name, value, detail) in enumerate(cells)
    )
    return (
        '<table role="presentation" cellspacing="0" cellpadding="0" width="100%"'
        f"{theme('facts')}>{theme.row}{columns}</tr></table>{theme.gap(22)}"
    )


def _explained(words: str, meaning: str) -> str:
    """Words whose meaning appears when the mouse rests on them, an aid and nothing essential."""
    return f'<span class="az-tip" title="{escape(meaning)}">{escape(words)}</span>'


# ── Actions and closing sections ───────────────────────────────


def action_targets(action: ActionItem, report: UpdateReport, labels: Mapping[str, str]) -> str:
    """Resources of an action: names for up to three, otherwise the group and its size."""
    groups = {group.id: group for group in report.impact_groups}
    kinds = group_names(report.impact_groups)
    names, sizes = [], []
    for target in action.targets:
        group = groups.get(target)
        if group is None:
            names.append(target)
        elif group.resource_count <= 3 and group.complete:
            names += resource_names(group.resources)
        else:
            sizes.append(
                labels["group_share"].format(
                    name=kinds[group.id], count=f"{group.resource_count:,}"
                )
            )
    return " · ".join(part for part in (", ".join(names), *sizes) if part)


def common_deadline(report: UpdateReport) -> str:
    """The deadline that all actions share, or an empty string."""
    deadlines = {action.deadline for action in report.actions}
    deadline = deadlines.pop() if len(deadlines) == 1 else ""
    return deadline if parse_effective_date(deadline) else ""


def render_actions(report: UpdateReport, labels: Mapping[str, str], theme: Theme) -> str:
    """Tasks with deadline, targets, steps, and precautions."""
    parts = []
    for number, action in enumerate(report.actions, start=1):
        title = render_inline(action.task, theme)
        if len(report.actions) > 1:
            title = f"{number}. {title}"
        parts.append(f"<p{theme('action-title', 'title')}>{title}</p>")
        # The heading of the section already names a deadline that all actions share.
        deadline = "" if common_deadline(report) else date_words(action.deadline, labels)
        terms = [
            (labels["deadline"], escape(deadline)),
            (labels["target"], prose(action_targets(action, report, labels))),
            (labels["reason"], render_inline(action.why, theme)),
        ]
        rows = "".join(
            f"{theme.row}<td{theme('term')}>{escape(name)}</td><td{theme('term-text')}>{value}</td></tr>"
            for name, value in terms
            if value
        )
        if rows:
            parts.append(
                '<table role="presentation" cellspacing="0" cellpadding="0"'
                f"{theme('terms')}>{rows}</table>{theme.gap(10)}"
            )
        if action.steps:
            parts.append(_steps(action.steps, theme))
        if action.command:
            parts.append(f"<pre{theme('pre')}>{escape(action.command)}</pre>")
        if action.command_withheld:
            parts.append(f"<p{theme('small')}>{escape(labels['command_withheld'])}</p>")
        advice = "".join(
            f"<p{theme('advice-line')}><strong{theme('advice-name')}>{escape(labels[key])}</strong> "
            f"{render_inline(value, theme)}</p>"
            for key, value in (("precaution", action.caution), ("rollback", action.rollback))
            if value
        )
        if advice:
            parts.append(
                '<table role="presentation" cellspacing="0" cellpadding="0"'
                f"{theme('advice')}><tr><td{theme('advice-text')}>{advice}</td></tr></table>"
                f"{theme.gap(14)}"
            )
        reference = safe_link(action.reference_url)
        if reference:
            parts.append(
                f'<p{theme("p")}><a href="{reference}"{theme("more")}>'
                f"{escape(labels['action_reference'])} &rarr;</a></p>"
            )
    return "".join(parts)


def _steps(steps: Sequence[str], theme: Theme) -> str:
    """Numbered steps; a table, because Outlook does not style the numbers of a list."""
    rows = "".join(
        f"{theme.row}<td{theme('step-number')}>{number}</td>"
        f"<td{theme('step-text')}>{render_inline(step, theme)}</td></tr>"
        for number, step in enumerate(steps, start=1)
    )
    return (
        '<table role="presentation" cellspacing="0" cellpadding="0"'
        f"{theme('steps')}>{rows}</table>{theme.gap(6)}"
    )


def _references(report: UpdateReport, theme: Theme) -> str:
    items = []
    for reference in report.references:
        target = safe_link(reference.url)
        title = escape(reference.title)
        name = f'<a href="{target}"{theme("link")}>{title}</a>' if target else title
        note = f"<br>{escape(reference.note)}" if reference.note else ""
        items.append(f"<p{theme('reference')}>{name}{note}</p>")
    if len(items) < 2:
        return "".join(items)
    return f"<div{theme('names')}>{''.join(items)}</div>"  # two lines are not divided by a column


def render_sections(
    report: UpdateReport,
    labels: Mapping[str, str],
    theme: Theme,
    full_list: Optional[Callable[[Sequence[ImpactGroup]], str]] = None,
    pictures: Optional[Mapping[str, str]] = None,
) -> list[tuple[str, str, str]]:
    """Sections of an article as ``(anchor, heading, html)``; the first one has no heading."""
    figures = {
        figure.id: render_figure(figure, labels, theme, report.language, pictures)
        for figure in report.figures
    }
    environment = render_markdown(report.environment, theme) + render_impact_groups(
        report.impact_groups, labels, theme, full_list
    )
    sections = [
        ("article", "", render_markdown(report.body, theme, figures)),
        ("environment", environment_heading(report, labels), environment),
        ("actions", actions_heading(report, labels), render_actions(report, labels, theme)),
        (
            "questions",
            labels["section_questions"],
            _list(report.open_questions, theme) if report.open_questions else "",
        ),
        ("references", labels["section_references"], _references(report, theme)),
    ]
    return [section for section in sections if section[2]]


def environment_heading(report: UpdateReport, labels: Mapping[str, str]) -> str:
    """Heading that already tells how many resources are concerned."""
    if not report.impact_groups:
        return labels["section_environment"]
    return labels["section_resources"].format(count=f"{report.resource_count:,}")


def actions_heading(report: UpdateReport, labels: Mapping[str, str]) -> str:
    """Heading that already tells by when it has to be done."""
    deadline = common_deadline(report)
    if not deadline:
        return labels["section_actions"]
    return labels["section_actions_until"].format(date=date_words(deadline, labels))


# ── Plain text ─────────────────────────────────────────────────


def plain_text(text: str) -> str:
    """Drop Markdown marks and keep link targets readable."""
    text = FIGURE_MARK.sub("", text)
    text = re.sub(r"\[([^\]\n]+)\]\(([^)\s]+)\)", r"\1 (\2)", text)
    text = re.sub(r"(?m)^#{1,6}\s+", "", text)
    text = re.sub(r"\*\*(.+?)\*\*|`([^`\n]+)`", lambda match: match[1] or match[2], text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _figure_text(figure: Figure, language: str) -> str:
    lines = [f"[{figure.title}]"]
    if figure.scene:
        lines += describe(figure.scene, language)
    elif figure.kind == "comparison":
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
    parts += [_figure_text(figure, report.language) for figure in report.figures]
    parts.append(f"[{environment_heading(report, labels)}]\n{plain_text(report.environment)}")
    large = [group for group in report.impact_groups if not fully_listed(group)]
    if large:
        lines = [f"- {group.label}: {group_size(group, labels)}" for group in large]
        for together in _separable(large):
            lines += [
                f"  {owner.name}: {labels['resource_count'].format(count=f'{owner.total:,}')}"
                for owner in holdings(together)[: EMAIL.listed_subscriptions]
            ]
        parts.append("\n".join(lines))
    for group in report.impact_groups:
        if fully_listed(group):
            names = [f"  {name}" for name in resource_names(group.resources)]
            parts.append("\n".join([f"- {group.label}", *names]))
    if report.actions:
        lines = [f"[{actions_heading(report, labels)}]"]
        for number, action in enumerate(report.actions, start=1):
            lines.append(f"{number}. {plain_text(action.task)}")
            for key, value in (
                ("deadline", date_words(action.deadline, labels)),
                ("target", action_targets(action, report, labels)),
                ("reason", plain_text(action.why)),
            ):
                lines += [f"   {labels[key]}: {value}"] if value else []
            lines += [f"   - {plain_text(step)}" for step in action.steps]
            lines += [f"   {action.command}"] if action.command else []
            for key, value in (("precaution", action.caution), ("rollback", action.rollback)):
                lines += [f"   {labels[key]}: {plain_text(value)}"] if value else []
        parts.append("\n".join(lines))
    if report.open_questions:
        questions = "\n".join(f"- {plain_text(item)}" for item in report.open_questions)
        parts.append(f"[{labels['section_questions']}]\n{questions}")
    if report.references:
        links = "\n".join(f"- {item.title}: {item.url}" for item in report.references)
        parts.append(f"[{labels['section_references']}]\n{links}")
    return "\n\n".join(part for part in parts if part.strip())
