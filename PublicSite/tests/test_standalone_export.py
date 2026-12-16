"""Verify the standalone public repository using disposable local copies only.

This template is exported to PublicSite/tests/test_standalone_export.py.
It never deploys, runs Git or Unity, contacts a service, or modifies the source
repository. Synthetic files used to test rejection contain no real credentials.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest


PUBLIC_ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "gem_garden_public_export_verifier", PUBLIC_ROOT / "Tools/verify_public_export.py"
)
VERIFIER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VERIFIER)
EXPECTED_BASE = "https://gem-garden.github.io"
EXPECTED_PAGES = {"home", "privacy", "terms", "support", "account-deletion", "credits"}
EXPECTED_SERVICES = {
    "unityGamingServices", "gameCenter", "firebase", "analytics", "crashUploads",
    "rewardedAds", "inAppPurchases",
}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


@contextmanager
def export_copy():
    with tempfile.TemporaryDirectory(prefix="gem-garden-public-export-test-") as temporary:
        root = Path(temporary) / "public"
        shutil.copytree(
            PUBLIC_ROOT, root, symlinks=True,
            ignore=shutil.ignore_patterns(".git", "__pycache__", ".DS_Store"),
        )
        yield root


def refresh_manifest_entry(root, relative, add=False):
    """Keep the integrity layer valid when testing an independent safety gate."""
    manifest_path = root / "PUBLICATION_MANIFEST.json"
    manifest = read_json(manifest_path)
    data = (root / relative).read_bytes()
    matching = [entry for entry in manifest["files"] if entry["path"] == relative]
    if not matching:
        if not add:
            raise AssertionError("Fixture file must already be declared: " + relative)
        matching = [{"path": relative, "source": "synthetic-test-fixture"}]
        manifest["files"].append(matching[0])
    if len(matching) != 1:
        raise AssertionError("Expected one manifest entry: " + relative)
    matching[0].update({"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)})
    write_json(manifest_path, manifest)


class StandaloneExportTests(unittest.TestCase):
    def test_pristine_export_is_a_complete_offline_release(self):
        with export_copy() as root:
            report = VERIFIER.verify_export(root)
            self.assertIsInstance(report, dict)
            self.assertIs(True, report["reproducible"])
            self.assertIs(False, report["deployed"])
            self.assertEqual(12, report["offlineDocuments"])
            self.assertEqual([], report["audit"]["errors"])
            manifest = read_json(root / "PUBLICATION_MANIFEST.json")
            self.assertEqual(1, manifest["schemaVersion"])
            declared = [entry["path"] for entry in manifest["files"]]
            self.assertEqual(len(declared), len(set(declared)))
            self.assertNotIn("PUBLICATION_MANIFEST.json", declared)
            for entry in manifest["files"]:
                self.assertEqual({"path", "sha256", "bytes", "source"}, set(entry))
                self.assertIsInstance(entry["source"], str)
                self.assertTrue(entry["source"])
            website = read_json(root / "docs/legal-documents.json")
            offline = read_json(root / "PublicSite/generated/legal-documents.json")
            self.assertEqual(website, offline)
            self.assertEqual(1, website["schemaVersion"])
            self.assertIs(False, website["isDraft"])
            publisher = read_json(root / "PublicSite/publisher.json")
            self.assertIn(website["releaseProfile"], ("offline-default", "offline-ads"))
            self.assertEqual(publisher["releaseProfile"], website["releaseProfile"])
            self.assertEqual(EXPECTED_BASE, website["baseUrl"])
            self.assertEqual(12, len(website["documents"]))
            self.assertEqual(
                {(language, page) for language in ("en", "ar") for page in EXPECTED_PAGES},
                {(document["language"], document["id"]) for document in website["documents"]},
            )
            ads = publisher["releaseProfile"] == "offline-ads"
            self.assertEqual({name: ads and name == "rewardedAds" for name in EXPECTED_SERVICES}, publisher["services"])
            self.assertEqual(ads, (root / "docs/app-ads.txt").is_file())
            self.assertTrue((root / "docs/.nojekyll").is_file())

    def test_source_or_rendered_docs_changes_fail_even_with_refreshed_manifest_hashes(self):
        for target in ("PublicSite/content/legal-content.json", "docs/en/privacy/index.html"):
            with self.subTest(target=target), export_copy() as root:
                path = root / target
                if path.suffix == ".json":
                    content = read_json(path)
                    content["locales"]["en"]["pages"]["privacy"]["summary"] += " Export verification fixture."
                    write_json(path, content)
                else:
                    path.write_bytes(path.read_bytes() + b"\n<!-- Synthetic export mismatch. -->\n")
                refresh_manifest_entry(root, target)
                with self.assertRaises(VERIFIER.ValidationError):
                    VERIFIER.verify_export(root)

    def test_undeclared_and_private_project_files_are_rejected(self):
        cases = (
            ("unlisted-note.txt", False),
            ("Assets/synthetic-private.txt", True),
            ("Backend/synthetic-private.json", True),
            ("TestResults/synthetic-private.xml", True),
            ("Packages/manifest.json", True),
            ("ProjectSettings/ProjectSettings.asset", True),
            ("private-audit/device-session.txt", True),
            ("PublicSite/assets/synthetic-key.p8", True),
        )
        for relative, declare in cases:
            with self.subTest(path=relative, declared=declare), export_copy() as root:
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("Synthetic rejection fixture; not a real key or private record.\n", encoding="utf-8")
                if declare:
                    refresh_manifest_entry(root, relative, add=True)
                with self.assertRaises(VERIFIER.ValidationError):
                    VERIFIER.verify_export(root)

    def test_symlink_files_and_directories_are_rejected(self):
        for is_directory in (False, True):
            with self.subTest(directory=is_directory), export_copy() as root:
                if is_directory:
                    link = root / "docs/linked-assets"
                    link.symlink_to(root / "docs/assets", target_is_directory=True)
                else:
                    link = root / "docs/linked-privacy.html"
                    link.symlink_to(root / "docs/en/privacy/index.html")
                    refresh_manifest_entry(root, "docs/linked-privacy.html", add=True)
                with self.assertRaises(VERIFIER.ValidationError):
                    VERIFIER.verify_export(root)

    def test_profile_service_schema_domain_and_document_count_mutations_are_rejected(self):
        cases = (
            ("publisher", "releaseProfile", "firebase-rankings"),
            ("publisher", "firebase", True),
            ("documents", "schemaVersion", 2),
            ("documents", "isDraft", True),
            ("documents", "releaseProfile", "firebase-rankings"),
            ("documents", "baseUrl", "https://different-host.org"),
            ("documents", "documents", None),
        )
        for category, field, value in cases:
            with self.subTest(category=category, field=field), export_copy() as root:
                if category == "publisher":
                    relative = "PublicSite/publisher.json"
                    config = read_json(root / relative)
                    if field == "firebase":
                        config["services"][field] = value
                    else:
                        config[field] = value
                    write_json(root / relative, config)
                    refresh_manifest_entry(root, relative)
                else:
                    for relative in ("docs/legal-documents.json", "PublicSite/generated/legal-documents.json"):
                        artifact = read_json(root / relative)
                        if field == "documents":
                            artifact["documents"].pop()
                        else:
                            artifact[field] = value
                        write_json(root / relative, artifact)
                        refresh_manifest_entry(root, relative)
                with self.assertRaises(VERIFIER.ValidationError):
                    VERIFIER.verify_export(root)

    def test_manifest_traversal_git_and_self_inclusion_are_rejected(self):
        for invalid in ("../outside.txt", "/tmp/outside.txt", "docs/../../outside.txt", ".git/config", "PUBLICATION_MANIFEST.json"):
            with self.subTest(path=invalid), export_copy() as root:
                manifest_path = root / "PUBLICATION_MANIFEST.json"
                manifest = read_json(manifest_path)
                manifest["files"].append({
                    "path": invalid,
                    "sha256": hashlib.sha256(b"synthetic").hexdigest(),
                    "bytes": 9,
                    "source": "synthetic-test-fixture",
                })
                write_json(manifest_path, manifest)
                with self.assertRaises(VERIFIER.ValidationError):
                    VERIFIER.verify_export(root)


if __name__ == "__main__":
    unittest.main()
