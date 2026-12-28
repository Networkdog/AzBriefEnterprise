"""Tests for the language registry and its dependent loaders."""

import pytest

from src.agent.instructions import language_rules
from src.config import Subscriber
from src.email.digest import DigestItem, build_digest
from src.i18n import (
    DEFAULT_LANGUAGE,
    LanguageSpec,
    fallback_chain,
    get_language,
    is_supported,
    normalize_language,
    register_language,
    supported_language_codes,
)
from src.i18n.labels import get_labels, label_keys, missing_label_keys

CURATED = ("ko", "en", "ja")


class TestNormalization:
    def test_regional_tag_collapses_to_base(self):
        assert normalize_language("ko-KR") == "ko"
        assert normalize_language("ko_KR") == "ko"
        assert normalize_language("EN") == "en"

    def test_empty_falls_back_to_default(self):
        assert normalize_language("") == DEFAULT_LANGUAGE
        assert normalize_language("   ") == DEFAULT_LANGUAGE

    def test_unknown_code_is_preserved(self):
        assert normalize_language("fr-FR") == "fr"


class TestRegistry:
    def test_curated_languages_are_registered(self):
        assert set(CURATED) <= set(supported_language_codes())

    def test_unknown_code_synthesizes_a_spec(self):
        spec = get_language("fr")
        assert spec.code == "fr"
        assert spec.registered is False
        assert spec.fallback == DEFAULT_LANGUAGE
        assert is_supported("fr") is False

    def test_iso_name_is_used_for_unregistered_code(self):
        assert get_language("vi").english_name == "Vietnamese"

    def test_default_language_is_the_chain_root(self):
        assert get_language(DEFAULT_LANGUAGE).fallback is None
        assert fallback_chain(DEFAULT_LANGUAGE) == (DEFAULT_LANGUAGE,)

    def test_chain_always_terminates_at_default(self):
        for code in (*CURATED, "fr", "zz"):
            assert fallback_chain(code)[-1] == DEFAULT_LANGUAGE

    def test_lang_attr_defaults_to_code(self):
        assert get_language("ja").lang_attr == "ja"


class TestLabels:
    def test_curated_languages_translate_every_key(self):
        for code in CURATED:
            assert missing_label_keys(code) == frozenset(), f"{code} has untranslated labels"

    def test_unknown_language_gets_a_complete_bundle(self):
        labels = get_labels("fr")
        assert set(labels) == set(label_keys())
        assert labels["section_actions"] == get_labels(DEFAULT_LANGUAGE)["section_actions"]

    def test_regional_tag_resolves_to_base_bundle(self):
        assert get_labels("ja-JP") == get_labels("ja")


class TestWritingRules:
    def test_curated_languages_have_their_own_rules(self):
        rules = {code: language_rules(code) for code in CURATED}
        assert len(set(rules.values())) == len(CURATED)
        assert "합쇼체" in rules["ko"]

    def test_an_unregistered_language_gets_general_rules_under_its_name(self):
        assert "Write natural French as a native senior engineer would." in language_rules("fr")


class TestRuntimeRegistration:
    def test_registering_a_language_invalidates_caches(self):
        code = "xq"
        assert not is_supported(code)
        assert get_labels(code)
        try:
            register_language(LanguageSpec(code=code, english_name="Testish", native_name="T"))
            assert is_supported(code)
            assert "Testish" in language_rules(code)
        finally:
            from src.i18n import _REGISTRY

            _REGISTRY.pop(code, None)
            register_language(get_language(DEFAULT_LANGUAGE))


class TestRendersWithNewLanguage:
    """A language nobody has translated yet must still render, not crash."""

    def test_a_digest_renders_in_an_unregistered_language(self, factory):
        report = factory.report(language="fr", headline="TLS 1.0 n'est plus accepté")
        message = build_digest([DigestItem(factory.update(), report)], language="fr")
        assert 'lang="fr"' in message.html
        assert "TLS 1.0 n&#x27;est plus accepté" in message.html

    def test_html_lang_attribute_uses_the_registry(self):
        assert get_language("ja-JP").lang_attr == "ja"
        assert get_language("fr").lang_attr == "fr"


class TestConfigValidation:
    def test_report_language_accepts_registered_codes(self):
        from src.config import Settings

        for code in CURATED:
            assert Settings(azure_tenant_id="t", report_language=code).report_language == code

    def test_report_language_normalizes_regional_tags(self):
        from src.config import Settings

        assert Settings(azure_tenant_id="t", report_language="ko-KR").report_language == "ko"

    def test_report_language_rejects_unregistered_codes(self):
        from src.config import Settings

        with pytest.raises(ValueError, match="report_language must be one of"):
            Settings(azure_tenant_id="t", report_language="fr")

    def test_subscriber_language_normalizes_without_rejecting(self):
        assert Subscriber(email="a@b.c", name="A", language="ja-JP").language == "ja"
        assert Subscriber(email="a@b.c", name="A", language="fr").language == "fr"
