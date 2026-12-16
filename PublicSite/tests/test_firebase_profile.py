"""Isolated policy-profile checks; no Firebase SDK, deployment, or network use.

Every runtime/native configuration below is synthetic and written under a
TemporaryDirectory. The real game's Firebase configuration stays disabled.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import shutil
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "PublicSite"
SHARED_SPEC = importlib.util.spec_from_file_location(
    "gem_garden_public_site_test_helpers", Path(__file__).with_name("test_build_public_site.py")
)
SHARED = importlib.util.module_from_spec(SHARED_SPEC)
SHARED_SPEC.loader.exec_module(SHARED)
BUILDER = SHARED.BUILDER

FIREBASE_VERIFICATIONS = (
    "nativeConfiguration", "deployment", "appCheck", "deletionWorkflow", "retention",
    "platformLogs", "backups", "inactiveAccounts", "externalDeletion",
)


def firebase_publisher_fixture():
    config = SHARED.reviewed_fixture()
    config["releaseProfile"] = "firebase-rankings"
    config["services"]["firebase"] = True
    config["firebase"] = {
        "projectId": "gem-garden-fixture",
        "region": "us-central1",
        "functionName": "gemGardenApi",
        "nativePlatforms": ["ios", "android"],
        "iosConfigPath": "Assets/GoogleService-Info.plist",
        "iosBundleId": "org.gemgarden.fixture",
        "androidConfigPath": "Assets/google-services.json",
        "androidPackageName": "org.gemgarden.fixture",
        "firestoreLocation": "nam5",
        "platformLogRetentionDays": 30,
        "platformLogDescriptionEn": "The test publisher retains platform request and security logs only for support and abuse prevention.",
        "platformLogDescriptionAr": "يحتفظ ناشر الاختبار بسجلات الطلبات والأمان لأغراض الدعم ومنع إساءة الاستخدام فقط.",
        "backupStatementEn": "The test project has no scheduled database backups or point-in-time recovery enabled.",
        "backupStatementAr": "لا يفعّل مشروع الاختبار نسخاً احتياطية مجدولة لقاعدة البيانات أو استعادة إلى نقطة زمنية.",
        "inactiveAccountStatementEn": "Inactive test accounts remain until the player requests deletion; inactivity alone does not remove them.",
        "inactiveAccountStatementAr": "تبقى حسابات الاختبار غير النشطة حتى يطلب اللاعب حذفها؛ ولا يؤدي عدم النشاط وحده إلى حذفها.",
        "deletionResponseStatementEn": "The test publisher responds to external deletion requests within thirty days after proportionate identity verification.",
        "deletionResponseStatementAr": "يرد ناشر الاختبار على طلبات الحذف الخارجية خلال ثلاثين يوماً بعد التحقق المتناسب من الهوية.",
        "verified": {key: True for key in FIREBASE_VERIFICATIONS},
    }
    return config


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


class NativeFixtureTestCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="gem-garden-firebase-policy-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.config = firebase_publisher_fixture()
        self.data = self.root / "Assets/GemGarden/Resources/Data"
        self.native_ios = self.root / "Assets/GoogleService-Info.plist"
        self.native_android = self.root / "Assets/google-services.json"
        self.firebase_runtime_path = self.data / "firebase-backend.json"
        self.leaderboards_path = self.data / "leaderboards.json"
        self.write_runtime()
        self.write_ios()
        self.write_android()
        self.root_patch = patch.object(BUILDER, "ROOT", self.root)
        self.root_patch.start()
        self.addCleanup(self.root_patch.stop)

    def write_runtime(self, **overrides):
        settings = {"enabled": True, "projectId": "gem-garden-fixture", "region": "us-central1", "functionName": "gemGardenApi"}
        settings.update(overrides)
        write_json(self.firebase_runtime_path, settings)
        write_json(self.leaderboards_path, {"enabled": False, "gameCenterEnabled": False})

    def write_ios(self, **overrides):
        values = {
            "PROJECT_ID": "gem-garden-fixture",
            "GCM_SENDER_ID": "123456789",
            "GOOGLE_APP_ID": "1:123456789:ios:aabbccdd",
            "BUNDLE_ID": "org.gemgarden.fixture",
        }
        values.update(overrides)
        self.native_ios.parent.mkdir(parents=True, exist_ok=True)
        self.native_ios.write_bytes(plistlib.dumps(values))

    def write_android(self, project=None, app_id=None, package=None, project_number=None):
        values = {
            "project_info": {"project_id": project or "gem-garden-fixture", "project_number": project_number or "123456789"},
            "client": [{"client_info": {
                "mobilesdk_app_id": app_id or "1:123456789:android:aabbccdd",
                "android_client_info": {"package_name": package or "org.gemgarden.fixture"},
            }}],
        }
        write_json(self.native_android, values)

    def runtime_errors(self, config=None):
        return BUILDER.runtime_profile_errors("firebase-rankings", config or self.config)


class FirebaseProfileContentTests(unittest.TestCase):
    def test_both_profiles_have_all_pages_and_equal_translation_section_shapes(self):
        for profile in ("offline-default", "firebase-rankings"):
            with self.subTest(profile=profile):
                content = BUILDER.load_content(profile)
                BUILDER.validate_content(content)
                self.assertEqual(profile, content["releaseProfile"])
                self.assertEqual({"en", "ar"}, set(content["locales"]))
                for language in ("en", "ar"):
                    self.assertEqual(set(SHARED.PAGES), set(content["locales"][language]["pages"]))
                for page_id in SHARED.PAGES:
                    en = content["locales"]["en"]["pages"][page_id]
                    ar = content["locales"]["ar"]["pages"][page_id]
                    shape = lambda page: [(s["id"], len(s["paragraphs"]), len(s["items"])) for s in page["sections"]]
                    self.assertTrue(en["sections"])
                    self.assertEqual(shape(en), shape(ar))

    def test_firebase_overlay_does_not_mutate_the_offline_content(self):
        before = BUILDER.load_content()
        before_file = (SITE / "content/legal-content.json").read_bytes()
        online = BUILDER.load_content("firebase-rankings")
        online["locales"]["en"]["pages"]["privacy"]["title"] = "Mutated test copy"
        self.assertEqual(before, BUILDER.load_content("offline-default"))
        self.assertEqual(before_file, (SITE / "content/legal-content.json").read_bytes())
        self.assertNotEqual("Mutated test copy", BUILDER.load_content("firebase-rankings")["locales"]["en"]["pages"]["privacy"]["title"])

    def test_firebase_content_does_not_retain_the_offline_profiles_false_claims(self):
        content = BUILDER.load_content("firebase-rankings")
        text = json.dumps(content, ensure_ascii=False)
        stale_claims = (
            "This policy covers the offline version.",
            "Online rankings, friends, Game Center and the optional Firebase backend are disabled.",
            "Firebase, Unity Gaming Services and Game Center must not be treated as live features of this release.",
            "Online accounts, rankings and friends are currently disabled.",
            "There is no active cloud account created by this release for this page to delete.",
            "A future Firebase deletion flow must remove",
            "Firebase backend work is optional and disabled.",
            "تغطي هذه السياسة الإصدار غير المتصل.",
            "ولا يوجد حساب سحابي نشط ينشئه هذا الإصدار لكي تحذفه هذه الصفحة.",
            "وهي غير مفعّلة في هذا الإصدار.",
            "العمل على خادم Firebase اختياري ومعطّل.",
        )
        for claim in stale_claims:
            with self.subTest(claim=claim):
                self.assertNotIn(claim, text)

    def test_unknown_policy_profiles_are_rejected(self):
        for profile in ("firebase", "online", "", "../offline-default"):
            with self.subTest(profile=profile):
                with self.assertRaises(BUILDER.ValidationError):
                    BUILDER.load_content(profile)
                config = SHARED.reviewed_fixture()
                config["releaseProfile"] = profile
                self.assertTrue(BUILDER.validate_config(config))

    def test_configured_firebase_statements_resolve_in_both_languages(self):
        config = firebase_publisher_fixture()
        resolved = BUILDER.resolve_content(BUILDER.load_content("firebase-rankings"), config)
        self.assertNotIn("{{", json.dumps(resolved, ensure_ascii=False))
        for language, suffix in (("en", "En"), ("ar", "Ar")):
            text = json.dumps(resolved["locales"][language], ensure_ascii=False)
            for field in ("platformLogDescription", "backupStatement", "inactiveAccountStatement", "deletionResponseStatement"):
                with self.subTest(language=language, field=field):
                    self.assertIn(config["firebase"][field + suffix], text)
            self.assertIn("30", text)

    def test_cache_freshness_is_explicitly_distinct_from_automatic_deletion(self):
        content = BUILDER.load_content("firebase-rankings")
        for language, required in (
            ("en", ("600 seconds", "refresh interval", "not an automatic deletion deadline", "stale")),
            ("ar", ("600 ثانية", "فترة تحديث", "وليست موعداً لحذفها تلقائياً", "غير محدثة")),
        ):
            sections = content["locales"][language]["pages"]["privacy"]["sections"]
            cache = next(section for section in sections if section["id"] == "device-cache")
            text = " ".join(cache["paragraphs"])
            for phrase in required:
                with self.subTest(language=language, phrase=phrase):
                    self.assertIn(phrase, text)

    def test_accepted_deletion_request_is_not_presented_as_completed_server_cleanup(self):
        content = BUILDER.load_content("firebase-rankings")
        for language, required in (
            ("en", ("server accepted the deletion request", "not confirmation that cleanup has finished", "durable job retries incomplete cleanup", "30 days")),
            ("ar", ("الخادم قبل الطلب", "وليست تأكيداً لانتهاء التنظيف", "تعيد مهمة دائمة محاولة التنظيف غير المكتمل", "30 يوماً")),
        ):
            sections = content["locales"][language]["pages"]["account-deletion"]["sections"]
            deletion = next(section for section in sections if section["id"] == "online-accounts")
            text = " ".join(deletion["paragraphs"])
            for phrase in required:
                with self.subTest(language=language, phrase=phrase):
                    self.assertIn(phrase, text)


class FirebasePublisherValidationTests(unittest.TestCase):
    def test_firebase_profile_requires_exactly_firebase_enabled(self):
        config = firebase_publisher_fixture()
        self.assertEqual([], BUILDER.validate_config(config))
        for name in SHARED.SERVICE_NAMES:
            changed = copy.deepcopy(config)
            changed["services"][name] = name != "firebase"
            with self.subTest(service=name):
                self.assertTrue(any("services." + name in error for error in BUILDER.validate_config(changed)))

    def test_every_firebase_verification_is_an_explicit_release_gate(self):
        for field in FIREBASE_VERIFICATIONS:
            for value in (False, None, 1, "true"):
                with self.subTest(field=field, value=value):
                    config = firebase_publisher_fixture()
                    config["firebase"]["verified"][field] = value
                    self.assertTrue(any(field in error for error in BUILDER.validate_config(config)))

    def test_missing_firebase_settings_and_disclosures_are_rejected(self):
        config = firebase_publisher_fixture()
        del config["firebase"]
        self.assertTrue(BUILDER.validate_config(config))
        required = (
            "projectId", "region", "functionName", "firestoreLocation",
            "platformLogDescriptionEn", "platformLogDescriptionAr", "backupStatementEn", "backupStatementAr",
            "inactiveAccountStatementEn", "inactiveAccountStatementAr", "deletionResponseStatementEn", "deletionResponseStatementAr",
        )
        for field in required:
            with self.subTest(field=field):
                config = firebase_publisher_fixture()
                config["firebase"][field] = ""
                self.assertTrue(any(field in error for error in BUILDER.validate_config(config)))

    def test_native_platform_selection_is_explicit_supported_and_unique(self):
        for invalid in ([], ["web"], ["ios", "ios"], "ios", None):
            with self.subTest(platforms=invalid):
                config = firebase_publisher_fixture()
                config["firebase"]["nativePlatforms"] = invalid
                self.assertTrue(any("nativePlatforms" in error for error in BUILDER.validate_config(config)))

    def test_invalid_project_region_function_and_retention_are_rejected(self):
        cases = (
            ("projectId", "short"), ("projectId", "Gem-Garden-Fixture"), ("projectId", "1gem-garden-fixture"),
            ("projectId", "a" * 31), ("projectId", "gem garden fixture"),
            ("region", "US-CENTRAL1"), ("region", "us central1"),
            ("functionName", "../gemGardenApi"), ("functionName", "gem Garden Api"),
            ("platformLogRetentionDays", -1), ("platformLogRetentionDays", True), ("platformLogRetentionDays", 3651),
        )
        for field, value in cases:
            with self.subTest(field=field, value=value):
                config = firebase_publisher_fixture()
                config["firebase"][field] = value
                self.assertTrue(any(field in error for error in BUILDER.validate_config(config)))


class FirebaseNativeConfigurationTests(NativeFixtureTestCase):
    def test_matching_synthetic_native_registrations_and_runtime_settings_pass(self):
        self.assertEqual([], self.runtime_errors())

    def test_only_selected_native_platform_requires_a_registration_file(self):
        for platform, unselected_path in (("ios", self.native_android), ("android", self.native_ios)):
            original = unselected_path.read_bytes()
            with self.subTest(platform=platform):
                config = copy.deepcopy(self.config)
                config["firebase"]["nativePlatforms"] = [platform]
                unselected_path.unlink()
                try:
                    self.assertEqual([], BUILDER.validate_config(config))
                    self.assertEqual([], self.runtime_errors(config))
                finally:
                    unselected_path.write_bytes(original)

    def test_runtime_must_enable_firebase_with_matching_project_region_and_function(self):
        for field, value in (("enabled", False), ("projectId", "different-fixture"), ("region", "europe-west1"), ("functionName", "anotherFunction")):
            with self.subTest(field=field):
                self.write_runtime(**{field: value})
                self.assertTrue(self.runtime_errors())
        self.write_runtime()

    def test_firebase_profile_rejects_enabled_ugs_or_game_center(self):
        for field in ("enabled", "gameCenterEnabled"):
            with self.subTest(field=field):
                settings = {"enabled": False, "gameCenterEnabled": False}
                settings[field] = True
                write_json(self.leaderboards_path, settings)
                self.assertTrue(self.runtime_errors())

    def test_offline_profile_rejects_any_live_online_runtime(self):
        offline = SHARED.reviewed_fixture()
        self.write_runtime(enabled=False)
        self.assertEqual([], BUILDER.runtime_profile_errors("offline-default", offline))
        self.write_runtime(enabled=True)
        self.assertTrue(BUILDER.runtime_profile_errors("offline-default", offline))
        self.write_runtime(enabled=False)
        for field in ("enabled", "gameCenterEnabled"):
            with self.subTest(field=field):
                write_json(self.leaderboards_path, {"enabled": field == "enabled", "gameCenterEnabled": field == "gameCenterEnabled"})
                self.assertTrue(BUILDER.runtime_profile_errors("offline-default", offline))

    def test_missing_runtime_or_native_files_block_the_profile(self):
        for path in (self.firebase_runtime_path, self.native_ios, self.native_android):
            original = path.read_bytes()
            with self.subTest(file=path.name):
                path.unlink()
                try:
                    self.assertTrue(self.runtime_errors())
                finally:
                    path.write_bytes(original)

    def test_absolute_parent_traversal_and_non_assets_native_paths_are_rejected(self):
        cases = (
            ("iosConfigPath", str(self.native_ios)),
            ("iosConfigPath", "Assets/Nested/../GoogleService-Info.plist"),
            ("iosConfigPath", "../GoogleService-Info.plist"),
            ("iosConfigPath", "Outside/GoogleService-Info.plist"),
            ("androidConfigPath", str(self.native_android)),
            ("androidConfigPath", "Assets/Nested/../google-services.json"),
            ("androidConfigPath", "Outside/google-services.json"),
        )
        for field, value in cases:
            with self.subTest(field=field, path=value):
                config = copy.deepcopy(self.config)
                config["firebase"][field] = value
                self.assertTrue(self.runtime_errors(config))

    def test_symlinked_native_files_and_parent_directories_are_rejected(self):
        outside = self.root / "native-outside-assets"
        outside.mkdir()
        (outside / "GoogleService-Info.plist").write_bytes(self.native_ios.read_bytes())
        (outside / "google-services.json").write_bytes(self.native_android.read_bytes())
        symlink_file = self.root / "Assets/linked-file/GoogleService-Info.plist"
        symlink_file.parent.mkdir()
        symlink_file.symlink_to(self.native_ios)
        symlink_directory = self.root / "Assets/linked-native"
        symlink_directory.symlink_to(outside, target_is_directory=True)
        for field, value in (("iosConfigPath", "Assets/linked-file/GoogleService-Info.plist"), ("iosConfigPath", "Assets/linked-native/GoogleService-Info.plist"), ("androidConfigPath", "Assets/linked-native/google-services.json")):
            with self.subTest(field=field, path=value):
                config = copy.deepcopy(self.config)
                config["firebase"][field] = value
                self.assertTrue(self.runtime_errors(config))

    def test_ios_project_bundle_app_id_and_sender_must_match(self):
        cases = (
            {"PROJECT_ID": "different-fixture"},
            {"BUNDLE_ID": "org.different.fixture"},
            {"GOOGLE_APP_ID": "not-a-firebase-app-id"},
            {"GOOGLE_APP_ID": "1:123456789:android:aabbccdd"},
            {"GCM_SENDER_ID": "987654321"},
        )
        for overrides in cases:
            with self.subTest(overrides=overrides):
                self.write_ios(**overrides)
                self.assertTrue(self.runtime_errors())
        self.write_ios()

    def test_android_project_package_app_id_and_project_number_must_match(self):
        cases = (
            {"project": "different-fixture"}, {"package": "org.different.fixture"},
            {"app_id": "not-a-firebase-app-id"}, {"app_id": "1:123456789:ios:aabbccdd"},
            {"project_number": "987654321"},
        )
        for overrides in cases:
            with self.subTest(overrides=overrides):
                self.write_android(**overrides)
                self.assertTrue(self.runtime_errors())
        self.write_android()

    def test_malformed_native_files_produce_blockers_instead_of_uncaught_parse_errors(self):
        for path, value in ((self.native_ios, b"not a plist"), (self.native_android, b"{not json}")):
            original = path.read_bytes()
            with self.subTest(file=path.name):
                path.write_bytes(value)
                try:
                    self.assertTrue(self.runtime_errors())
                finally:
                    path.write_bytes(original)


class FirebaseReleaseBuildTests(NativeFixtureTestCase):
    def config_path(self, config=None):
        path = self.root / "publisher-fixture.json"
        write_json(path, config or self.config)
        return path

    def test_blocked_firebase_release_preserves_existing_outputs_and_offline_artifacts(self):
        self.native_ios.unlink()
        output = self.root / "site"
        generated = self.root / "generated"
        output.mkdir()
        generated.mkdir()
        (output / "index.html").write_text("previous release", encoding="utf-8")
        (generated / "legal-documents.json").write_text("previous offline bundle", encoding="utf-8")
        before_output = {p.name: p.read_bytes() for p in output.iterdir()}
        before_generated = {p.name: p.read_bytes() for p in generated.iterdir()}
        with self.assertRaisesRegex(BUILDER.ValidationError, "Release blocked"):
            BUILDER.build_site(self.config_path(), output, generated, release=True)
        self.assertEqual(before_output, {p.name: p.read_bytes() for p in output.iterdir()})
        self.assertEqual(before_generated, {p.name: p.read_bytes() for p in generated.iterdir()})

    def test_valid_synthetic_firebase_release_emits_matching_bilingual_offline_documents(self):
        output = self.root / "site"
        generated = self.root / "generated"
        report = BUILDER.build_site(self.config_path(), output, generated, release=True)
        self.assertEqual([], report["releaseBlockers"])
        self.assertFalse(report["isDraft"])
        self.assertFalse(report["deployed"])
        self.assertEqual(12, report["offlineDocuments"])
        self.assertEqual(14, report["audit"]["htmlPages"])
        bundle = SHARED.read_json(generated / "legal-documents.json")
        self.assertEqual("firebase-rankings", bundle["releaseProfile"])
        self.assertFalse(bundle["isDraft"])
        resolved = BUILDER.resolve_content(BUILDER.load_content("firebase-rankings"), self.config)
        expected = [{"id": page_id, "language": language, **resolved["locales"][language]["pages"][page_id]}
                    for language in ("en", "ar") for page_id in SHARED.PAGES]
        self.assertEqual(expected, bundle["documents"])
        self.assertEqual(bundle, SHARED.read_json(output / "legal-documents.json"))
        self.assertNotIn("{{", json.dumps(bundle, ensure_ascii=False))

    def test_fresh_default_offline_bundle_matches_the_current_committed_artifact(self):
        self.write_runtime(enabled=False)
        output = self.root / "offline-site"
        generated = self.root / "offline-generated"
        current = (SITE / "generated/legal-documents.json").read_bytes()
        current_artifact = json.loads(current)
        self.assertEqual(SHARED.read_json(SITE / "publisher.json")["releaseProfile"], current_artifact["releaseProfile"])
        runtime_monetization = SITE.parent / "Assets/GemGarden/Resources/Data/monetization.json"
        if runtime_monetization.is_file():  # absent in the standalone public-site repository
            shutil.copyfile(runtime_monetization, self.data / "monetization.json")
        self.assertIsInstance(current_artifact["isDraft"], bool)
        BUILDER.build_site(SITE / "publisher.json", output, generated, release=not current_artifact["isDraft"])
        actual = (generated / "legal-documents.json").read_bytes()
        self.assertEqual(hashlib.sha256(current).hexdigest(), hashlib.sha256(actual).hexdigest())
        self.assertEqual(current_artifact, json.loads(actual))


if __name__ == "__main__":
    unittest.main()
