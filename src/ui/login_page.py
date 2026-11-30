"""Thin HTML page adapter for built-in password sign-in."""

from __future__ import annotations

from html import escape

from src.ui import WEB_FONT_STACK, load_ui_asset, render_ui_page


def render_login_page(nonce: str, next_path: str) -> str:
    """Render the self-contained CSP-nonced login screen."""
    login_css = load_ui_asset("login.css").replace("__WEB_FONT_STACK__", WEB_FONT_STACK)
    return render_ui_page(
        "login.html",
        {
            "__NONCE__": escape(nonce, quote=True),
            "__PAGE_CSS__": login_css,
            "__PAGE_SCRIPT__": load_ui_asset("login.js"),
            "__NEXT_PATH__": escape(next_path, quote=True),
        },
    )
