"""Web UI presentation layer — templates, design tokens, and static assets.

Separates HTML/CSS/JavaScript design assets (`src/ui/assets/`, `src/ui/templates/`)
from FastAPI route handlers and domain logic (`src/admin/`, `src/archive/`).
Zero external network references are emitted so pages work in isolated private networks.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

_UI_ROOT = Path(__file__).resolve().parent
_ASSETS_DIR = _UI_ROOT / "assets"
_TEMPLATES_DIR = _UI_ROOT / "templates"

DEFAULT_WEB_UI_LANGUAGE = "en"

WEB_FONT_STACK = (
    "'Apple SD Gothic Neo', 'AppleSDGothicNeo-Regular', "
    "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'Malgun Gothic', sans-serif"
)

CONTROL_SURFACE_FAVICON = (
    '<link rel="icon" href="data:image/svg+xml,%3Csvg%20xmlns=%22http%3A%2F%2Fwww.w3.org%2F2000%2Fsvg%22'
    "%20viewBox=%220%200%2032%2032%22%3E%3Crect%20width=%2232%22%20height=%2232%22%20rx=%224%22"
    "%20fill=%22%23172126%22%2F%3E%3Ctext%20x=%2216%22%20y=%2221%22%20text-anchor=%22middle%22"
    "%20fill=%22white%22%20font-family=%22sans-serif%22%20font-size=%2213%22"
    '%20font-weight=%22700%22%3EAZ%3C%2Ftext%3E%3C%2Fsvg%3E">'
)


@lru_cache(maxsize=32)
def load_ui_asset(filename: str) -> str:
    """Read a static CSS/JS/HTML snippet from ``src/ui/assets/``."""
    return (_ASSETS_DIR / filename).read_text(encoding="utf-8")


@lru_cache(maxsize=16)
def load_ui_template(filename: str) -> str:
    """Read an HTML document template from ``src/ui/templates/``."""
    return (_TEMPLATES_DIR / filename).read_text(encoding="utf-8")


def json_for_script(value: Any, *, ensure_ascii: bool = True) -> str:
    """Serialize data for inline ``<script>`` embedding without breaking out of the tag."""
    serialized = (
        json.dumps(value, ensure_ascii=ensure_ascii)
        if ensure_ascii
        else json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    )
    return serialized.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def render_ui_page(template_name: str, replacements: dict[str, str]) -> str:
    """Render an HTML template from ``src/ui/templates/`` with shared design tokens."""
    base_css = load_ui_asset("base.css").replace("__WEB_FONT_STACK__", WEB_FONT_STACK)
    page = load_ui_template(template_name)
    defaults = {
        "__WEB_FAVICON__": CONTROL_SURFACE_FAVICON,
        "__WEB_FONT_FACE__": "",
        "__CONTROL_SURFACE_BASE__": base_css,
        "__WEB_ICONS__": load_ui_asset("icons.html"),
        "__WEB_SCRIPT__": load_ui_asset("base.js"),
        "__WEB_FONT_STACK__": WEB_FONT_STACK,
    }
    merged = {**defaults, **replacements}
    for marker, value in merged.items():
        page = page.replace(marker, value)
    return page


CONTROL_SURFACE_BASE_CSS: str = load_ui_asset("base.css")
CONTROL_SURFACE_ICONS: str = load_ui_asset("icons.html")
CONTROL_SURFACE_SCRIPT: str = load_ui_asset("base.js")
