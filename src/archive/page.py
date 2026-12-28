"""HTML pages of the Archive: the searchable list and one article per report."""

from __future__ import annotations

import html
from typing import Mapping
from urllib.parse import quote

from src.agent.models import ImpactGroup
from src.archive.models import ArchiveDocument
from src.i18n import get_language
from src.i18n.labels import get_labels
from src.report_html import (
    WEB,
    escape,
    portal_query_url,
    render_sections,
    resource_table,
    safe_link,
)
from src.ui import (
    DEFAULT_WEB_UI_LANGUAGE,
    json_for_script,
    load_ui_asset,
    load_ui_template,
    render_ui_page,
)


def _render_shell(
    main: str,
    script: str,
    *,
    nonce: str,
    profile: str,
    user: str,
    language: str,
    title: str,
    admin_enabled: bool,
) -> str:
    labels = get_labels(language)
    return render_ui_page(
        "archive.html",
        {
            "__PAGE_CSS__": load_ui_asset("archive.css"),
            "__LANG__": html.escape(get_language(language).lang_attr, quote=True),
            "__TITLE__": html.escape(title),
            "__SKIP_LABEL__": html.escape(labels["skip_to_content"]),
            "__NAV_LABEL__": html.escape(labels["primary_navigation"], quote=True),
            "__ADMIN_LINK__": (
                '<a class="nav-link" href="/admin">Admin</a>' if admin_enabled else ""
            ),
            "__PROFILE__": html.escape(profile),
            "__USER__": html.escape(user),
            "__NONCE__": html.escape(nonce, quote=True),
            "__PAGE_SCRIPT__": script,
            # 보고서 본문은 마지막에 넣어 본문에 포함된 문자열이 자리표시자로 처리되지 않게 한다.
            "__MAIN__": main,
        },
    )


def render_archive_page(
    nonce: str,
    profile: str,
    user: str,
    language: str = DEFAULT_WEB_UI_LANGUAGE,
    admin_enabled: bool = False,
) -> str:
    """Render the list of reports; the browser loads its rows from the JSON API."""
    labels = get_labels(language)
    main = load_ui_template("archive_list.html").replace(
        "__ACTIVE_FILTERS_LABEL__", html.escape(labels["archive_active_filters"], quote=True)
    )
    script = load_ui_asset("archive.js").replace(
        "__LABELS__", json_for_script(labels, ensure_ascii=False)
    )
    return _render_shell(
        main,
        script,
        nonce=nonce,
        profile=profile,
        user=user,
        language=language,
        title=labels["archive_title"],
        admin_enabled=admin_enabled,
    )


def render_article_page(
    document: ArchiveDocument,
    *,
    nonce: str,
    profile: str,
    user: str,
    back_url: str = "/archive",
    admin_enabled: bool = False,
) -> str:
    """Render one report as an article in the language it was written in."""
    report = document.report
    labels = get_labels(report.language)
    sections = render_sections(
        report,
        labels,
        WEB,
        lambda group: _resource_finder(document.archive_id, group, labels),
    )
    outline = "".join(
        f'<a href="#{anchor}">{escape(heading or labels["section_article"])}</a>'
        for anchor, heading, _ in sections
    )
    body = "".join(
        f'<section id="{anchor}" class="article-section">'
        + (f"<h2>{escape(heading)}</h2>" if heading else "")
        + f"{content}</section>"
        for anchor, heading, content in sections
    )
    script_labels = {
        key: labels[key]
        for key in (
            "archive_copied",
            "archive_copy_error",
            "archive_error",
            "archive_find_count",
            "archive_find_partial",
        )
    }
    main = (
        '<div class="article-toolbar">'
        f'<a class="back" href="{escape(back_url)}" data-icon="arrow-left"><span>{escape(labels["archive_back"])}</span></a>'
        f'<button id="copy-link" class="command secondary" type="button" data-icon="copy"><span>{escape(labels["archive_copy_link"])}</span></button>'
        '<span id="copy-status" class="status" role="status"></span></div>'
        f'<article class="article">{_header(document, labels)}'
        f'<div class="article-layout"><div class="article-body">{body}</div>'
        f'<aside class="article-side">{_facts(document, labels)}'
        f'<nav class="article-outline" aria-label="{escape(labels["archive_outline"])}">{outline}</nav>'
        "</aside></div></article>"
    )
    return _render_shell(
        main,
        load_ui_asset("article.js").replace(
            "__LABELS__", json_for_script(script_labels, ensure_ascii=False)
        ),
        nonce=nonce,
        profile=profile,
        user=user,
        language=report.language,
        title=report.headline,
        admin_enabled=admin_enabled,
    )


def _header(document: ArchiveDocument, labels: Mapping[str, str]) -> str:
    report = document.report
    update = document.update
    published = update.published_date.date().isoformat() if update.published_date else ""
    category = labels.get(f"archive_category_{report.category}", report.category)
    meta = [
        published,
        ", ".join(update.azure_services[:3]),
        labels["reading_time"].format(minutes=report.reading_minutes),
    ]
    source = safe_link(update.link)
    title = escape(update.title)
    if source:
        title = f'<a href="{source}">{title}</a>'
    return (
        '<header class="article-head">'
        f'<p class="article-kicker">{escape(category)}</p>'
        f"<h1>{escape(report.headline)}</h1>"
        f'<p class="article-lead">{escape(report.summary)}</p>'
        f'<p class="article-meta">{escape(" · ".join(part for part in meta if part))}</p>'
        f'<p class="article-meta">{escape(labels["original_announcement"])}: {title}</p>'
        "</header>"
    )


def _facts(document: ArchiveDocument, labels: Mapping[str, str]) -> str:
    report = document.report
    rows = [
        (
            labels["col_importance"],
            f'<span class="badge {report.importance}">{escape(labels["level_" + report.importance])}</span>',
        ),
        (
            labels["col_impact"],
            f'<span class="badge {report.impact_level}">{escape(labels["level_" + report.impact_level])}</span>',
        ),
        (labels["relevance"], escape(labels[f"relevance_{report.relevance.value}"])),
    ]
    if report.effective_date:
        rows.append((labels["archive_effective_date"], escape(report.effective_date)))
    if report.resource_count:
        rows.append((labels["archive_affected"], f"{report.resource_count:,}"))
    rows.append(
        (labels["archive_analyzed_at"], document.analyzed_at.strftime("%Y-%m-%d %H:%M UTC"))
    )
    return (
        '<dl class="article-facts">'
        + "".join(f"<div><dt>{escape(name)}</dt><dd>{value}</dd></div>" for name, value in rows)
        + "</dl>"
    )


def _resource_finder(archive_id: str, group: ImpactGroup, labels: Mapping[str, str]) -> str:
    """Search box, CSV download, and Portal query of one large group."""
    base = f"/api/archive/analyses/{quote(archive_id)}/resources"
    links = f'<a class="command secondary" href="{base}.csv?group={escape(group.id)}">{escape(labels["archive_download_csv"])}</a>'
    portal = portal_query_url(group.kql)
    if portal:
        links += f'<a class="command secondary" href="{escape(portal)}" target="_blank" rel="noopener noreferrer">{escape(labels["archive_open_query"])}</a>'
    return (
        f'<div class="finder" data-source="{base}?group={escape(group.id)}">'
        '<div class="finder-bar">'
        f'<input type="search" maxlength="200" aria-label="{escape(labels["archive_find_resource"])}" placeholder="{escape(labels["archive_find_resource"])}">'
        f"{links}</div>"
        '<p class="status finder-status" role="status"></p>'
        f'<div class="finder-results" hidden>{resource_table("", labels, WEB)}'
        f'<button type="button" class="command secondary finder-more" hidden>{escape(labels["archive_load_more"])}</button></div></div>'
    )
