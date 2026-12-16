#!/usr/bin/env python3
"""Verify the public-only website export locally; never deploy or contact services."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import tempfile

MANIFEST = 'PUBLICATION_MANIFEST.json'
ROOT_FILES = {'README.md', 'DEPLOYMENT.md', '.gitignore'}
TOOLS = {'Tools/build_public_site.py', 'Tools/test_public_site.py', 'Tools/verify_public_export.py'}
SITE_FILES = {'PublicSite/README.md', 'PublicSite/publisher.json', 'PublicSite/publisher.firebase-template.json', 'PublicSite/site.css', 'PublicSite/generated/legal-documents.json', 'PublicSite/generated/public-links.json', 'PublicSite/generated/build-report.json'}
SOURCE_DIRS = ('PublicSite/content/', 'PublicSite/assets/', 'PublicSite/tests/', 'docs/')
FORBIDDEN_PARTS = {'Assets', 'Backend', 'TestResults', 'ProjectSettings', 'Packages', 'Library', 'UserSettings', '.env', 'node_modules'}
NATIVE_NAMES = {'GoogleService-Info.plist', 'google-services.json', 'service-account.json', 'credentials.json'}


class ValidationError(ValueError):
    pass


def allowed_path(name):
    return name in ROOT_FILES or name in TOOLS or name in SITE_FILES or name == '.github/workflows/ci.yml' or name.startswith(SOURCE_DIRS)


def inventory(root):
    root = Path(root).resolve()
    result = {}
    for path in sorted(root.rglob('*')):
        relative = path.relative_to(root)
        if '.git' in relative.parts or '__pycache__' in relative.parts or path.name == '.DS_Store':
            continue
        if path.is_symlink():
            raise ValidationError('Symlinks are forbidden in the public export: ' + relative.as_posix())
        if not path.is_file():
            if any(part in FORBIDDEN_PARTS for part in relative.parts):
                raise ValidationError('Private project directory in public export: ' + relative.as_posix())
            continue
        name = relative.as_posix()
        if name == MANIFEST:
            continue
        if not allowed_path(name) or any(part in FORBIDDEN_PARTS for part in relative.parts) or path.name in NATIVE_NAMES or 'firebase-adminsdk' in path.name.lower() or path.suffix.lower() in {'.pem', '.p12', '.p8', '.jks', '.keystore', '.mobileprovision'}:
            raise ValidationError('Unexpected or private file in public export: ' + name)
        data = path.read_bytes()
        if path.suffix.lower() in {'.py', '.json', '.md', '.txt', '.html', '.yml', '.yaml', '.css'}:
            text = data.decode('utf-8')
            if re.search(r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE' + r' KEY-----', text) or re.search(r'"type"\s*:\s*"service_account"', text) or re.search(r'"private_key"\s*:\s*"[^"\s]', text):
                raise ValidationError('Private credential content in public export: ' + name)
        if name == '.github/workflows/ci.yml' and re.search(r'\bsecrets\s*\.', data.decode('utf-8')):
            raise ValidationError('The website test workflow must not reference secrets')
        result[name] = {'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data)}
    return result


def refresh_manifest(root, source_map=None):
    root = Path(root).resolve()
    previous = {}
    manifest = root / MANIFEST
    if manifest.is_file():
        old = json.loads(manifest.read_text(encoding='utf-8'))
        previous = {entry['path']: entry.get('source', entry['path']) for entry in old.get('files', [])}
    sources = dict(previous)
    sources.update(source_map or {})
    files = inventory(root)
    value = {
        'schemaVersion': 1,
        'scope': 'Reviewed website source, tests, optimized public artwork/licenses and generated static pages only',
        'excludes': ['Unity/game source', 'Backend', 'private audits/TestResults', 'native registrations/signing keys', 'source Git configuration/history'],
        'files': [{'path': name, **record, 'source': sources.get(name, name)} for name, record in files.items()],
    }
    manifest.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return value


def verify_export(root):
    root = Path(root).resolve()
    manifest_path = root / MANIFEST
    if not manifest_path.is_file():
        raise ValidationError('Missing reviewed publication manifest')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if manifest.get('schemaVersion') != 1 or not isinstance(manifest.get('files'), list):
        raise ValidationError('Invalid publication manifest schema')
    files = inventory(root)
    expected = {}
    for entry in manifest['files']:
        name = entry.get('path', '')
        path = Path(name)
        if not name or path.is_absolute() or '..' in path.parts or name in expected or not allowed_path(name):
            raise ValidationError('Unsafe, duplicate or unexpected manifest path')
        expected[name] = {'sha256': entry.get('sha256'), 'bytes': entry.get('bytes')}
    if files != expected:
        missing = sorted(set(expected) - set(files))
        added = sorted(set(files) - set(expected))
        changed = sorted(name for name in files.keys() & expected.keys() if files[name] != expected[name])
        raise ValidationError(f'Export differs from reviewed manifest; missing={missing}, added={added}, changed={changed}')
    for name in ROOT_FILES | TOOLS | SITE_FILES | {'.github/workflows/ci.yml'}:
        if name not in files:
            raise ValidationError('Required public source file missing: ' + name)
    config = json.loads((root / 'PublicSite/publisher.json').read_text(encoding='utf-8'))
    # Reviewed public profiles: offline-only, or offline play with Google AdMob rewarded ads (13+).
    profile = config.get('releaseProfile')
    services = config.get('services') or {}
    expected_services = {name: profile == 'offline-ads' and name == 'rewardedAds' for name in services}
    if profile not in ('offline-default', 'offline-ads') or config.get('baseUrl', '').rstrip('/') != 'https://gem-garden.github.io' or not services or services != expected_services:
        raise ValidationError('The public release must select a reviewed offline or offline-ads configuration and the canonical URL')
    spec = importlib.util.spec_from_file_location('public_export_builder', root / 'Tools/build_public_site.py')
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    with tempfile.TemporaryDirectory(prefix='gemgarden-public-export-') as temporary:
        output = Path(temporary) / 'docs'
        generated = Path(temporary) / 'generated'
        report = builder.build_site(root / 'PublicSite/publisher.json', output, generated, release=True)
        actual = {p.relative_to(root / 'docs').as_posix(): p.read_bytes() for p in (root / 'docs').rglob('*') if p.is_file()}
        rebuilt = {p.relative_to(output).as_posix(): p.read_bytes() for p in output.rglob('*') if p.is_file()}
        if actual != rebuilt:
            raise ValidationError('Committed docs/ does not reproduce exactly from reviewed public source')
        for name in ('legal-documents.json', 'public-links.json', 'build-report.json'):
            if (generated / name).read_bytes() != (root / 'PublicSite/generated' / name).read_bytes():
                raise ValidationError('Committed generated artifact is stale: ' + name)
    bundle_bytes = (root / 'docs/legal-documents.json').read_bytes()
    bundle = json.loads(bundle_bytes)
    if bundle.get('schemaVersion') != 1 or bundle.get('isDraft') is not False or len(bundle.get('documents', [])) != 12:
        raise ValidationError('Published offline policy bundle must contain twelve verified documents')
    if bundle_bytes != (root / 'PublicSite/generated/legal-documents.json').read_bytes():
        raise ValidationError('Website and shared offline text differ')
    return {'schemaVersion': 1, 'files': len(files), 'bytes': sum(v['bytes'] for v in files.values()), 'audit': report['audit'], 'offlineDocuments': 12, 'legalBundleSha256': hashlib.sha256(bundle_bytes).hexdigest(), 'reproducible': True, 'deployed': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--refresh-manifest', action='store_true', help='Record already-reviewed website changes; refuses private/unexpected files')
    args = parser.parse_args()
    try:
        if args.refresh_manifest:
            refresh_manifest(args.root)
        report = verify_export(args.root)
    except (OSError, ValueError) as error:
        parser.exit(2, str(error) + '\n')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
