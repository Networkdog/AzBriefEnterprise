"""Write digest emails built from the sample reports to local HTML files.

    python -m scripts.preview_email --output-dir out/email-preview

Nothing is sent. Each digest is written twice: as delivered, and without its ``<style>``
element, which is what clients show that remove it.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
from pathlib import Path

os.environ.setdefault("AZBRIEF_SKIP_DOTENV", "1")
os.environ.setdefault("AZURE_TENANT_ID", "00000000-0000-4000-8000-000000000000")

from scripts.sample_reports import ENTERPRISE_RESOURCES, sample_reports  # noqa: E402
from src.agent.models import RoleFit  # noqa: E402
from src.email.digest import DigestItem, build_digest  # noqa: E402

ARCHIVE_URL = "https://azbrief.example.com/archive/{id}"


async def build_items(resources: int) -> list[DigestItem]:
    """Digest items of the samples, the first one rated for a role and the last one failed."""
    items = [
        DigestItem(update, report, archive_url=ARCHIVE_URL.format(id=update.id))
        for update, report in await sample_reports(resources=resources)
    ]
    fit = RoleFit(level="high", note="담당하는 Functions 앱의 런타임을 올릴 일정을 정해야 합니다.")
    first, last = items[0], items[-1]
    return [
        DigestItem(first.update, first.report, first.archive_url, fit),
        *items[1:],
        DigestItem(last.update),
    ]


def main() -> None:
    """Render the previews and print their paths."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output-dir", type=Path, default=Path("out/email-preview"))
    parser.add_argument("--resources", type=int, default=ENTERPRISE_RESOURCES)
    arguments = parser.parse_args()
    arguments.output_dir.mkdir(parents=True, exist_ok=True)
    items = asyncio.run(build_items(arguments.resources))
    message = build_digest(items, date_range="2026-12-14 ~ 2026-12-20", language="ko")
    outputs = {
        "digest.html": message.html,
        "digest-inline-only.html": re.sub(r"(?s)<style.*?</style>", "", message.html),
        "digest.txt": f"{message.subject}\n\n{message.text}",
    }
    for name, content in outputs.items():
        path = arguments.output_dir / name
        path.write_text(content, encoding="utf-8", newline="\n")
        print(f"{path} ({len(content.encode('utf-8')) / 1024:,.0f} KB)")


if __name__ == "__main__":
    main()
