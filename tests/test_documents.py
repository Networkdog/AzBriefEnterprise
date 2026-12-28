"""The document library follows links to depth two and never invents or loses a page."""

import pytest

from src.agent.documents import DocumentLibrary, excerpt

BASE = "https://learn.microsoft.com/en-us/azure"


def _page(text: str, *links: str, visuals: list[dict] | None = None) -> dict:
    return {
        "content": f"# Page\n\n{text} " + "This paragraph explains the page in enough words. " * 2,
        "links": [{"url": url, "text": url.rsplit("/", 1)[-1], "section": "Next"} for url in links],
        "visuals": visuals or [],
    }


@pytest.mark.asyncio
async def test_reads_linked_pages_previews_the_next_level_and_fetches_deeper_on_request(
    fakes, factory
) -> None:
    learn = fakes.Learn(
        {
            f"{BASE}/storage/tls": _page("TLS", f"{BASE}/storage/migrate"),
            f"{BASE}/storage/migrate": _page("Migration", f"{BASE}/storage/clients"),
            f"{BASE}/storage/clients": _page("Clients", f"{BASE}/storage/too-deep"),
        }
    )
    library = DocumentLibrary(learn)
    await library.open(factory.update())

    assert learn.fetched == [f"{BASE}/storage/tls", f"{BASE}/storage/migrate"]
    assert [item.url for item in library.linked_documents()] == [f"{BASE}/storage/tls"]
    assert "[D2] migrate (linked from D1)" in library.catalog()
    clients = next(item for item in library.documents.values() if item.url.endswith("clients"))
    assert clients.content == ""

    read = await library.read([clients.id])

    assert [item.url for item in read] == [f"{BASE}/storage/clients"]
    # 원문에서 두 단계까지만 따라간다.
    assert not any(item.url.endswith("too-deep") for item in library.documents.values())


@pytest.mark.asyncio
async def test_an_announcement_without_readable_links_falls_back_to_search(fakes, factory) -> None:
    learn = fakes.Learn(
        {f"{BASE}/storage/found": _page("Found")},
        hits=[{"url": f"{BASE}/storage/found", "title": "Found", "excerpt": "About TLS"}],
    )
    library = DocumentLibrary(learn)
    await library.open(factory.update())

    assert library.gaps == [f"Linked page could not be read: {BASE}/storage/tls"]
    assert [item.title for item in library.linked_documents()] == ["found"]


@pytest.mark.asyncio
async def test_a_redirect_to_a_known_page_keeps_it_among_the_linked_documents(
    fakes, factory
) -> None:
    short = "https://aka.ms/storage-tls"
    learn = fakes.Learn(
        {
            f"{BASE}/storage/overview": _page("Overview", f"{BASE}/storage/tls"),
            short: {**_page("TLS"), "url": f"{BASE}/storage/tls"},
            f"{BASE}/storage/tls": _page("TLS"),
        }
    )
    update = factory.update(
        learn_more_links=[
            {"text": "Overview", "url": f"{BASE}/storage/overview"},
            {"text": "TLS", "url": short},
        ]
    )
    library = DocumentLibrary(learn)
    await library.open(update)

    urls = [item.url for item in library.linked_documents()]
    assert sorted(urls) == [f"{BASE}/storage/overview", f"{BASE}/storage/tls"]


@pytest.mark.asyncio
async def test_links_outside_of_official_hosts_are_not_followed(fakes, factory) -> None:
    learn = fakes.Learn({f"{BASE}/storage/tls": _page("TLS", "https://example.com/phishing")})
    library = DocumentLibrary(learn)
    await library.open(
        factory.update(
            learn_more_links=[
                {"text": "Bad", "url": "https://example.com/start"},
                {"text": "TLS", "url": f"{BASE}/storage/tls"},
            ]
        )
    )
    assert learn.fetched == [f"{BASE}/storage/tls"]
    assert library.gaps == ["Linked page could not be read: https://example.com/start"]


def test_excerpt_drops_whole_unrelated_sections_and_names_them() -> None:
    page = "# Title\n\nIntro\n\n" + "".join(
        f"## {name}\n\n{name.lower()} text. " + "filler " * 60 + "\n\n"
        for name in ("Billing", "Retention", "Quotas")
    )
    text = excerpt(page, 700, focus="retention of backups")

    assert "retention text." in text
    assert "billing text." not in text
    assert "Sections left out for length: Billing" in text
