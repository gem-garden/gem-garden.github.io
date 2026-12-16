"""Behavioral checks for the static site and its shared offline documents.

All builds and synthetic publisher details live in TemporaryDirectory instances.
These tests never prepare assets, sync Unity resources, deploy, or use a network.
Run: python3 -m unittest discover -s PublicSite/tests -v
"""
from __future__ import annotations

import copy
import html
from html.parser import HTMLParser
import importlib.util
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import unquote, urljoin, urlsplit
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "PublicSite"
SPEC = importlib.util.spec_from_file_location("gem_garden_public_site_builder", ROOT / "Tools/build_public_site.py")
BUILDER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BUILDER)

PAGES = ("home", "privacy", "terms", "support", "account-deletion", "credits")
LANGUAGES = ("en", "ar")
SERVICE_NAMES = (
    "unityGamingServices", "gameCenter", "firebase", "analytics", "crashUploads",
    "rewardedAds", "inAppPurchases",
)
OFFICIAL_REFERENCES = {
    "https://www.apple.com/legal/privacy/",
    "https://www.apple.com/legal/internet-services/itunes/dev/stdeula/",
    "https://unity.com/legal/privacy-policy",
    "https://firebase.google.com/support/privacy",
    "https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement",
}


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def unverified_fixture():
    """Explicit draft fixture, independent of the publisher's approved facts."""
    return {
        "schemaVersion": 1,
        "appVersion": "1.7.0",
        "releaseProfile": "offline-default",
        "publisherName": "",
        "supportEmail": "",
        "baseUrl": "",
        "jurisdictionMode": "specified",
        "jurisdiction": "",
        "effectiveDate": "",
        "minimumAge": None,
        "childrenAudience": None,
        "audienceStatementEn": "",
        "audienceStatementAr": "",
        "supportRetentionMode": "fixed-days",
        "supportRetentionDays": None,
        "hostingRetentionMode": "fixed-days",
        "hostingProvider": "",
        "hostingRegion": "",
        "hostingLogRetentionDays": None,
        "hostingDescriptionEn": "",
        "hostingDescriptionAr": "",
        "reviewed": False,
        "verified": {key: False for key in (
            "publisherIdentity", "supportChannel", "domainOwnership", "jurisdiction",
            "audience", "childrenSafeguards", "privacyTerms", "hosting",
        )},
        "services": {name: False for name in SERVICE_NAMES},
        "storeLinks": {"appStore": "", "googlePlay": ""},
    }


def write_config_fixture(directory, config, name="publisher-fixture.json"):
    path = Path(directory) / name
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    return path


def offline_runtime_root(directory):
    """Temporary runtime data for offline-default fixtures: no ads, purchases or online services."""
    data = Path(directory) / "Assets/GemGarden/Resources/Data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "monetization.json").write_text(json.dumps({"rewardedAdsEnabled": False, "purchasesEnabled": False}), encoding="utf-8")
    (data / "leaderboards.json").write_text(json.dumps({"enabled": False, "gameCenterEnabled": False}), encoding="utf-8")
    return patch.object(BUILDER, "ROOT", Path(directory))


def reviewed_fixture():
    """Deliberately synthetic, temporary data; never a claimed real publisher."""
    value = unverified_fixture()
    value.update({
        "publisherName": "Test Publisher",
        "supportEmail": "support@gemgarden-fixture.org",
        "baseUrl": "https://gemgarden-fixture.org",
        "jurisdictionMode": "specified",
        "jurisdiction": "Test jurisdiction",
        "effectiveDate": "2026-10-19",
        "minimumAge": 13,
        "childrenAudience": False,
        "audienceStatementEn": "This test release is intended for players aged 13 and over and is not directed to children.",
        "audienceStatementAr": "هذا الإصدار التجريبي مخصص للاعبين من عمر 13 عاماً فما فوق، وليس موجهاً للأطفال.",
        "supportRetentionMode": "fixed-days",
        "supportRetentionDays": 30,
        "hostingRetentionMode": "fixed-days",
        "hostingProvider": "Test Hosting Provider",
        "hostingRegion": "Test hosting region",
        "hostingLogRetentionDays": 7,
        "hostingDescriptionEn": "Test Hosting Provider serves these pages in the test hosting region and removes request logs after seven days.",
        "hostingDescriptionAr": "يستضيف مزود الاختبار هذه الصفحات في منطقة الاختبار ويحذف سجلات الطلبات بعد سبعة أيام.",
        "reviewed": True,
        "services": {name: False for name in SERVICE_NAMES},
        "storeLinks": {
            "appStore": "https://apps.apple.com/app/id1234567890",
            "googlePlay": "https://play.google.com/store/apps/details?id=org.gemgarden.fixture",
        },
    })
    value["verified"] = {key: True for key in value["verified"]}
    return value


class ParsedPage(HTMLParser):
    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.elements = []
        self.text = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_data(self, data):
        self.text.append(data)

    def find(self, tag=None, **attrs):
        return [values for name, values in self.elements
                if (tag is None or name == tag)
                and all(values.get(key) == value for key, value in attrs.items())]

    @property
    def ids(self):
        return [values["id"] for _, values in self.elements if "id" in values]


def page_path(directory, language, page_id):
    return Path(directory) / language / ("" if page_id == "home" else page_id) / "index.html"


def local_target(site_root, page_file, reference):
    """Resolve the path as a browser does, including root-relative references."""
    page_url = "https://local.invalid/" + page_file.relative_to(site_root).as_posix()
    parsed = urlsplit(urljoin(page_url, reference))
    target = site_root / unquote(parsed.path).lstrip("/")
    if target.is_dir():
        target /= "index.html"
    return target, unquote(parsed.fragment)


class PublisherValidationTests(unittest.TestCase):
    def test_explicit_unverified_fixture_is_blocked_and_has_no_online_services(self):
        config = unverified_fixture()
        self.assertEqual("offline-default", config["releaseProfile"])
        self.assertFalse(config["reviewed"])
        self.assertTrue(all(value is False for value in config["verified"].values()))
        self.assertEqual({name: False for name in SERVICE_NAMES}, config["services"])
        self.assertTrue(BUILDER.validate_config(config))

    def test_reviewed_synthetic_fixture_is_valid(self):
        self.assertEqual([], BUILDER.validate_config(reviewed_fixture()))

    def test_unset_release_fails_before_creating_output_or_generated_artifacts(self):
        with tempfile.TemporaryDirectory(prefix="gem-garden-blocked-") as temporary:
            output = Path(temporary) / "site"
            generated = Path(temporary) / "offline"
            config_path = write_config_fixture(temporary, unverified_fixture())
            with self.assertRaisesRegex(BUILDER.ValidationError, "Release blocked"):
                BUILDER.build_site(config_path, output, generated, release=True)
            self.assertFalse(output.exists())
            self.assertFalse(generated.exists())

    def test_blocked_release_preserves_preexisting_output(self):
        with tempfile.TemporaryDirectory(prefix="gem-garden-blocked-") as temporary:
            output = Path(temporary) / "site"
            output.mkdir()
            sentinel = output / "index.html"
            sentinel.write_text("previous reviewed release", encoding="utf-8")
            config_path = write_config_fixture(temporary, unverified_fixture())
            with self.assertRaises(BUILDER.ValidationError):
                BUILDER.build_site(config_path, output, Path(temporary) / "offline", release=True)
            self.assertEqual("previous reviewed release", sentinel.read_text(encoding="utf-8"))
            self.assertEqual([sentinel], list(output.iterdir()))

    def test_every_online_service_requires_a_new_reviewed_profile(self):
        for service in SERVICE_NAMES:
            for invalid in (True, None, "false", 0):
                with self.subTest(service=service, value=invalid):
                    config = reviewed_fixture()
                    config["services"][service] = invalid
                    self.assertTrue(any(f"services.{service}" in error for error in BUILDER.validate_config(config)))

    def test_each_required_verification_and_final_review_are_release_gates(self):
        for field in ("publisherIdentity", "supportChannel", "domainOwnership", "jurisdiction", "audience", "privacyTerms", "hosting"):
            for invalid in (False, None, "true", 1):
                with self.subTest(field=field, value=invalid):
                    config = reviewed_fixture()
                    config["verified"][field] = invalid
                    self.assertTrue(any(f"verified.{field}" in error for error in BUILDER.validate_config(config)))
        config = reviewed_fixture()
        config["reviewed"] = False
        self.assertTrue(any("reviewed" in error for error in BUILDER.validate_config(config)))

    def test_children_audience_needs_explicit_safeguards(self):
        config = reviewed_fixture()
        config["childrenAudience"] = True
        config["verified"]["childrenSafeguards"] = False
        self.assertTrue(any("childrenSafeguards" in error for error in BUILDER.validate_config(config)))

    def test_malformed_publisher_urls_and_email_are_rejected(self):
        invalid_fields = {
            "baseUrl": ("", "http://gemgarden-fixture.org", "https://localhost", "https://site.invalid", "https://user:pass@gemgarden-fixture.org", "https://gemgarden-fixture.org:444", "https://gemgarden-fixture.org/?tracking=1", "https://gemgarden-fixture.org/#fragment", "https://gemgarden-fixture.org/space here", "javascript:alert(1)"),
            "supportEmail": ("", "support", "support@localhost", "support@example.org", "support@site.invalid", "two addresses@gemgarden-fixture.org", "support@gemgarden-fixture.org\nBcc:other@host.org"),
        }
        for field, values in invalid_fields.items():
            for invalid in values:
                with self.subTest(field=field, value=invalid):
                    config = reviewed_fixture()
                    config[field] = invalid
                    self.assertTrue(any(field in error for error in BUILDER.validate_config(config)))

    def test_store_links_must_be_official_without_credentials_or_alternate_ports(self):
        cases = (
            ("appStore", "https://apps.apple.com.attacker.org/app/id123"),
            ("appStore", "https://attacker.org/app/id123"),
            ("googlePlay", "https://play.google.com.attacker.org/store/apps/details?id=org.gemgarden.fixture"),
            ("googlePlay", "https://user:pass@play.google.com/store/apps/details?id=org.gemgarden.fixture"),
            ("googlePlay", "https://play.google.com:444/store/apps/details?id=org.gemgarden.fixture"),
            ("googlePlay", "https://play.google.com/store/apps/details?id=org.gemgarden.fixture&redirect=https://attacker.org"),
        )
        for field, value in cases:
            with self.subTest(field=field, value=value):
                config = reviewed_fixture()
                config["storeLinks"][field] = value
                self.assertTrue(any(f"storeLinks.{field}" in error for error in BUILDER.validate_config(config)))

    def test_private_ip_reserved_and_placeholder_hosts_are_not_publishable(self):
        hosts = (
            "127.0.0.1", "192.168.1.10", "8.8.8.8", "[::1]", "[2001:4860:4860::8888]",
            "localhost", "garden.localhost", "garden.local", "garden.internal", "garden.home",
            "garden.lan", "garden.invalid", "garden.test", "garden.example", "example.com",
            "example.org", "example.net", "garden.example.com", "garden.example.org", "garden.example.net",
        )
        for host in hosts:
            with self.subTest(host=host):
                config = reviewed_fixture()
                config["baseUrl"] = "https://" + host
                self.assertTrue(any("baseUrl" in error for error in BUILDER.validate_config(config)))
                self.assertFalse(BUILDER.valid_email("support@" + host))

    def test_malformed_host_labels_and_email_dots_are_rejected_but_normal_address_is_valid(self):
        for host in ("bad..org", "-bad.org", "bad-.org"):
            with self.subTest(host=host):
                self.assertFalse(BUILDER.valid_https("https://" + host))
                self.assertFalse(BUILDER.valid_email("support@" + host))
        for local_part in ("a..b", ".a", "a."):
            with self.subTest(local_part=local_part):
                self.assertFalse(BUILDER.valid_email(local_part + "@gemgarden-fixture.org"))
        self.assertTrue(BUILDER.valid_https("https://gemgarden-fixture.org"))
        self.assertTrue(BUILDER.valid_email("support.team+game@gemgarden-fixture.org"))

    def test_missing_and_out_of_range_policy_decisions_block_release(self):
        for field, value in (("minimumAge", None), ("minimumAge", True), ("minimumAge", 19), ("childrenAudience", None), ("supportRetentionDays", -1), ("supportRetentionDays", True), ("hostingLogRetentionDays", 3651), ("effectiveDate", "2026-02-30"), ("publisherName", "TODO"), ("jurisdiction", "[insert jurisdiction]")):
            with self.subTest(field=field, value=value):
                config = reviewed_fixture()
                config[field] = value
                self.assertTrue(any(field in error for error in BUILDER.validate_config(config)))


class ContentValidationTests(unittest.TestCase):
    def setUp(self):
        self.content = read_json(SITE / "content/legal-content.json")

    def test_all_six_documents_have_bilingual_section_and_content_parity(self):
        BUILDER.validate_content(self.content)
        self.assertEqual(set(LANGUAGES), set(self.content["locales"]))
        for language in LANGUAGES:
            self.assertEqual(set(PAGES), set(self.content["locales"][language]["pages"]))
        for page_id in PAGES:
            en = self.content["locales"]["en"]["pages"][page_id]["sections"]
            ar = self.content["locales"]["ar"]["pages"][page_id]["sections"]
            with self.subTest(page=page_id):
                self.assertTrue(en)
                self.assertEqual([(s["id"], len(s["paragraphs"]), len(s["items"])) for s in en], [(s["id"], len(s["paragraphs"]), len(s["items"])) for s in ar])

    def test_missing_translation_page_or_locale_is_rejected(self):
        for remove_locale in (False, True):
            with self.subTest(remove_locale=remove_locale):
                content = copy.deepcopy(self.content)
                if remove_locale:
                    del content["locales"]["ar"]
                else:
                    del content["locales"]["ar"]["pages"]["terms"]
                with self.assertRaises(BUILDER.ValidationError):
                    BUILDER.validate_content(content)

    def test_translation_section_or_paragraph_or_item_drift_is_rejected(self):
        for mutation in ("section", "paragraph", "item", "ui"):
            with self.subTest(mutation=mutation):
                content = copy.deepcopy(self.content)
                page = content["locales"]["ar"]["pages"]["home"]
                if mutation == "section":
                    page["sections"].pop()
                elif mutation == "paragraph":
                    page["sections"][0]["paragraphs"].append("فقرة إضافية")
                elif mutation == "item":
                    page["sections"][0]["items"].append("عنصر إضافي")
                else:
                    del content["locales"]["ar"]["ui"]["brand"]
                with self.assertRaises(BUILDER.ValidationError):
                    BUILDER.validate_content(content)

    def test_unknown_template_tokens_are_rejected(self):
        self.content["locales"]["en"]["pages"]["privacy"]["sections"][0]["paragraphs"][0] += " {{unapprovedContact}}"
        with self.assertRaisesRegex(BUILDER.ValidationError, "Unknown template tokens"):
            BUILDER.validate_content(self.content)

    def test_unsafe_or_duplicate_section_anchors_are_rejected(self):
        for bad_id in ('scope\" onclick=\"alert(1)', "#scope", "../scope", "scope"):
            with self.subTest(section_id=bad_id):
                content = copy.deepcopy(self.content)
                content["locales"]["en"]["pages"]["privacy"]["sections"][1]["id"] = bad_id
                with self.assertRaises(BUILDER.ValidationError):
                    BUILDER.validate_content(content)

    def test_markup_in_document_source_is_rejected(self):
        self.content["locales"]["en"]["pages"]["privacy"]["summary"] = '<script src="https://tracker.invalid/payload.js"></script>'
        with self.assertRaisesRegex(BUILDER.ValidationError, "plain text"):
            BUILDER.validate_content(self.content)

    def test_resolution_is_complete_does_not_mutate_source_and_hides_unverified_identity(self):
        before = copy.deepcopy(self.content)
        unverified = unverified_fixture()
        unverified.update({"publisherName": "Unverified Identity", "supportEmail": "unverified@gemgarden-fixture.org", "baseUrl": "https://unverified.gemgarden-fixture.org"})
        resolved = BUILDER.resolve_content(self.content, unverified)
        raw = json.dumps(resolved, ensure_ascii=False)
        self.assertNotIn("{{", raw)
        self.assertNotIn("Unverified Identity", raw)
        self.assertNotIn("unverified@gemgarden-fixture.org", raw)
        self.assertEqual(before, self.content)

    def test_text_is_escaped_when_it_contains_html_attribute_payloads(self):
        payload = '<svg onload="alert(1)"> & "quoted" <b>text</b>'
        config = reviewed_fixture()
        config["publisherName"] = payload
        self.content["locales"]["en"]["pages"]["privacy"]["summary"] = payload
        self.content["locales"]["en"]["pages"]["privacy"]["sections"][0]["paragraphs"].append(payload)
        resolved = BUILDER.resolve_content(self.content, config)
        rendered = BUILDER.render_page(resolved, config, "en", "privacy", False)
        parsed = ParsedPage(rendered)
        self.assertIn(html.escape(payload, quote=True), rendered)
        self.assertFalse(parsed.find("svg"))
        self.assertFalse(parsed.find("b"))
        self.assertTrue(all(not any(key.startswith("on") for key in attrs) for _, attrs in parsed.elements))
        self.assertIn(payload, "".join(parsed.text))


class BuiltSiteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="gem-garden-site-tests-")
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.root = Path(cls.temporary.name)
        runtime = offline_runtime_root(cls.root / "runtime")
        runtime.start()
        cls.addClassCleanup(runtime.stop)
        cls.content = read_json(SITE / "content/legal-content.json")
        cls.preview_config = unverified_fixture()
        cls.release_config = reviewed_fixture()
        cls.preview_config_path = write_config_fixture(cls.root, cls.preview_config, "unverified-publisher-fixture.json")
        cls.config_path = cls.root / "reviewed-publisher-fixture.json"
        cls.config_path.write_text(json.dumps(cls.release_config, ensure_ascii=False), encoding="utf-8")
        cls.preview = cls.root / "preview"
        cls.preview_generated = cls.root / "preview-generated"
        cls.release = cls.root / "release"
        cls.release_generated = cls.root / "release-generated"
        cls.preview_report = BUILDER.build_site(cls.preview_config_path, cls.preview, cls.preview_generated)
        cls.release_report = BUILDER.build_site(cls.config_path, cls.release, cls.release_generated, release=True)

    def test_preview_has_draft_notices_noindex_and_no_live_contact_or_empty_links(self):
        self.assertTrue(self.preview_report["isDraft"])
        self.assertFalse(self.preview_report["deployed"])
        self.assertTrue(self.preview_report["releaseBlockers"])
        for path in self.preview.rglob("*.html"):
            with self.subTest(page=str(path.relative_to(self.preview))):
                text = path.read_text(encoding="utf-8")
                parsed = ParsedPage(text)
                self.assertTrue("DRAFT" in text or "مسودة" in text)
                self.assertEqual([{"name": "robots", "content": "noindex, nofollow"}], parsed.find("meta", name="robots"))
                self.assertFalse(parsed.find("link", rel="canonical"))
                for attrs in parsed.find("a"):
                    self.assertTrue(attrs.get("href"))
                    self.assertNotEqual("#", attrs["href"])
                    self.assertFalse(attrs["href"].startswith("mailto:"))
        self.assertIn("Disallow: /", (self.preview / "robots.txt").read_text())
        self.assertIn("X-Robots-Tag: noindex, nofollow", (self.preview / "_headers").read_text())
        self.assertFalse((self.preview / "sitemap.xml").exists())

    def test_all_local_links_assets_and_anchors_resolve(self):
        for site_root in (self.preview, self.release):
            html_paths = list(site_root.rglob("*.html"))
            self.assertEqual(14, len(html_paths))
            for path in html_paths:
                parsed = ParsedPage(path.read_text(encoding="utf-8"))
                self.assertEqual(len(parsed.ids), len(set(parsed.ids)), str(path))
                for tag, attrs in parsed.elements:
                    for key in ("href", "src"):
                        if key not in attrs:
                            continue
                        reference = attrs[key]
                        if urlsplit(reference).scheme or urlsplit(reference).netloc:
                            continue
                        with self.subTest(site=site_root.name, page=path.name, reference=reference):
                            target, anchor = local_target(site_root, path, reference)
                            self.assertTrue(target.is_relative_to(site_root))
                            self.assertTrue(target.exists(), str(target))
                            if anchor and target.suffix == ".html":
                                self.assertIn(anchor, ParsedPage(target.read_text(encoding="utf-8")).ids)
            report = BUILDER.audit_site(site_root)
            self.assertEqual(14, report["htmlPages"])
            self.assertGreater(report["checkedReferences"], 200)
            self.assertEqual([], report["errors"])

    def test_arabic_rtl_and_language_switch_preserve_current_document(self):
        for language in LANGUAGES:
            other = "ar" if language == "en" else "en"
            for page_id in PAGES:
                with self.subTest(language=language, page=page_id):
                    path = page_path(self.preview, language, page_id)
                    parsed = ParsedPage(path.read_text(encoding="utf-8"))
                    self.assertEqual([{"lang": language, "dir": "rtl" if language == "ar" else "ltr"}], parsed.find("html"))
                    switch = parsed.find("a", **{"class": "language-link"})
                    self.assertEqual(1, len(switch))
                    self.assertEqual(other, switch[0]["lang"])
                    self.assertEqual(other, switch[0]["hreflang"])
                    target, _ = local_target(self.preview, path, switch[0]["href"])
                    self.assertEqual(page_path(self.preview, other, page_id).resolve(), target.resolve())

    def test_all_content_arrays_survive_exactly_in_offline_and_web_json(self):
        for root, generated, config, is_draft in (
            (self.preview, self.preview_generated, self.preview_config, True),
            (self.release, self.release_generated, self.release_config, False),
        ):
            with self.subTest(site=root.name):
                offline = read_json(generated / "legal-documents.json")
                web = read_json(root / "legal-documents.json")
                self.assertEqual(offline, web)
                self.assertIs(is_draft, offline["isDraft"])
                self.assertEqual("offline-default", offline["releaseProfile"])
                resolved = BUILDER.resolve_content(self.content, config)
                expected = [{"id": page_id, "language": language, **resolved["locales"][language]["pages"][page_id]} for language in LANGUAGES for page_id in PAGES]
                self.assertEqual(expected, offline["documents"])
                self.assertEqual(12, len(offline["documents"]))
                self.assertEqual(12, len({(doc["id"], doc["language"]) for doc in offline["documents"]}))
                self.assertNotIn("{{", json.dumps(offline, ensure_ascii=False))
                for document in offline["documents"]:
                    rendered = page_path(root, document["language"], document["id"]).read_text(encoding="utf-8")
                    for section in document["sections"]:
                        self.assertIn(f'id="{section["id"]}"', rendered)
                        for text in section["paragraphs"] + section["items"]:
                            self.assertIn(html.escape(text, quote=True), rendered)

    def test_no_active_content_or_remote_assets_and_strict_csp(self):
        for root in (self.preview, self.release):
            headers = (root / "_headers").read_text(encoding="utf-8")
            for directive in ("default-src 'none'", "script-src 'none'", "connect-src 'none'", "object-src 'none'", "form-action 'none'", "frame-ancestors 'none'"):
                self.assertIn(directive, headers)
            for path in root.rglob("*.html"):
                parsed = ParsedPage(path.read_text(encoding="utf-8"))
                with self.subTest(site=root.name, page=path.name):
                    csp = parsed.find("meta", **{"http-equiv": "Content-Security-Policy"})
                    self.assertEqual(1, len(csp))
                    self.assertIn("script-src 'none'", csp[0]["content"])
                    self.assertIn("connect-src 'none'", csp[0]["content"])
                    for tag, attrs in parsed.elements:
                        self.assertNotIn(tag, {"script", "iframe", "form", "object", "embed"})
                        self.assertFalse(any(key.startswith("on") for key in attrs))
                        for key in ("src", "srcset", "action"):
                            if key in attrs:
                                self.assertFalse(urlsplit(attrs[key]).scheme)
                                self.assertFalse(urlsplit(attrs[key]).netloc)
                        if tag == "link" and attrs.get("rel") != "canonical":
                            self.assertFalse(urlsplit(attrs["href"]).scheme)
                            self.assertFalse(urlsplit(attrs["href"]).netloc)
            for css_path in root.rglob("*.css"):
                css = css_path.read_text(encoding="utf-8")
                self.assertNotRegex(css, r"(?i)@import\b")
                for url in re.findall(r"url\(\s*['\"]?([^)'\"\s]+)", css, flags=re.I):
                    self.assertFalse(urlsplit(url).scheme, url)
                    self.assertFalse(urlsplit(url).netloc, url)
                    self.assertTrue((css_path.parent / unquote(url)).exists(), url)

    def test_release_has_no_draft_banner_and_has_canonical_robots_and_sitemap(self):
        self.assertFalse(self.release_report["isDraft"])
        self.assertEqual([], self.release_report["releaseBlockers"])
        self.assertFalse(self.release_report["deployed"])
        base = self.release_config["baseUrl"]
        expected_urls = {base + "/"}
        for language in LANGUAGES:
            for page_id in PAGES:
                path = page_path(self.release, language, page_id)
                parsed = ParsedPage(path.read_text(encoding="utf-8"))
                self.assertFalse(parsed.find("aside", **{"class": "draft-banner"}))
                self.assertNotIn("DRAFT", "".join(parsed.text))
                self.assertEqual([{"name": "robots", "content": "index, follow"}], parsed.find("meta", name="robots"))
                canonical = base + "/" + language + "/" + ("" if page_id == "home" else page_id + "/")
                expected_urls.add(canonical)
                self.assertEqual([{"rel": "canonical", "href": canonical}], parsed.find("link", rel="canonical"))
        self.assertNotIn("X-Robots-Tag: noindex", (self.release / "_headers").read_text())
        self.assertIn("Allow: /", (self.release / "robots.txt").read_text())
        self.assertIn("Sitemap: " + base + "/sitemap.xml", (self.release / "robots.txt").read_text())
        sitemap = ET.parse(self.release / "sitemap.xml")
        actual_urls = [node.text for node in sitemap.findall(".//{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
        self.assertEqual(expected_urls, set(actual_urls))
        self.assertEqual(len(expected_urls), len(actual_urls))

    def test_only_official_external_references_store_listings_and_verified_support_are_linked(self):
        allowed = OFFICIAL_REFERENCES | set(self.release_config["storeLinks"].values()) | {"mailto:" + self.release_config["supportEmail"]}
        for path in self.release.rglob("*.html"):
            parsed = ParsedPage(path.read_text(encoding="utf-8"))
            for attrs in parsed.find("a"):
                if urlsplit(attrs["href"]).scheme:
                    self.assertIn(attrs["href"], allowed)
        for language in LANGUAGES:
            for page_id in ("privacy", "support", "account-deletion"):
                parsed = ParsedPage(page_path(self.release, language, page_id).read_text(encoding="utf-8"))
                self.assertTrue(parsed.find("a", href="mailto:" + self.release_config["supportEmail"]))

    def test_offline_public_links_are_empty_in_preview_and_match_release_routes(self):
        preview = read_json(self.preview_generated / "public-links.json")
        release = read_json(self.release_generated / "public-links.json")
        self.assertTrue(preview["isDraft"])
        self.assertEqual("", preview["baseUrl"])
        self.assertEqual(12, len(preview["links"]))
        self.assertTrue(all(link["url"] == "" for link in preview["links"]))
        self.assertFalse(release["isDraft"])
        self.assertEqual(12, len(release["links"]))
        for link in release["links"]:
            expected = self.release_config["baseUrl"] + "/" + link["language"] + "/" + ("" if link["id"] == "home" else link["id"] + "/")
            self.assertEqual(expected, link["url"])

    def test_preview_rebuild_removes_a_previous_release_sitemap(self):
        with tempfile.TemporaryDirectory(prefix="gem-garden-rebuild-") as temporary:
            output = Path(temporary) / "site"
            generated = Path(temporary) / "generated"
            BUILDER.build_site(self.config_path, output, generated, release=True)
            self.assertTrue((output / "sitemap.xml").exists())
            BUILDER.build_site(self.preview_config_path, output, generated)
            self.assertFalse((output / "sitemap.xml").exists())
            self.assertIn("Disallow: /", (output / "robots.txt").read_text())
            self.assertTrue(read_json(generated / "legal-documents.json")["isDraft"])

    def test_not_found_navigation_and_assets_work_from_nested_missing_urls(self):
        for base_path in ("", "/games/gem-garden"):
            with self.subTest(base_path=base_path):
                config = reviewed_fixture()
                config["baseUrl"] += base_path
                with tempfile.TemporaryDirectory(prefix="gem-garden-subpath-") as temporary:
                    directory = Path(temporary)
                    config_path = directory / "publisher-fixture.json"
                    config_path.write_text(json.dumps(config), encoding="utf-8")
                    output = directory / "site"
                    BUILDER.build_site(config_path, output, directory / "generated", release=True)
                    parsed = ParsedPage((output / "404.html").read_text(encoding="utf-8"))
                    missing_url = "https://gemgarden-fixture.org" + base_path + "/deep/missing/page/"
                    for tag, attrs in parsed.elements:
                        for key in ("href", "src"):
                            if key not in attrs:
                                continue
                            reference = attrs[key]
                            resolved = urlsplit(urljoin(missing_url, reference))
                            self.assertEqual("gemgarden-fixture.org", resolved.hostname)
                            self.assertTrue(resolved.path.startswith(base_path + "/"))
                            relative = resolved.path[len(base_path):].lstrip("/")
                            target = output / relative
                            if target.is_dir():
                                target /= "index.html"
                            self.assertTrue(target.exists(), (missing_url, reference, str(target)))


class AuditRegressionTests(unittest.TestCase):
    def audit_markup(self, markup, other_files=None):
        with tempfile.TemporaryDirectory(prefix="gem-garden-audit-") as temporary:
            root = Path(temporary)
            (root / "index.html").write_text(markup, encoding="utf-8")
            for relative, text in (other_files or {}).items():
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            return BUILDER.audit_site(root)

    def test_missing_cross_document_anchor_is_detected(self):
        with self.assertRaisesRegex(BUILDER.ValidationError, "missing anchor"):
            self.audit_markup('<a href="other/#missing">Read</a>', {"other/index.html": '<main id="exists">Document</main>'})

    def test_existing_percent_encoded_anchor_passes(self):
        report = self.audit_markup('<a href="#%D8%A7%D9%84%D8%AF%D8%B9%D9%85">Help</a><main id="الدعم">Support</main>')
        self.assertEqual([], report["errors"])

    def test_duplicate_ids_empty_links_and_missing_files_are_detected(self):
        cases = ('<main id="same"></main><section id="same"></section>', '<a href="">Empty</a>', '<a href="#">Placeholder</a>', '<a href="missing/">Missing</a>', '<a href="../outside.html">Outside</a>')
        for markup in cases:
            with self.subTest(markup=markup), self.assertRaises(BUILDER.ValidationError):
                self.audit_markup(markup)

    def test_active_content_and_javascript_links_are_rejected(self):
        cases = ('<script>alert(1)</script>', '<iframe src="https://tracker.invalid"></iframe>', '<form action="https://tracker.invalid"></form>', '<button onclick="alert(1)">Click</button>', '<a href="javascript:alert(1)">Click</a>')
        for markup in cases:
            with self.subTest(markup=markup), self.assertRaises(BUILDER.ValidationError):
                self.audit_markup(markup)

    def test_external_images_and_stylesheets_are_rejected(self):
        cases = ('<img src="https://tracker.invalid/pixel.png">', '<img src="//tracker.invalid/pixel.png">', '<link rel="stylesheet" href="https://tracker.invalid/theme.css">')
        for markup in cases:
            with self.subTest(markup=markup), self.assertRaises(BUILDER.ValidationError):
                self.audit_markup(markup)

    def test_css_imports_external_assets_and_missing_local_assets_are_rejected(self):
        cases = (
            '@import "https://tracker.invalid/theme.css";',
            'body { background: url(https://tracker.invalid/pixel.png); }',
            'body { background: url("//tracker.invalid/pixel.png"); }',
            '@font-face { src: url("missing-font.woff2"); }',
            'body { background: url("../../outside.png"); }',
        )
        for css in cases:
            with self.subTest(css=css), self.assertRaises(BUILDER.ValidationError):
                self.audit_markup('<link rel="stylesheet" href="assets/site.css">', {"assets/site.css": css})

    def test_local_css_assets_pass(self):
        report = self.audit_markup('<link rel="stylesheet" href="assets/site.css">', {
            "assets/site.css": 'body { background: url("garden.webp"); }',
            "assets/garden.webp": "Local fixture bytes; image decoding is not part of the link audit.",
        })
        self.assertEqual([], report["errors"])

    def test_tracking_query_parameters_are_rejected(self):
        for query in ("utm_source=preview", "gclid=123", "fbclid=123", "lang=en&utm_campaign=game"):
            with self.subTest(query=query), self.assertRaisesRegex(BUILDER.ValidationError, "tracking"):
                self.audit_markup('<a href="https://www.apple.com/legal/privacy/?' + html.escape(query, quote=True) + '">Reference</a>')


if __name__ == "__main__":
    unittest.main()
