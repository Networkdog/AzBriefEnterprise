"""Layer boundaries, UI/design separation, and removal of former runtimes."""

from __future__ import annotations

import ast
from pathlib import Path

from scripts import package_appservice

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


def _imported_modules(py_file: Path) -> set[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return modules


def test_analysis_core_never_imports_web_ui_or_control_plane_modules() -> None:
    """Core modules must never import HTTP routers or UI."""
    forbidden_prefixes = (
        "fastapi",
        "uvicorn",
        "src.main",
        "src.ui",
        "src.middleware",
        "src.admin.router",
        "src.admin.page",
        "src.admin.auth",
        "src.archive.router",
        "src.archive.page",
        "src.archive.auth",
        "src.email",
        "src.orchestrator",
        "src.delivery",
    )
    core_dirs = tuple(SRC / name for name in ("agent", "illustration", "rss", "services", "i18n"))
    for directory in core_dirs:
        for py_file in directory.rglob("*.py"):
            imports = _imported_modules(py_file)
            violations = [
                mod
                for mod in imports
                if any(
                    mod == prefix or mod.startswith(f"{prefix}.") for prefix in forbidden_prefixes
                )
            ]
            assert (
                not violations
            ), f"{py_file.relative_to(ROOT)} imports UI/HTTP layer: {violations}"


def test_web_pages_delegate_html_css_and_js_to_externalized_ui_assets() -> None:
    """Page adapters must not embed raw HTML documents, <style>, or <script> blocks."""
    for page_adapter in (
        SRC / "admin" / "page.py",
        SRC / "archive" / "page.py",
    ):
        source = page_adapter.read_text(encoding="utf-8")
        lowered = source.lower()
        assert "<!doctype html>" not in lowered, page_adapter
        assert "<style" not in lowered, page_adapter
        assert "<script" not in lowered, page_adapter

    expected_assets = {
        "base.css",
        "base.js",
        "icons.html",
        "admin.css",
        "admin.js",
        "archive.css",
        "archive.js",
        "article.js",
    }
    present_assets = {path.name for path in (SRC / "ui" / "assets").iterdir() if path.is_file()}
    assert expected_assets <= present_assets

    expected_templates = {"admin.html", "archive.html", "archive_list.html"}
    present_templates = {
        path.name for path in (SRC / "ui" / "templates").iterdir() if path.is_file()
    }
    assert expected_templates <= present_templates

    # App Service zip package must ship every externalized UI and email asset.
    packaged = set(package_appservice.collect_entries())
    for asset in expected_assets:
        assert f"src/ui/assets/{asset}" in packaged
    for template in expected_templates:
        assert f"src/ui/templates/{template}" in packaged
    assert "src/email/assets/client_compat.css" in packaged
    assert "src/email/assets/responsive.css" in packaged
    for asset in ("objects.json", "NotoSansKR-Regular.ttf", "NotoSansJP-SemiBold.ttf", "OFL.txt"):
        assert f"src/illustration/assets/{asset}" in packaged


def test_feature_auth_modules_use_shared_ui_auth_without_cross_feature_coupling() -> None:
    """Archive must not depend on Admin's auth or page modules."""
    archive_auth_imports = _imported_modules(SRC / "archive" / "auth.py")
    assert "src.ui.auth" in archive_auth_imports
    assert "src.admin.auth" not in archive_auth_imports


def test_analysis_runs_in_this_process_without_an_agent_framework() -> None:
    """One pipeline calls the Prompt Agents directly; no second runtime can come back unnoticed."""
    forbidden = ("langgraph", "langchain", "langchain_core", "azure.ai.agentserver")
    for py_file in SRC.rglob("*.py"):
        imports = _imported_modules(py_file)
        assert not [mod for mod in imports if mod.startswith(forbidden)], py_file
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
    assert not any(name in requirements for name in ("langgraph", "langchain", "agentserver"))


def test_rendering_and_storage_do_not_depend_on_the_analysis_pipeline() -> None:
    """Archive, email, and UI work on finished reports only."""
    steps = ("analyzer", "research", "writing", "illustrating", "foundry")
    pipeline = {f"src.agent.{name}" for name in steps}
    files = [SRC / "report_html.py", *(SRC / "services").rglob("*.py")]
    for package in ("archive", "email", "illustration", "ui"):
        files += (SRC / package).rglob("*.py")
    for py_file in files:
        assert not _imported_modules(py_file) & pipeline, py_file


def test_former_deployment_artifacts_are_removed() -> None:
    """AzBrief ships one deployment topology: Azure App Service with a WebJob."""
    removed_paths = (
        "Dockerfile",
        "docker-compose.yml",
        "src/web_design.py",
        "src/web_fonts.py",
        "infra/enterprise",
        "infra/v2",
        "infra/kt",
        "infra/azure-mcp-server",
        "infra/azbrief-enterprise-deploy.json",
        "infra/createUiDefinition.json",
        ".github/workflows/deploy-container-app.yml",
        "scripts/build_v2_ui.py",
        "scripts/deploy_v2.py",
        "scripts/deploy_kt.py",
        "scripts/deploy_kt_once.ps1",
        "scripts/setup_customer.ps1",
        "scripts/deploy_dev.ps1",
        "azure.yaml",
        ".agentignore",
        "hosted_agent_main.py",
        "src/hosted_agent.py",
        "src/agent/prompts",
    )
    for rel in removed_paths:
        assert not (ROOT / rel).exists(), f"Legacy artifact still exists: {rel}"
