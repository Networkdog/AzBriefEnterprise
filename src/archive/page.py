"""Server-rendered HTML adapter for browsing canonical analysis archives.

Markup, CSS, and client JavaScript live in ``src/ui/templates/archive.html`` and
``src/ui/assets/archive.{css,js}``, bound per request with a strict CSP nonce.
"""

from __future__ import annotations

import html

from src.i18n import get_language
from src.i18n.labels import get_labels
from src.ui import (
    DEFAULT_WEB_UI_LANGUAGE,
    WEB_FONT_STACK,
    json_for_script,
    load_ui_asset,
    render_ui_page,
)


def render_archive_page(
    nonce: str,
    profile: str,
    user: str,
    language: str = DEFAULT_WEB_UI_LANGUAGE,
    admin_enabled: bool = False,
) -> str:
    """Render the archive shell with escaped identity and a nonce-bound script."""
    labels = dict(get_labels(language))
    labels.pop("col_job_relevance", None)
    labels_json = json_for_script(labels, ensure_ascii=False)
    admin_link = '<a class="nav-link" href="/admin">Admin</a>' if admin_enabled else ""
    archive_css = load_ui_asset("archive.css").replace("__WEB_FONT_STACK__", WEB_FONT_STACK)
    archive_js = load_ui_asset("archive.js").replace("__LABELS__", labels_json)
    return render_ui_page(
        "archive.html",
        {
            "__NONCE__": html.escape(nonce, quote=True),
            "__PAGE_CSS__": archive_css,
            "__PAGE_SCRIPT__": archive_js,
            "__LANG__": html.escape(get_language(language).lang_attr, quote=True),
            "__TITLE__": html.escape(labels["archive_title"]),
            "__NAV_LABEL__": html.escape(labels["primary_navigation"], quote=True),
            "__ADMIN_LINK__": admin_link,
            "__ACTIVE_FILTERS_LABEL__": html.escape(labels["archive_active_filters"], quote=True),
            "__OUTLINE_LABEL__": html.escape(labels["archive_outline"], quote=True),
            "__PROFILE__": html.escape(profile),
            "__USER__": html.escape(user),
        },
    )
