"""Server-rendered HTML adapter for the AzBrief admin console.

Markup, CSS, and client JavaScript live in ``src/ui/templates/admin.html`` and
``src/ui/assets/admin.{css,js}``, bound per request with a strict CSP nonce.
"""

from __future__ import annotations

from html import escape

from src.ui import WEB_FONT_STACK, load_ui_asset, render_ui_page


def render_admin_page(
    nonce: str,
    profile: str,
    user: str,
    archive_enabled: bool = False,
) -> str:
    """Render the admin console HTML for one request."""
    archive_link = '<a class="nav-link" href="/archive">Archive</a>' if archive_enabled else ""
    admin_css = load_ui_asset("admin.css").replace("__WEB_FONT_STACK__", WEB_FONT_STACK)
    return render_ui_page(
        "admin.html",
        {
            "__NONCE__": escape(nonce, quote=True),
            "__PAGE_CSS__": admin_css,
            "__PAGE_SCRIPT__": load_ui_asset("admin.js"),
            "__PROFILE__": escape(profile),
            "__ARCHIVE_LINK__": archive_link,
            "__USER__": escape(user),
        },
    )
