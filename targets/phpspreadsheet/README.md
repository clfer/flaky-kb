# PHPOffice/PhpSpreadsheet

Fork, ids and scan directory: `KNOWLEDGE.md` "This analysis". Upstream PR rules: `CHECKLIST.md`.

## Setup (2026-12-04)
- Target `master` (release branches are security-only).
- The environment `PhpSpreadsheet-fork` runs `composer install --prefer-source` without `phpstan/*`, whose lock entry has no git source.
- The scan reads the push, pull_request and merge_group runs of `main.yml`.
