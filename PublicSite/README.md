# Website source

This directory contains reviewed English/Arabic text, publisher configuration, responsive styling, lightweight original artwork/font copies, license notices and static-site tests.

Build from the repository root:

```sh
python3 Tools/build_public_site.py --release --output docs
python3 Tools/verify_public_export.py
python3 Tools/test_public_site.py
```

`publisher.json` selects the current offline release. `publisher.firebase-template.json` and `content/firebase-rankings.json` are a separately reviewed but unconfigured future policy option; they do not activate any service or change the published profile.

`generated/legal-documents.json` is the same plain-text schema-version-1 bundle served from `docs/legal-documents.json`. Six page IDs are included in English and Arabic: `home`, `privacy`, `terms`, `support`, `account-deletion` and `credits`. Publication uses `docs/`; default builder output to `PublicSite/dist/` is only a local preview.

See [the website README](../README.md) and [deployment instructions](../DEPLOYMENT.md). No Unity, backend, private audit or native registration files are included in this repository.
