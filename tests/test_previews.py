"""The offline previews run the real application and the real email over finished reports."""

import re
import subprocess
import sys
from email import message_from_bytes
from email.policy import default

_WEB = """
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient
from scripts.preview_web import create_app

with TemporaryDirectory() as root, TestClient(create_app(Path(root), 5000)) as client:
    assert client.get("/admin").status_code == 200
    items = client.get("/api/archive/analyses").json()["items"]
    for archive_id in {item["update_id"]: item["archive_id"] for item in items}.values():
        page = client.get(f"/archive/{archive_id}")
        assert page.status_code == 200 and "<article" in page.text
    run = client.post("/api/admin/runs", json={"mode": "recent", "recent_count": 1})
    assert run.status_code == 409, run.text
"""


def _run(*arguments: str) -> None:
    # 미리보기는 환경 변수와 클래스를 바꾸므로 다른 테스트와 프로세스를 나눈다.
    result = subprocess.run(
        [sys.executable, *arguments], capture_output=True, text=True, encoding="utf-8", timeout=120
    )
    assert result.returncode == 0, result.stderr[-2000:]


def test_web_preview_serves_every_sample_without_starting_an_analysis() -> None:
    _run("-c", _WEB)


def test_email_preview_writes_the_digest_with_and_without_styles(tmp_path) -> None:
    _run("-m", "scripts.preview_email", "--output-dir", str(tmp_path), "--resources", "5000")
    digest = (tmp_path / "digest.html").read_text(encoding="utf-8")
    plain = (tmp_path / "digest-inline-only.html").read_text(encoding="utf-8")
    assert "<style" in digest and "<style" not in plain
    assert (tmp_path / "digest.txt").stat().st_size > 500

    mail = message_from_bytes((tmp_path / "digest.eml").read_bytes(), policy=default)
    page = mail.get_body(("html",)).get_content()
    images = [part for part in mail.walk() if part.get_content_type() == "image/png"]
    assert images and {part["Content-ID"].strip("<>") for part in images} == set(
        re.findall(r'src="cid:([^"]+)"', page)
    )
