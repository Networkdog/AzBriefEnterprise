"""Write digest emails built from the sample reports to local HTML files.

    python -m scripts.preview_email --output-dir out/email-preview

Nothing is sent. The digest is written as a page for the browser, without its ``<style>`` element,
which is what clients show that remove it, and as ``digest.eml``. The new Outlook opens that file
with a double click, and Outlook on the web when it is dropped on the reading pane: this shows what
they really keep of the layout and of everything a reader can open or point at.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
from dataclasses import replace
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path

os.environ.setdefault("AZBRIEF_SKIP_DOTENV", "1")
os.environ.setdefault("AZURE_TENANT_ID", "00000000-0000-4000-8000-000000000000")

from scripts.sample_reports import ENTERPRISE_RESOURCES, sample_reports  # noqa: E402
from src.agent.models import RoleFit  # noqa: E402
from src.email.digest import DigestItem, DigestMessage, build_digest  # noqa: E402

ARCHIVE_URL = "https://azbrief.example.com/archive/{id}"
_FITS = {
    "568586": RoleFit(
        level="high", note="담당하는 Functions 앱의 런타임을 업그레이드할 일정을 정해야 합니다."
    ),
    "582195": RoleFit(level="low"),
    "582734": RoleFit(level="low"),
}
_WITHOUT_ARCHIVE = "582734"


async def build_items(resources: int) -> list[DigestItem]:
    """Digest items as someone who runs Functions apps gets them.

    The front page shows every size of a story: the lead, another update that asks for action,
    and columns, one of them for an update that could not be explained. Two updates lie outside
    of this work and are folded, one of them without an Archive to open it in.
    """
    # Some samples explain the same update for another organization; a digest has it once.
    samples = {
        update.id: (update, report)
        for update, report in reversed(await sample_reports(resources=resources))
    }
    items = [
        DigestItem(
            update,
            report,
            archive_url="" if update.id == _WITHOUT_ARCHIVE else ARCHIVE_URL.format(id=update.id),
            role_fit=_FITS.get(update.id, RoleFit(level="medium")),
        )
        for update, report in samples.values()
    ]
    unexplained = replace(
        items[0].update,
        id="582247",
        title="[In preview] Public Preview: IPv6 support for Azure Storage",
        link="https://azure.microsoft.com/updates?id=582247",
    )
    return [*items, DigestItem(unexplained)]


def as_mail_file(digest: DigestMessage) -> bytes:
    """The digest with its attached images, as a mail app stores a message."""
    mail = EmailMessage()
    mail["Subject"] = digest.subject
    mail["From"] = "AzBrief <azbrief@example.com>"
    mail["To"] = "reader@example.com"
    mail["Date"] = format_datetime(datetime.now(timezone.utc))
    mail.set_content(digest.text)
    mail.add_alternative(digest.html, subtype="html")
    page = mail.get_payload()[1]
    for image in digest.images:
        page.add_related(
            image.content, "image", "png", cid=f"<{image.content_id}>", filename=image.name
        )
    return mail.as_bytes()


def main() -> None:
    """Render the previews and print their paths."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output-dir", type=Path, default=Path("out/email-preview"))
    parser.add_argument("--resources", type=int, default=ENTERPRISE_RESOURCES)
    arguments = parser.parse_args()
    arguments.output_dir.mkdir(parents=True, exist_ok=True)
    items = asyncio.run(build_items(arguments.resources))
    message = build_digest(items, date_range="2026-12-14 ~ 2026-12-20", language="ko")
    html = message.standalone_html()
    outputs = {
        "digest.html": html,
        "digest-inline-only.html": re.sub(r"(?s)<style.*?</style>", "", html),
        "digest.txt": f"{message.subject}\n\n{message.text}",
        "digest.eml": as_mail_file(message),
    }
    for name, content in outputs.items():
        path = arguments.output_dir / name
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        print(f"{path} ({path.stat().st_size / 1024:,.0f} KB)")


if __name__ == "__main__":
    main()
