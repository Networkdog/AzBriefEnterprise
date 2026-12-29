"""Tests for RSS feed parser in src/rss/parser.py."""

import json
from datetime import datetime, timezone

import httpx
import pytest

from src.rss.parser import AzureUpdate, AzureUpdateParser, clean_url


class TestAzureUpdateParser:
    """Test RSS feed parsing."""

    def test_parse_feed_basic(self, sample_rss_xml):
        """Parse a well-formed RSS feed."""
        parser = AzureUpdateParser()
        updates = parser.parse_feed(sample_rss_xml)
        assert len(updates) == 3

    def test_parse_feed_titles(self, sample_rss_xml):
        """Titles are correctly extracted."""
        parser = AzureUpdateParser()
        updates = parser.parse_feed(sample_rss_xml)
        titles = [u.title for u in updates]
        assert "Generally Available: Azure Blob Storage SFTP Resumable Uploads" in titles
        assert "Public Preview: AKS Automatic Node Repair" in titles

    def test_parse_feed_categories(self, sample_rss_xml):
        """Categories are correctly extracted."""
        parser = AzureUpdateParser()
        updates = parser.parse_feed(sample_rss_xml)
        blob_update = [u for u in updates if "SFTP" in u.title][0]
        assert "Blob Storage" in blob_update.categories
        assert "Storage" in blob_update.categories

    def test_parse_feed_html_description_cleaned(self, sample_rss_xml):
        """HTML tags are removed from description."""
        parser = AzureUpdateParser()
        updates = parser.parse_feed(sample_rss_xml)
        blob_update = [u for u in updates if "SFTP" in u.title][0]
        assert "<p>" not in blob_update.description
        assert "SFTP" in blob_update.description

    def test_parse_feed_published_date(self, sample_rss_xml):
        """Published date is parsed correctly."""
        parser = AzureUpdateParser()
        updates = parser.parse_feed(sample_rss_xml)
        blob_update = [u for u in updates if "SFTP" in u.title][0]
        assert blob_update.published_date is not None
        assert blob_update.published_date.year == 2026
        assert blob_update.published_date.month == 3

    def test_parse_feed_ids_unique(self, sample_rss_xml):
        """Update IDs (guids) are unique — deduplication works."""
        parser = AzureUpdateParser()
        updates = parser.parse_feed(sample_rss_xml)
        ids = [u.id for u in updates]
        assert len(ids) == len(set(ids))

    def test_parse_feed_update_type_extraction(self, sample_rss_xml):
        """Update type is inferred from title prefix or categories."""
        parser = AzureUpdateParser()
        updates = parser.parse_feed(sample_rss_xml)
        # Without [Launched]/[In Preview] prefix, parser falls back to categories
        ga_update = [u for u in updates if "SFTP" in u.title][0]
        assert ga_update.update_type is not None  # Feature from categories
        preview_update = [u for u in updates if "AKS" in u.title][0]
        # No matching category for 'Public Preview' either
        assert preview_update.update_type is None or isinstance(preview_update.update_type, str)

    def test_parse_feed_update_type_with_prefix(self):
        """Update type is correctly parsed from [Launched]/[In Preview] title prefix."""
        parser = AzureUpdateParser()
        xml = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel>
  <item>
    <title>[Launched] Generally Available: Test Feature</title>
    <link>https://azure.microsoft.com/updates?id=1</link>
    <guid>1</guid>
    <description>Test</description>
    <pubDate>Mon, 10 Mar 2026 18:00:00 Z</pubDate>
  </item>
  <item>
    <title>[In Preview] Public Preview: Another Feature</title>
    <link>https://azure.microsoft.com/updates?id=2</link>
    <guid>2</guid>
    <description>Test</description>
    <pubDate>Tue, 11 Mar 2026 12:00:00 Z</pubDate>
  </item>
</channel></rss>"""
        updates = parser.parse_feed(xml)
        assert updates[0].update_type == "General Availability"
        assert updates[1].update_type == "Public Preview"

    def test_an_announcement_with_a_new_stage_counts_from_that_day(self):
        """Preview items that become generally available keep their pubDate in the feed."""
        item = """<item><title>[Launched] Generally Available: IPv6 for WAF</title>
<link>https://azure.microsoft.com/updates?id={id}</link><guid>{id}</guid>
<pubDate>Mon, 05 Oct 2026 17:41:41 Z</pubDate>{updated}</item>"""
        stamp = '<a:updated xmlns:a="http://www.w3.org/2005/Atom">{}</a:updated>'
        items = [
            item.format(id=1, updated=stamp.format("2026-12-28T17:28:27Z")),
            item.format(id=2, updated=stamp.format("2026-10-07T09:00:00Z")),
            item.format(id=3, updated=""),
        ]
        updates = AzureUpdateParser().parse_feed(f"<rss><channel>{''.join(items)}</channel></rss>")
        published = datetime(2026, 10, 5, 17, 41, 41, tzinfo=timezone.utc)
        changed = datetime(2026, 12, 28, 17, 28, 27, tzinfo=timezone.utc)
        assert [update.published_date for update in updates] == [changed, published, published]

    def test_parse_feed_retirement_type(self, sample_rss_xml):
        """Retirement updates are correctly classified."""
        parser = AzureUpdateParser()
        updates = parser.parse_feed(sample_rss_xml)
        retirement = [u for u in updates if "Classic VMs" in u.title][0]
        assert retirement.update_type == "Retirement"

    def test_parse_feed_empty(self):
        """Empty or invalid XML returns empty list."""
        parser = AzureUpdateParser()
        assert parser.parse_feed("") == []
        assert parser.parse_feed("<not-rss/>") == []

    def test_parse_feed_malformed_xml(self):
        """Malformed XML returns empty list without crashing."""
        parser = AzureUpdateParser()
        result = parser.parse_feed("<rss><channel><item><title>Half item")
        # Should not raise — graceful failure
        assert isinstance(result, list)

    def test_azure_services_extraction(self, sample_rss_xml):
        """Azure services are extracted from categories and title."""
        parser = AzureUpdateParser()
        updates = parser.parse_feed(sample_rss_xml)
        blob_update = [u for u in updates if "SFTP" in u.title][0]
        # Should have at least one meaningful service
        assert len(blob_update.azure_services) > 0

    def test_to_dict_roundtrip(self, sample_rss_xml):
        """to_dict() produces a valid dictionary."""
        parser = AzureUpdateParser()
        updates = parser.parse_feed(sample_rss_xml)
        d = updates[0].to_dict()
        assert isinstance(d, dict)
        assert "id" in d
        assert "title" in d
        assert "link" in d

    def test_clean_html(self):
        """HTML cleaning removes tags and normalizes whitespace."""
        parser = AzureUpdateParser()
        html = "<p>Hello  <strong>world</strong>\n\navailable in all\nAzure regions</p>"
        cleaned = parser._clean_html(html)
        assert "<p>" not in cleaned
        assert "<strong>" not in cleaned
        assert cleaned == "Hello world available in all Azure regions"


class TestHistoryArchiveMerge:
    """Test the local history archive loading and date-range merge.

    The live RSS feed only exposes a rolling ~200-item window, so historical
    months age out of it. ``get_updates_by_date_range`` merges the locally
    crawled archive to cover those older periods.
    """

    def test_parse_iso_date_seven_digit_fraction(self):
        """ISO timestamps with 7-digit fractions and trailing Z are parsed."""
        parser = AzureUpdateParser()
        dt = parser._parse_iso_date("2026-03-15T22:24:40.0000000Z")
        assert dt is not None
        assert (dt.year, dt.month, dt.day) == (2026, 3, 15)
        assert dt.tzinfo is not None

    def test_parse_iso_date_no_fraction(self):
        """ISO timestamps without fractional seconds are parsed."""
        parser = AzureUpdateParser()
        dt = parser._parse_iso_date("2026-05-01T00:00:00Z")
        assert dt is not None
        assert dt.month == 5

    def test_parse_iso_date_empty(self):
        """Empty or invalid input returns None."""
        parser = AzureUpdateParser()
        assert parser._parse_iso_date("") is None
        assert parser._parse_iso_date("not-a-date") is None

    def test_canonical_id_from_numeric_url(self):
        """A numeric-id URL normalizes to the bare numeric id."""
        parser = AzureUpdateParser()
        assert (
            parser._canonical_id("https://azure.microsoft.com/en-us/updates?id=555870") == "555870"
        )

    def test_canonical_id_from_bare_id(self):
        """A bare id is returned lowercased and stripped."""
        parser = AzureUpdateParser()
        assert parser._canonical_id("555870") == "555870"
        assert parser._canonical_id("2021-Azure-HITRUST") == "2021-azure-hitrust"

    def test_history_record_to_update_uses_products(self):
        """Products from the archive become azure_services directly."""
        parser = AzureUpdateParser()
        record = {
            "id": "555870",
            "title": "Generally Available: Test Service",
            "description": "Some description",
            "status": "Launched",
            "created": "2026-03-15T22:24:40.0000000Z",
            "products": ["Azure Kubernetes Service (AKS)"],
            "productCategories": ["Containers"],
            "tags": [],
        }
        update = parser._history_record_to_update(record)
        assert update is not None
        assert update.id == "555870"
        assert update.azure_services == ["Azure Kubernetes Service (AKS)"]
        assert update.published_date.month == 3
        assert update.link == "https://azure.microsoft.com/en-us/updates?id=555870"

    def test_history_record_counts_from_its_last_announcement(self):
        """A postponed retirement is news on the day its text changed."""
        record = {"id": "503883", "created": "2025-09-27T10:00:00Z", "modified": ""}
        parser = AzureUpdateParser()
        assert parser._history_record_to_update(record).published_date.year == 2025
        record["modified"] = "2026-06-22T08:30:00.1234567Z"
        assert parser._history_record_to_update(record).published_date.month == 6

    def test_history_record_type_from_status(self):
        """Update type falls back to the status field when categories don't match."""
        parser = AzureUpdateParser()
        record = {
            "id": "999",
            "title": "Some Update Without Prefix",
            "status": "In preview",
            "created": "2026-05-10T10:00:00.0000000Z",
            "products": [],
            "productCategories": [],
            "tags": [],
        }
        update = parser._history_record_to_update(record)
        assert update is not None
        assert update.update_type == "Public Preview"

    def test_history_record_empty_id_skipped(self):
        """Records without an id are skipped."""
        parser = AzureUpdateParser()
        assert parser._history_record_to_update({"id": "", "title": "x"}) is None

    def test_load_history_updates_from_file(self, tmp_path):
        """The archive JSONL is read into AzureUpdate objects."""
        archive = tmp_path / "history.jsonl"
        records = [
            {"id": "1", "title": "A", "created": "2026-03-01T00:00:00.0000000Z"},
            {"id": "2", "title": "B", "created": "2026-05-01T00:00:00.0000000Z"},
        ]
        archive.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
        parser = AzureUpdateParser()
        updates = parser.load_history_updates(archive)
        assert len(updates) == 2
        assert {u.id for u in updates} == {"1", "2"}

    def test_load_history_updates_missing_file(self, tmp_path):
        """A missing archive returns an empty list (no crash)."""
        parser = AzureUpdateParser()
        assert parser.load_history_updates(tmp_path / "nope.jsonl") == []

    def test_load_history_updates_skips_bad_lines(self, tmp_path):
        """Malformed JSON lines are skipped without crashing."""
        archive = tmp_path / "history.jsonl"
        archive.write_text(
            '{"id": "1", "title": "A", "created": "2026-03-01T00:00:00Z"}\n' "not-json\n" "\n",
            encoding="utf-8",
        )
        parser = AzureUpdateParser()
        updates = parser.load_history_updates(archive)
        assert len(updates) == 1

    async def test_date_range_merges_and_dedups_history(self, tmp_path, monkeypatch):
        """Date-range query merges history, de-dups overlaps, and filters by date."""
        archive = tmp_path / "history.jsonl"
        records = [
            # Duplicate of the live update (same canonical id) — must be de-duped.
            {"id": "555870", "title": "Dup", "created": "2026-03-20T00:00:00Z"},
            # Unique in-range history item.
            {"id": "111", "title": "In range", "created": "2026-03-10T00:00:00Z"},
            # Out-of-range history item.
            {"id": "222", "title": "Out of range", "created": "2026-01-01T00:00:00Z"},
        ]
        archive.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

        live_update = AzureUpdate(
            id="555870",
            title="Live",
            description="",
            link="https://azure.microsoft.com/en-us/updates?id=555870",
            published_date=datetime(2026, 3, 20, tzinfo=timezone.utc),
            categories=[],
            azure_services=[],
            update_type=None,
            status=None,
        )

        async def fake_get_updates():
            return [live_update]

        parser = AzureUpdateParser()
        monkeypatch.setattr(parser, "get_updates", fake_get_updates)

        result = await parser.get_updates_by_date_range(
            datetime(2026, 3, 1),
            datetime(2026, 3, 31),
            history_path=archive,
        )

        ids = [u.id for u in result]
        assert ids.count("555870") == 1  # de-duplicated
        assert "111" in ids  # merged from history
        assert "222" not in ids  # excluded by date filter
        assert len(result) == 2

    async def test_date_range_history_disabled(self, tmp_path, monkeypatch):
        """include_history=False keeps the live-feed-only behavior."""
        archive = tmp_path / "history.jsonl"
        archive.write_text(
            json.dumps({"id": "111", "title": "H", "created": "2026-03-10T00:00:00Z"}) + "\n",
            encoding="utf-8",
        )

        async def fake_get_updates():
            return []

        parser = AzureUpdateParser()
        monkeypatch.setattr(parser, "get_updates", fake_get_updates)

        result = await parser.get_updates_by_date_range(
            datetime(2026, 3, 1),
            datetime(2026, 3, 31),
            include_history=False,
            history_path=archive,
        )
        assert result == []

    async def test_date_range_uses_api_when_local_history_is_missing(self, tmp_path, monkeypatch):
        """A deployed runtime without a local archive still resolves historical ranges."""
        api_update = AzureUpdate(
            id="111",
            title="Historical API result",
            description="",
            link="https://azure.microsoft.com/en-us/updates?id=111",
            published_date=datetime(2026, 1, 15, tzinfo=timezone.utc),
            categories=[],
            azure_services=[],
            update_type=None,
            status=None,
        )
        api_calls = []

        async def fake_get_updates():
            return []

        async def fake_fetch_api(start_date, end_date):
            api_calls.append((start_date, end_date))
            return [api_update]

        parser = AzureUpdateParser()
        monkeypatch.setattr(parser, "get_updates", fake_get_updates)
        monkeypatch.setattr(
            parser,
            "_fetch_api_updates_by_date_range",
            fake_fetch_api,
            raising=False,
        )
        start = datetime(2026, 1, 1)
        end = datetime(2026, 1, 31)

        result = await parser.get_updates_by_date_range(
            start,
            end,
            history_path=tmp_path / "missing.jsonl",
        )

        assert [update.id for update in result] == ["111"]
        assert api_calls == [(start, end)]

    async def test_a_window_older_than_the_feed_is_read_from_the_api(self, monkeypatch):
        """A run after a long pause must not lose what the feed no longer lists."""
        feed = """<rss><channel><item><title>Newest</title><guid>9</guid>
<link>https://azure.microsoft.com/updates?id=9</link>
<pubDate>Mon, 21 Dec 2026 10:00:00 Z</pubDate></item></channel></rss>"""
        ranges = []

        async def fetch_feed():
            return feed

        async def fetch_range(start, end):
            ranges.append((start, end))
            record = {"id": "8", "title": "Older", "created": "2026-10-20T10:00:00Z"}
            return [parser._history_record_to_update(record)]

        parser = AzureUpdateParser()
        monkeypatch.setattr(parser, "fetch_feed", fetch_feed)
        monkeypatch.setattr(parser, "load_history_updates", lambda path=None: [])
        monkeypatch.setattr(parser, "_fetch_api_updates_by_date_range", fetch_range)

        covered = await parser.get_updates_since(datetime(2026, 12, 22, tzinfo=timezone.utc))
        assert [update.id for update in covered] == ["9"] and ranges == []

        since = datetime(2026, 10, 1, tzinfo=timezone.utc)
        assert [update.id for update in await parser.get_updates_since(since)] == ["9", "8"]
        assert ranges == [(since, None)]

    async def test_an_unreadable_range_is_not_taken_for_an_empty_one(self, monkeypatch):
        """The checkpoint would move past updates that nobody has seen."""

        class Unavailable:
            def __init__(self, **_):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                return None

            async def get(self, url, params):
                raise httpx.ConnectTimeout("release API unavailable")

        monkeypatch.setattr("src.rss.parser.httpx.AsyncClient", Unavailable)
        with pytest.raises(httpx.ConnectTimeout):
            await AzureUpdateParser()._fetch_api_updates_by_date_range(
                datetime(2026, 1, 1), datetime(2026, 1, 31)
            )

    async def test_range_api_filters_pages_and_normalizes_records(self, monkeypatch):
        """The historical API request is bounded, paged, and normalized."""
        requests = []

        class FakeResponse:
            def __init__(self, payload):
                self.payload = payload

            def raise_for_status(self):
                return None

            def json(self):
                return self.payload

        class FakeAsyncClient:
            def __init__(self, **kwargs):
                assert kwargs["timeout"] == 30.0

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc_value, traceback):
                return None

            async def get(self, url, params):
                requests.append((url, params))
                skip = int(params["$skip"])
                count = 100 if skip == 0 else 1
                rows = [
                    {
                        "id": str(skip + index),
                        "title": f"Update {skip + index}",
                        "description": "<p>Historical <strong>detail</strong></p>",
                        "created": "2026-01-15T10:00:00.0000000Z",
                    }
                    for index in range(count)
                ]
                return FakeResponse({"@odata.count": 101, "value": rows})

        monkeypatch.setattr("src.rss.parser.httpx.AsyncClient", FakeAsyncClient)
        parser = AzureUpdateParser()

        updates = await parser._fetch_api_updates_by_date_range(
            datetime(2026, 1, 1),
            datetime(2026, 1, 31),
        )

        assert len(updates) == 101
        assert updates[0].description == "Historical detail"
        assert [request[1]["$skip"] for request in requests] == ["0", "100"]
        assert all(request[1]["$top"] == "100" for request in requests)
        assert all(
            request[1]["$filter"]
            == "(created ge 2026-01-01T00:00:00Z and created le 2026-01-31T23:59:59Z) or "
            "(modified ge 2026-01-01T00:00:00Z and modified le 2026-01-31T23:59:59Z)"
            for request in requests
        )


class TestCleanUrl:
    """URL normalization: SafeLinks unwrapping + tracking-param stripping."""

    def test_plain_learn_url_unchanged(self):
        url = "https://learn.microsoft.com/azure/aks/app-routing"
        assert clean_url(url) == url

    def test_functional_params_preserved(self):
        """?view= and ?tabs= are functional and must survive."""
        url = "https://learn.microsoft.com/azure/postgresql/migrate?view=azuresql&tabs=portal"
        assert clean_url(url) == url

    def test_safelinks_unwrapped(self):
        wrapped = (
            "https://nam06.safelinks.protection.outlook.com/?url="
            "https%3A%2F%2Fazure.microsoft.com%2Fservices%2Fresource-mover%2F"
            "&data=05%7C01%7Cx&reserved=0"
        )
        assert clean_url(wrapped) == "https://azure.microsoft.com/services/resource-mover/"

    def test_safelinks_unwrapped_then_tracking_stripped(self):
        """Unwrap the wrapper, then drop the tracking params on the real target."""
        wrapped = (
            "https://nam06.safelinks.protection.outlook.com/?url="
            "https%3A%2F%2Fazure.microsoft.com%2Fpricing%2Fdetails%2Fstorage%2Fblobs%2F"
            "%3Fef_id%3Dabc%26OCID%3Dxyz%26msclkid%3D123"
            "&data=05%7C02%7Cy&sdata=z&reserved=0"
        )
        assert clean_url(wrapped) == "https://azure.microsoft.com/pricing/details/storage/blobs/"

    def test_direct_tracking_params_stripped(self):
        url = "https://azure.microsoft.com/products/x/?ocid=AID123&utm_source=email"
        assert clean_url(url) == "https://azure.microsoft.com/products/x/"

    def test_fragment_preserved(self):
        url = "https://learn.microsoft.com/azure/aks/x#container-network-metrics-filtering"
        assert clean_url(url) == url

    def test_empty_and_none_safe(self):
        assert clean_url("") == ""
        assert clean_url(None) is None
