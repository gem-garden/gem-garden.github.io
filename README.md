# Gem Garden public website

The English and Arabic website for Gem Garden, published by **GemGarden**. Player support: **gemgarden60@gmail.com**. Canonical website: **https://gem-garden.github.io/**.

This repository contains only the reviewed website source, lightweight public artwork/font copies and license notices, tests, and generated static pages. It does not contain the Unity game, backend implementation, native app registrations, signing material, private audits or the game's Git history.

## Pages

The source describes Gem Garden 1.8.0's offline release. Online accounts, Firebase, Unity Gaming Services, Game Center, analytics, real ads and real-money purchases remain disabled. The intended audience includes all ages; store age ratings have not yet been assigned. The page text does not claim a Kids Category or store certification.

| Page | English | العربية |
|---|---|---|
| Home | [/en/](https://gem-garden.github.io/en/) | [/ar/](https://gem-garden.github.io/ar/) |
| Privacy | [/en/privacy/](https://gem-garden.github.io/en/privacy/) | [/ar/privacy/](https://gem-garden.github.io/ar/privacy/) |
| Terms | [/en/terms/](https://gem-garden.github.io/en/terms/) | [/ar/terms/](https://gem-garden.github.io/ar/terms/) |
| Support | [/en/support/](https://gem-garden.github.io/en/support/) | [/ar/support/](https://gem-garden.github.io/ar/support/) |
| Data removal | [/en/account-deletion/](https://gem-garden.github.io/en/account-deletion/) | [/ar/account-deletion/](https://gem-garden.github.io/ar/account-deletion/) |
| Credits | [/en/credits/](https://gem-garden.github.io/en/credits/) | [/ar/credits/](https://gem-garden.github.io/ar/credits/) |

These are the configured routes; a local build or repository existence is not evidence that GitHub Pages is reachable. Publication and live-link acceptance are recorded separately by the repository owner.

## Build and test

Python 3.10 or newer is sufficient. No package installation, cloud account, credentials, Unity installation or backend is needed.

```sh
python3 Tools/build_public_site.py --release --output docs
python3 Tools/verify_public_export.py
python3 Tools/test_public_site.py
python3 -m http.server 8769 --bind 127.0.0.1 --directory docs
```

After a reviewed source change, regenerate `docs/`, then run `python3 Tools/verify_public_export.py --refresh-manifest` to update the reviewed file inventory before running the tests. That command still refuses unexpected/private files and checks reproducibility. It is not a replacement for reviewing the change.

CI runs the same local checks with read-only repository permissions and a commit-pinned checkout action. It does not deploy and uses no secrets. GitHub Pages is configured separately to publish **main → /docs**. See [deployment and maintenance](DEPLOYMENT.md).

## Editable source

- `PublicSite/content/legal-content.json`: current bilingual page text.
- `PublicSite/publisher.json`: current publisher, service state and verified publication facts.
- `PublicSite/site.css` and `PublicSite/assets/`: local responsive styles and reviewed optimized assets/notices.
- `PublicSite/generated/legal-documents.json`: the same text as `docs/legal-documents.json`, formatted for the game's offline reader.
- `PUBLICATION_MANIFEST.json`: reviewed public file paths, sizes, hashes and export provenance.

A separate, unverified Firebase policy template is retained for future authoring. It is not selected by this website and cannot pass its native-service release gates without configuration and acceptance. Public Pages verification additionally requires the current offline-only profile.

The site adds no scripts, analytics, cookies, forms or remote assets. GitHub's own security logging is disclosed in the privacy page. Game artwork remains copyrighted; public availability does not grant a new artwork license. Font and third-party component notices are included under `PublicSite/assets/licenses/` and linked from Credits.
