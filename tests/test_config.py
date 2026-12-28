"""Tests for configuration management in src/config.py."""

import json
import os

import pytest

from src.config import Settings, Subscriber


class TestFoundrySettings:
    """The project endpoint is the only required Foundry setting."""

    @staticmethod
    def _settings(**overrides) -> Settings:
        return Settings(_env_file=None, azure_tenant_id="tenant", **overrides)

    def test_only_the_project_endpoint_is_needed(self):
        endpoint = "https://r.services.ai.azure.com/api/projects/p"
        assert self._settings(foundry_project_endpoint=endpoint).use_foundry
        assert not self._settings(foundry_project_endpoint=" ").use_foundry

    def test_a_blank_model_deployment_means_the_default(self):
        assert self._settings(foundry_model_deployment=" ").foundry_model_deployment == "gpt-6-luna"
        named = self._settings(foundry_model_deployment=" luna-msp ")
        assert named.foundry_model_deployment == "luna-msp"


class TestSubscriberModel:
    """Test Subscriber pydantic model."""

    def test_subscriber_defaults(self):
        sub = Subscriber(email="test@co.com", name="Test User")
        assert sub.role == ""
        assert sub.language == "ko"

    def test_subscriber_all_fields(self):
        sub = Subscriber(
            email="admin@co.com",
            name="Alice",
            role="Azure Infra Management",
            language="en",
        )
        assert sub.email == "admin@co.com"
        assert sub.language == "en"


class TestSettingsSubscribers:
    """Test subscribers JSON parsing."""

    def _make_settings_with_subscribers(self, subscribers_json):
        """Create a minimal Settings instance for subscriber testing."""
        old_env = os.environ.copy()
        try:
            os.environ["AZURE_TENANT_ID"] = "test-tenant-id"
            if subscribers_json is not None:
                os.environ["SUBSCRIBERS"] = subscribers_json
            else:
                os.environ.pop("SUBSCRIBERS", None)
            # Clear lru_cache to get fresh settings
            from src.config import Settings, get_settings

            get_settings.cache_clear()
            # Bypass .env file loading by passing env values directly
            return Settings(
                azure_tenant_id="test-tenant-id",
                subscribers=subscribers_json,
                _env_file=None,  # type: ignore[call-arg]
            )
        finally:
            os.environ.clear()
            os.environ.update(old_env)
            from src.config import get_settings

            get_settings.cache_clear()

    def test_parse_valid_subscribers_json(self):
        """Valid JSON array is parsed into Subscriber list."""
        settings = self._make_settings_with_subscribers(
            json.dumps(
                [
                    {"email": "a@co.com", "name": "Alice", "role": "Infra", "language": "ko"},
                    {"email": "b@co.com", "name": "Bob"},
                ]
            )
        )
        subs = settings.get_subscribers()
        assert len(subs) == 2
        assert subs[0].name == "Alice"
        assert subs[1].language == "ko"  # default

    def test_parse_empty_subscribers(self):
        """None or empty string returns empty list."""
        settings = self._make_settings_with_subscribers(None)
        assert settings.get_subscribers() == []

    def test_parse_invalid_json(self):
        """Invalid JSON returns empty list without crashing."""
        settings = self._make_settings_with_subscribers("not json")
        assert settings.get_subscribers() == []

    def test_parse_non_array_json(self):
        """Non-array JSON returns empty list."""
        settings = self._make_settings_with_subscribers('{"email": "test@co.com"}')
        assert settings.get_subscribers() == []

    def test_duplicate_email_deduplication(self):
        """Duplicate emails are deduplicated — last entry wins."""
        settings = self._make_settings_with_subscribers(
            json.dumps(
                [
                    {"email": "same@co.com", "name": "Alice", "role": "Infra", "language": "ko"},
                    {"email": "same@co.com", "name": "Alice-EN", "role": "Infra", "language": "en"},
                    {"email": "other@co.com", "name": "Bob"},
                ]
            )
        )
        subs = settings.get_subscribers()
        assert len(subs) == 2, "Duplicate email 'same@co.com' must be deduplicated to 1 entry"
        # Last entry wins
        same_sub = next(s for s in subs if s.email == "same@co.com")
        assert same_sub.name == "Alice-EN"
        assert same_sub.language == "en"

    def test_unique_emails_preserved(self):
        """Unique emails are all preserved."""
        settings = self._make_settings_with_subscribers(
            json.dumps(
                [
                    {"email": "a@co.com", "name": "A", "language": "ko"},
                    {"email": "b@co.com", "name": "B", "language": "en"},
                    {"email": "c@co.com", "name": "C", "language": "ja"},
                ]
            )
        )
        subs = settings.get_subscribers()
        assert len(subs) == 3
