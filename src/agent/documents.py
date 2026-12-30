"""Documentation gathered for one Azure Update.

Reading order: the pages the announcement links to (depth 0), the pages those link to
(depth 1, fetched ahead so their titles and introductions can be judged), and the pages
behind them (depth 2, fetched only when the researcher asks for one).
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from typing import Iterable, Optional
from urllib.parse import urlsplit

from structlog import get_logger

from src.rss.parser import AzureUpdate
from src.services.microsoft_learn import (
    ALLOWED_FETCH_DOMAINS,
    DOCUMENTATION_REDIRECT_DOMAINS,
    MicrosoftLearnService,
    normalize_documentation_url,
)

logger = get_logger()

MAX_DEPTH = 2
MAX_LINKED_PAGES = 6
MAX_FIRST_LEVEL_PAGES = 30
MAX_SEARCH_RESULTS = 6
PARALLEL_FETCHES = 8
COLLECT_TIMEOUT_S = 60.0
DOCUMENT_CHARS = 40_000
RESEARCH_DOCUMENT_CHARS = 20_000
WRITER_DOCUMENT_CHARS = 220_000
LISTED_LINKS_PER_DOCUMENT = 60
INTRO_CHARS = 220

_HEADING = re.compile(r"(?m)^(?=#{1,3} )")
_WORD = re.compile(r"[a-z0-9][a-z0-9.+-]{2,}")
_COMMON_WORDS = frozenset(
    "azure microsoft generally available public preview retirement support supports now with for "
    "the and from this that are will new using use your can you into".split()
)


@dataclass
class Document:
    """One page known to the library; ``content`` stays empty until it is read."""

    id: str
    url: str
    title: str
    depth: int
    parent: str = ""
    section: str = ""
    intro: str = ""
    content: str = ""
    links: list[str] = field(default_factory=list)
    visuals: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Visual:
    """A diagram or screenshot published in one of the documents."""

    id: str
    url: str
    alt: str
    caption: str
    section: str
    document: str


def _introduction(content: str) -> str:
    """First real paragraph, used to judge a page without reading it."""
    for block in content.split("\n\n"):
        text = " ".join(block.split())
        if len(text) >= 60 and not text.startswith(("#", "|", "```", "- ", "[", ">")):
            return text[:INTRO_CHARS]
    return " ".join(content.split())[:INTRO_CHARS]


def _keywords(text: str) -> set[str]:
    return {word for word in _WORD.findall(text.casefold()) if word not in _COMMON_WORDS}


def excerpt(content: str, limit: int, focus: str = "") -> str:
    """Fit a page into ``limit`` characters by dropping its least related sections whole."""
    if len(content) <= limit:
        return content
    sections = [part for part in _HEADING.split(content) if part.strip()]
    terms = _keywords(focus)
    ranked = sorted(
        range(len(sections)),
        key=lambda index: (
            index != 0,
            -sum(sections[index].casefold().count(term) for term in terms)
            / (len(sections[index]) ** 0.5),
            index,
        ),
    )
    kept: set[int] = set()
    used = 0
    for index in ranked:
        size = len(sections[index])
        if used + size > limit and kept:
            continue
        kept.add(index)
        used += min(size, limit)
        if used >= limit:
            break
    parts: list[str] = []
    omitted: list[str] = []
    for index, section in enumerate(sections):
        if index in kept:
            parts.append(section[:limit])
        else:
            omitted.append(section.splitlines()[0].lstrip("# ")[:80])
    note = f"[Sections left out for length: {'; '.join(omitted[:20])}]"
    return "".join(parts).rstrip() + f"\n\n{note}"


class DocumentLibrary:
    """Every page discovered for one update, addressed by short ids such as ``D3``."""

    def __init__(self, service: MicrosoftLearnService):
        self._service = service
        self._fetch_slots = asyncio.Semaphore(PARALLEL_FETCHES)
        self._ids: dict[str, str] = {}
        self._aliases: dict[str, str] = {}
        self._fetching: dict[str, asyncio.Task[bool]] = {}
        self.documents: dict[str, Document] = {}
        self.visuals: dict[str, Visual] = {}
        self.gaps: list[str] = []
        self.topic = ""

    async def open(self, update: AzureUpdate) -> None:
        """Read the linked pages and preview the pages they link to."""
        self.topic = f"{update.title} {' '.join(update.azure_services)}"
        linked: list[str] = []
        for link in update.learn_more_links or []:
            document_id = self._register(link.get("url", ""), link.get("text", ""), depth=0)
            if document_id is None:
                self.gaps.append(f"Linked page could not be read: {link.get('url', '')}")
            elif document_id not in linked:
                linked.append(document_id)
        await self._fetch_all(linked[:MAX_LINKED_PAGES])

        if not any(document.content for document in self.documents.values()):
            found = await self.search(update.title, depth=0)
            await self._fetch_all(found[:3])

        first_level = [
            link
            for document in list(self.documents.values())
            if document.depth == 0
            for link in document.links
        ]
        await self._fetch_all(list(dict.fromkeys(first_level))[:MAX_FIRST_LEVEL_PAGES])
        logger.info(
            "documents_collected",
            linked=len(linked),
            read=sum(bool(document.content) for document in self.documents.values()),
            known=len(self.documents),
            visuals=len(self.visuals),
            gaps=len(self.gaps),
        )

    async def search(self, query: str, *, depth: int = 1) -> list[str]:
        """Add Microsoft Learn search results to the library and return their ids."""
        found: list[str] = []
        for hit in await self._service.search(query, top=MAX_SEARCH_RESULTS):
            document_id = self._register(hit["url"], hit["title"], depth=depth)
            if document_id is None or document_id in found:
                continue
            document = self.documents[document_id]
            document.intro = document.intro or " ".join(hit["excerpt"].split())[:INTRO_CHARS]
            found.append(document_id)
        return found

    async def read(self, ids: Iterable[str]) -> list[Document]:
        """Return the requested pages, fetching the ones that are not in memory yet."""
        known = [item for item in dict.fromkeys(ids) if item in self.documents]
        await self._fetch_all(known)
        resolved = dict.fromkeys(self.resolve(item) for item in known)
        return [self.documents[item] for item in resolved if self.documents[item].content]

    def resolve(self, document_id: str) -> str:
        """Id that holds the text when two links turned out to lead to the same page."""
        return self._aliases.get(document_id, document_id)

    def render(
        self, document: Document, *, limit: int = RESEARCH_DOCUMENT_CHARS, links: bool = True
    ) -> str:
        """Render one page with the links and images that can be requested from it."""
        lines = [
            f"### [{document.id}] {document.title}",
            f"URL: {document.url}",
            "",
            excerpt(document.content, limit, self.topic),
        ]
        if links and document.links:
            lines.append(f"\nLinks in {document.id}:")
            for link_id in document.links[:LISTED_LINKS_PER_DOCUMENT]:
                link = self.documents[link_id]
                section = f" (section: {link.section})" if link.section else ""
                lines.append(f"- [{link.id}] {link.title}{section}")
        return "\n".join(lines)

    def catalog(self) -> str:
        """List readable pages that are not part of the announcement's own links."""
        lines = []
        for document in self.documents.values():
            if document.depth == 0 or not (document.content or document.intro):
                continue
            origin = f" (linked from {document.parent})" if document.parent else ""
            lines.append(f"- [{document.id}] {document.title}{origin}: {document.intro}")
        return "\n".join(lines)

    def linked_documents(self) -> list[Document]:
        """Pages the announcement points to, or the best search results without links."""
        return [item for item in self.documents.values() if item.depth == 0 and item.content]

    def writer_text(self, documents: list[Document], budget: int = WRITER_DOCUMENT_CHARS) -> str:
        """Full text of the selected pages within a budget of characters."""
        parts: list[str] = []
        remaining = budget
        for position, document in enumerate(documents):
            share = max(remaining // (len(documents) - position), 8_000)
            text = self.render(document, limit=min(share, DOCUMENT_CHARS), links=False)
            parts.append(text)
            remaining = max(remaining - len(text), 0)
        return "\n\n".join(parts)

    def visuals_of(self, documents: list[Document]) -> list[Visual]:
        """Images published in the given pages."""
        return [self.visuals[item] for document in documents for item in document.visuals]

    def _register(
        self, url: str, title: str, *, depth: int, parent: str = "", section: str = ""
    ) -> Optional[str]:
        try:
            normalized = normalize_documentation_url(url)
        except ValueError:
            return None
        if (urlsplit(normalized).hostname or "") not in (
            ALLOWED_FETCH_DOMAINS | DOCUMENTATION_REDIRECT_DOMAINS
        ):
            return None
        known = self._ids.get(normalized)
        if known is not None:
            return known
        document_id = f"D{len(self.documents) + 1}"
        self._ids[normalized] = document_id
        self.documents[document_id] = Document(
            id=document_id,
            url=normalized,
            title=" ".join(title.split())[:160] or normalized,
            depth=depth,
            parent=parent,
            section=section[:80],
        )
        return document_id

    async def _fetch_all(self, ids: list[str]) -> None:
        """Fetch pages in parallel; pages still loading at the deadline are skipped."""
        tasks = []
        for document_id in ids:
            if self.documents[self.resolve(document_id)].content:
                continue
            task = self._fetching.get(document_id)
            if task is None:
                task = asyncio.create_task(self._fetch(self.documents[document_id]))
                self._fetching[document_id] = task
            tasks.append(task)
        if not tasks:
            return
        _, pending = await asyncio.wait(tasks, timeout=COLLECT_TIMEOUT_S)
        for task in pending:
            task.cancel()
        for document_id, task in list(self._fetching.items()):
            if task in tasks:
                del self._fetching[document_id]

    async def _fetch(self, document: Document) -> bool:
        async with self._fetch_slots:
            result = await self._service.fetch_documentation_page(document.url)
        page = result["data"]
        if not result["success"] or page is None:
            if document.depth == 0:
                self.gaps.append(f"Linked page could not be read: {document.url}")
            return False

        final_url = page["url"]
        owner = self._ids.setdefault(final_url, document.id)
        if owner != document.id:
            # 리디렉션으로 이미 아는 문서에 도달하면 본문을 두 번 싣지 않는다.
            self._aliases[document.id] = owner
            depth = document.depth
            document = self.documents[owner]
            document.depth = min(document.depth, depth)
            if document.content:
                return True
        document.url = final_url
        document.title = page["title"] or document.title
        document.content = page["content"]
        document.intro = _introduction(page["content"])
        for visual in page["visuals"]:
            visual_id = f"V{len(self.visuals) + 1}"
            self.visuals[visual_id] = Visual(
                id=visual_id,
                url=visual["url"],
                alt=visual["alt"],
                caption=visual["caption"],
                section=visual["section"],
                document=document.id,
            )
            document.visuals.append(visual_id)
        if document.depth < MAX_DEPTH:
            for link in page["links"]:
                link_id = self._register(
                    link["url"],
                    link["text"],
                    depth=document.depth + 1,
                    parent=document.id,
                    section=link["section"],
                )
                if link_id and link_id != document.id and link_id not in document.links:
                    document.links.append(link_id)
        return True
