"""HTML pages of the Archive: the searchable list and one article per report."""

from __future__ import annotations

import html
from datetime import datetime, timezone
from typing import Mapping, Sequence
from urllib.parse import quote

from src.agent.models import ImpactGroup
from src.archive.models import ArchiveDocument
from src.i18n import get_language
from src.i18n.labels import get_labels
from src.illustration.scenes import date_words
from src.report_html import (
    WEB,
    escape,
    font_stack,
    group_names,
    portal_query_url,
    prose,
    render_facts,
    render_sections,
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
            "__PAGE_CSS__": load_ui_asset("archive.css").replace(
                "__REPORT_FONT_STACK__", font_stack(get_language(language).code)
            ),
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
    today = datetime.now(timezone.utc).date()
    sections = render_sections(
        report,
        labels,
        WEB,
        lambda groups: _resource_finder(document.archive_id, groups, labels),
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
        f'<div class="article-layout"><div class="article-body">'
        f"{render_facts(report, labels, WEB, today)}{body}</div>"
        f'<aside class="article-side"><nav class="article-outline" aria-label="{escape(labels["archive_outline"])}">'
        f'<p>{escape(labels["archive_outline"])}</p>{outline}</nav>{_facts(document, labels)}'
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
    urgent = bool(report.actions)
    kicker = [labels["digest_needs_action"]] if urgent else []
    if not urgent and report.applies:
        kicker.append(labels["digest_concerns_us"])
    kicker.append(labels.get(f"archive_category_{report.category}", report.category))
    published = update.published_date.date().isoformat() if update.published_date else ""
    meta = [
        ", ".join(update.azure_services[:3]),
        labels["reading_time"].format(minutes=report.reading_minutes),
        labels["announced"].format(date=date_words(published, labels)) if published else "",
    ]
    source = safe_link(update.link)
    title = escape(update.title)
    if source:
        title = f'<a href="{source}">{title}</a>'
    return (
        '<header class="article-head">'
        f'<p class="article-kicker{" urgent" if urgent else ""}">'
        f'{escape(" · ".join(kicker))}</p>'
        f"<h1>{prose(report.headline)}</h1>"
        f'<p class="article-lead">{prose(report.summary)}</p>'
        f'<p class="article-meta">{escape(" · ".join(part for part in meta if part))}</p>'
        f'<p class="article-meta">{escape(labels["original_announcement"])}: {title}</p>'
        "</header>"
    )


def _facts(document: ArchiveDocument, labels: Mapping[str, str]) -> str:
    report = document.report
    rows = [(labels["relevance"], escape(labels[f"relevance_{report.relevance.value}"]))]
    if report.effective_date:
        day = date_words(report.effective_date, labels)
        rows.append((labels["archive_effective_date"], escape(day)))
    rows.append(
        (labels["archive_analyzed_at"], document.analyzed_at.strftime("%Y-%m-%d %H:%M UTC"))
    )
    return (
        '<dl class="article-facts">'
        + "".join(f"<div><dt>{escape(name)}</dt><dd>{value}</dd></div>" for name, value in rows)
        + "</dl>"
    )


def _resource_finder(
    archive_id: str, groups: Sequence[ImpactGroup], labels: Mapping[str, str]
) -> str:
    """One search over all resources of a report, the CSV file, and the queries in the Portal."""
    base = f"/api/archive/analyses/{quote(archive_id)}/resources"
    links = f'<a href="{base}.csv">{escape(labels["archive_download_csv"])}</a>'
    kinds = group_names(groups)
    for group in groups:
        portal = portal_query_url(group.kql)
        if portal:
            name = labels["archive_open_query"]
            if len(groups) > 1:
                name += f": {kinds[group.id]}"
            links += (
                f'<a href="{escape(portal)}" target="_blank" rel="noopener noreferrer">'
                f"{escape(name)}</a>"
            )
    columns = (("col_subscription", 36), ("col_resource", 32), ("col_settings", 32))
    head = "".join(
        f'<th scope="col" width="{width}%"{WEB("th")}>{escape(labels[key])}</th>'
        for key, width in columns
    )
    return (
        f'<div class="finder" data-source="{base}">'
        f'<input type="search" maxlength="200" aria-label="{escape(labels["archive_find_resource"])}" placeholder="{escape(labels["archive_find_resource"])}">'
        '<p class="status finder-status" role="status"></p>'
        '<div class="finder-results" hidden>'
        f'<table cellspacing="0" cellpadding="0" border="0"{WEB("table", "resources")}>'
        f"<thead><tr>{head}</tr></thead><tbody></tbody></table>"
        f'<button type="button" class="command secondary finder-more" hidden>{escape(labels["archive_load_more"])}</button></div>'
        f'<div class="finder-links">{links}</div></div>'
    )
