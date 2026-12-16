"""Publication-fact and retention disclosures, using temporary publisher fixtures."""
from __future__ import annotations

import copy
import html
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


SHARED_SPEC = importlib.util.spec_from_file_location(
    "gem_garden_retention_test_helpers", Path(__file__).with_name("test_build_public_site.py")
)
SHARED = importlib.util.module_from_spec(SHARED_SPEC)
SHARED_SPEC.loader.exec_module(SHARED)
BUILDER = SHARED.BUILDER
HOSTING_POLICY = "https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement"


def retention_fixture():
    config = SHARED.reviewed_fixture()
    config.update({
        "hostingRetentionMode": "provider-managed",
        "hostingRegion": "",
        "hostingLogRetentionDays": None,
        "hostingPolicyUrl": HOSTING_POLICY,
        "hostingDescriptionEn": "The hosting provider controls operational log retention and processing locations under its published privacy policy.",
        "hostingDescriptionAr": "يتحكم مزود الاستضافة في مدة الاحتفاظ بسجلات التشغيل ومواقع المعالجة وفق سياسة الخصوصية المنشورة لديه.",
        "supportRetentionMode": "purpose-limited",
        "supportRetentionDays": None,
        "supportRetentionStatementEn": "Support correspondence is kept only while needed to resolve the request, meet legal obligations, or address a related dispute, then deleted.",
        "supportRetentionStatementAr": "تُحفظ مراسلات الدعم فقط ما دامت مطلوبة لحل الطلب أو الوفاء بالالتزامات القانونية أو معالجة نزاع مرتبط به، ثم تُحذف.",
    })
    return config


class RetentionModeValidationTests(unittest.TestCase):
    def test_omitted_modes_preserve_fixed_day_validation_and_rendering(self):
        explicit = SHARED.reviewed_fixture()
        defaulted = copy.deepcopy(explicit)
        del defaulted["supportRetentionMode"]
        del defaulted["hostingRetentionMode"]
        self.assertEqual([], BUILDER.validate_config(defaulted))
        for language in ("en", "ar"):
            with self.subTest(language=language):
                values = BUILDER.resolved_values(defaulted, language)
                expected = BUILDER.resolved_values(explicit, language)
                self.assertEqual(expected["supportRetention"], values["supportRetention"])
                self.assertEqual(expected["hostingStatement"], values["hostingStatement"])

    def test_fixed_days_still_require_a_region_and_bounded_integer_periods(self):
        for field, invalid in (
            ("hostingRegion", ""), ("supportRetentionDays", None), ("hostingLogRetentionDays", None),
            ("supportRetentionDays", -1), ("hostingLogRetentionDays", 3651),
            ("supportRetentionDays", True), ("hostingLogRetentionDays", "7"),
        ):
            with self.subTest(field=field, value=invalid):
                config = SHARED.reviewed_fixture()
                config[field] = invalid
                self.assertTrue(any(field in error for error in BUILDER.validate_config(config)))
        for days in (0, 3650):
            with self.subTest(valid_days=days):
                config = SHARED.reviewed_fixture()
                config["supportRetentionDays"] = days
                config["hostingLogRetentionDays"] = days
                self.assertEqual([], BUILDER.validate_config(config))

    def test_unknown_or_crossed_retention_modes_block_release(self):
        for field, values in (
            ("hostingRetentionMode", (None, "", "unknown", "purpose-limited")),
            ("supportRetentionMode", (None, "", "unknown", "provider-managed")),
        ):
            for value in values:
                with self.subTest(field=field, value=value):
                    config = SHARED.reviewed_fixture()
                    config[field] = value
                    self.assertTrue(any(field in error for error in BUILDER.validate_config(config)))

    def test_provider_managed_hosting_accepts_no_region_or_invented_period(self):
        config = retention_fixture()
        self.assertIsNone(config["hostingLogRetentionDays"])
        self.assertEqual([], BUILDER.validate_config(config))
        del config["hostingRegion"]
        self.assertEqual([], BUILDER.validate_config(config))

    def test_provider_managed_hosting_requires_public_https_policy_and_verified_hosting(self):
        for value in ("", "http://hosting-fixture.org/privacy", "https://127.0.0.1/privacy", "https://provider.invalid/privacy", "https://user:pass@hosting-fixture.org/privacy"):
            with self.subTest(policy_url=value):
                config = retention_fixture()
                config["hostingPolicyUrl"] = value
                self.assertTrue(any("hostingPolicyUrl" in error for error in BUILDER.validate_config(config)))
        config = retention_fixture()
        config["verified"]["hosting"] = False
        self.assertTrue(any("verified.hosting" in error for error in BUILDER.validate_config(config)))

    def test_provider_managed_hosting_requires_both_descriptions_and_null_days(self):
        for field in ("hostingDescriptionEn", "hostingDescriptionAr"):
            with self.subTest(field=field):
                config = retention_fixture()
                config[field] = ""
                self.assertTrue(any(field in error for error in BUILDER.validate_config(config)))
        for value in (0, 7, True, "provider-managed"):
            with self.subTest(days=value):
                config = retention_fixture()
                config["hostingLogRetentionDays"] = value
                self.assertTrue(any("hostingLogRetentionDays" in error for error in BUILDER.validate_config(config)))

    def test_purpose_limited_support_requires_bilingual_nonplaceholder_criteria(self):
        self.assertEqual([], BUILDER.validate_config(retention_fixture()))
        for field in ("supportRetentionStatementEn", "supportRetentionStatementAr"):
            for value in ("", "TODO", "[insert retention criteria]"):
                with self.subTest(field=field, value=value):
                    config = retention_fixture()
                    config[field] = value
                    self.assertTrue(any(field in error for error in BUILDER.validate_config(config)))

    def test_purpose_limited_support_requires_null_days_and_verified_privacy_facts(self):
        for value in (0, 30, True, "purpose-limited"):
            with self.subTest(days=value):
                config = retention_fixture()
                config["supportRetentionDays"] = value
                self.assertTrue(any("supportRetentionDays" in error for error in BUILDER.validate_config(config)))
        config = retention_fixture()
        config["verified"]["privacyTerms"] = False
        self.assertTrue(any("verified.privacyTerms" in error for error in BUILDER.validate_config(config)))

    def test_unverified_retention_facts_are_not_presented_as_verified_statements(self):
        config = retention_fixture()
        config["verified"]["hosting"] = False
        config["verified"]["privacyTerms"] = False
        for language, suffix in (("en", "En"), ("ar", "Ar")):
            with self.subTest(language=language):
                values = BUILDER.resolved_values(config, language)
                self.assertNotIn(config["hostingDescription" + suffix], values["hostingStatement"])
                self.assertNotIn(config["supportRetentionStatement" + suffix], values["supportRetention"])

    def test_publisher_review_gate_describes_facts_without_certifying_legal_approval(self):
        config = retention_fixture()
        config["reviewed"] = False
        errors = [error for error in BUILDER.validate_config(config) if error.startswith("reviewed ")]
        self.assertEqual(1, len(errors))
        self.assertIn("release-facts review", errors[0])
        self.assertIn("does not certify legal approval", errors[0])

    def test_all_ages_requires_child_safeguards_and_preserves_disabled_online_services(self):
        config = retention_fixture()
        config["minimumAge"] = 0
        config["childrenAudience"] = True
        config["audienceStatementEn"] = "This test release is intended for players of all ages, including children."
        config["audienceStatementAr"] = "هذا الإصدار التجريبي مخصص للاعبين من جميع الأعمار، بما في ذلك الأطفال."
        self.assertEqual({name: False for name in SHARED.SERVICE_NAMES}, config["services"])
        self.assertEqual([], BUILDER.validate_config(config))
        config["verified"]["childrenSafeguards"] = False
        self.assertTrue(any("childrenSafeguards" in error for error in BUILDER.validate_config(config)))

    def test_current_publisher_is_13_plus_with_only_rewarded_ads(self):
        config = SHARED.read_json(SHARED.SITE / "publisher.json")
        self.assertEqual("offline-ads", config["releaseProfile"])
        self.assertEqual(13, config["minimumAge"])
        self.assertIs(False, config["childrenAudience"])
        self.assertEqual({name: name == "rewardedAds" for name in SHARED.SERVICE_NAMES}, config["services"])
        self.assertEqual([], BUILDER.validate_config(config))


class RetentionModeRenderingTests(unittest.TestCase):
    def test_both_languages_render_actual_criteria_without_nulls_or_fabricated_periods(self):
        config = retention_fixture()
        for language, suffix in (("en", "En"), ("ar", "Ar")):
            with self.subTest(language=language):
                values = BUILDER.resolved_values(config, language)
                hosting = values["hostingStatement"]
                support = values["supportRetention"]
                self.assertIn(config["hostingDescription" + suffix], hosting)
                self.assertEqual(config["supportRetentionStatement" + suffix], support)
                for text in (hosting, support):
                    self.assertNotRegex(text, r"\b(?:None|null)\b")
                    self.assertNotRegex(text, r"\b[0-9]+\b")
                    self.assertNotIn("seven days", text)
                    self.assertNotIn("30 days", text)
                    self.assertNotIn("7 يوماً", text)

    def test_release_site_and_offline_documents_keep_the_same_bilingual_retention_disclosures(self):
        config = retention_fixture()
        with tempfile.TemporaryDirectory(prefix="gem-garden-retention-release-") as temporary:
            root = Path(temporary)
            config_path = SHARED.write_config_fixture(root, config)
            output = root / "site"
            generated = root / "generated"
            with SHARED.offline_runtime_root(root / "runtime"):
                report = BUILDER.build_site(config_path, output, generated, release=True)
            self.assertFalse(report["isDraft"])
            self.assertEqual([], report["releaseBlockers"])
            bundle = SHARED.read_json(generated / "legal-documents.json")
            self.assertEqual(bundle, SHARED.read_json(output / "legal-documents.json"))
            for language, suffix in (("en", "En"), ("ar", "Ar")):
                with self.subTest(language=language):
                    privacy = next(doc for doc in bundle["documents"] if doc["id"] == "privacy" and doc["language"] == language)
                    text = json.dumps(privacy, ensure_ascii=False)
                    self.assertIn(config["hostingDescription" + suffix], text)
                    self.assertIn(config["supportRetentionStatement" + suffix], text)
                    self.assertNotRegex(text, r"\b(?:None|null)\b")
                    rendered = SHARED.page_path(output, language, "privacy").read_text(encoding="utf-8")
                    self.assertIn(html.escape(config["hostingDescription" + suffix], quote=True), rendered)
                    self.assertIn(html.escape(config["supportRetentionStatement" + suffix], quote=True), rendered)
                    self.assertTrue(SHARED.ParsedPage(rendered).find("a", href=HOSTING_POLICY))

    def test_configured_hosting_policy_is_linked_even_when_not_in_the_standard_references(self):
        config = retention_fixture()
        config["hostingPolicyUrl"] = "https://hosting-fixture.org/privacy"
        self.assertEqual([], BUILDER.validate_config(config))
        resolved = BUILDER.resolve_content(BUILDER.load_content(), config)
        for language in ("en", "ar"):
            with self.subTest(language=language):
                rendered = BUILDER.render_page(resolved, config, language, "privacy", False)
                links = SHARED.ParsedPage(rendered).find("a", href=config["hostingPolicyUrl"])
                self.assertEqual(1, len(links))
                self.assertIn("noreferrer", links[0]["rel"].split())
                self.assertIn("noopener", links[0]["rel"].split())


class GoverningLawModeTests(unittest.TestCase):
    def test_omitted_mode_keeps_the_specified_jurisdiction_requirements(self):
        config = SHARED.reviewed_fixture()
        del config["jurisdictionMode"]
        self.assertEqual([], BUILDER.validate_config(config))
        config["jurisdiction"] = ""
        self.assertTrue(any("jurisdiction is required" in error for error in BUILDER.validate_config(config)))
        config["jurisdiction"] = "Test jurisdiction"
        config["verified"]["jurisdiction"] = False
        self.assertTrue(any("verified.jurisdiction" in error for error in BUILDER.validate_config(config)))

    def test_neutral_mode_accepts_no_named_jurisdiction_or_jurisdiction_verification(self):
        config = retention_fixture()
        config["jurisdictionMode"] = "applicable-law"
        config["jurisdiction"] = ""
        config["verified"]["jurisdiction"] = False
        self.assertEqual([], BUILDER.validate_config(config))
        for invalid in (None, "", "unknown", "neutral"):
            with self.subTest(invalid_mode=invalid):
                changed = copy.deepcopy(config)
                changed["jurisdictionMode"] = invalid
                self.assertTrue(any("jurisdictionMode" in error for error in BUILDER.validate_config(changed)))
        config["jurisdiction"] = "Test jurisdiction"
        self.assertTrue(any("jurisdiction must be empty" in error for error in BUILDER.validate_config(config)))

    def test_neutral_clause_resolves_in_both_languages_without_selecting_a_country_or_court(self):
        config = retention_fixture()
        config["jurisdictionMode"] = "applicable-law"
        config["jurisdiction"] = ""
        config["verified"]["jurisdiction"] = False
        resolved = BUILDER.resolve_content(BUILDER.load_content(), config)
        for language, required in (
            ("en", ("mandatory consumer and privacy protections", "do not select a particular country's law or an exclusive court")),
            ("ar", ("حماية إلزامية للمستهلك والخصوصية", "ولا تختار هذه الشروط دولة بعينها أو محكمة حصرية")),
        ):
            with self.subTest(language=language):
                clause = BUILDER.resolved_values(config, language)["governingLaw"]
                for phrase in required:
                    self.assertIn(phrase, clause)
                self.assertNotIn("Test jurisdiction", clause)
                self.assertNotIn("pending verification", clause)
                self.assertNotRegex(clause, r"\b(?:None|null)\b")
                terms = json.dumps(resolved["locales"][language]["pages"]["terms"], ensure_ascii=False)
                self.assertIn(clause, terms)
                self.assertNotIn("{{", terms)

    def test_static_build_includes_nojekyll_for_github_pages(self):
        with tempfile.TemporaryDirectory(prefix="gem-garden-nojekyll-") as temporary:
            root = Path(temporary)
            config = SHARED.write_config_fixture(root, SHARED.unverified_fixture())
            output = root / "site"
            BUILDER.build_site(config, output, root / "generated")
            marker = output / ".nojekyll"
            self.assertTrue(marker.is_file())
            self.assertEqual(b"", marker.read_bytes())


if __name__ == "__main__":
    unittest.main()
