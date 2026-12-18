# PhpSpreadsheet PR checklist (for flaky-test fixes)

Each rule names its source. Paths are in `PHPOffice/PhpSpreadsheet` on `master` (tip `136fb89`, 2026-12-01; fork `clfer/PhpSpreadsheet-fork`). **Re-verify before each PR**; edit this file only when something changed (update the date).
Last verified: 2026-12-04 (phpspreadsheet coordinator v1, stack setup).

Cloud environment: `PhpSpreadsheet-fork`; its Part 2, extra hosts and variable names are in `targets/phpspreadsheet/PhpSpreadsheet-fork.sh` (`CLOUD.md` section 4).

## Branches
| Rule | Source |
|---|---|
| **Target `master`**: fork from `master`, PR back from a fix branch. Tagged releases come from `master` only. | `CONTRIBUTING.md` lines 5-6 and "How to release" note |
| `3.10.x` gets security patches only, for a very limited time; `2.4.x`, `2.1.x`, `1.30.x` get no further updates. Failures seen only there are out of scope (the scan marks them so). | `CONTRIBUTING.md` "How to release" note |
| PHP minimum 8.2 (supported until 2027-06-30); the code must work on every supported version (`composer versions`). | `README.md` "PHP Version Support"; `CONTRIBUTING.md`; `composer.json` `require.php` |

## PR text and commit
| Rule | Source |
|---|---|
| One discrete fix per PR; don't bundle. | `CONTRIBUTING.md` |
| Body = `.github/PULL_REQUEST_TEMPLATE.md`: tick the type (test-only fixes: "additional unit tests", or a custom "rework unit test" line as in #4985), the checklist, and fill "Why is this change needed?". A bugfix with no issue: the template asks to open one; maintainer test-only PRs had none (#4985, #5052). | `.github/PULL_REQUEST_TEMPLATE.md`; merged PRs #4985, #5052 (`search/issues` 2026-12-04) |
| Title: plain descriptive sentence, no branch prefix (e.g. "Google Is Messing Up a Test with Redirects", "Recently Added Test Needs Tweak for Windows"). | merged PRs #4985, #5052, #5108 |
| Commit message explains **why** the change is made. | `.github/PULL_REQUEST_TEMPLATE.md` checklist |
| CHANGELOG.md: short summary + PR link under `## TBD - <next>` → `### Fixed`. Test-only PRs differ (#5052 ticked it, #4985 didn't): add one unless the change touches tests only, and say so in the body. | `.github/PULL_REQUEST_TEMPLATE.md`; `CHANGELOG.md` head |
| Code style: `composer style` (phpcs + php-cs-fixer dry run), `composer fix`; all changes validated by `composer check` (phpdoc types, phpcs, PHPCompatibility, php-cs-fixer, phpstan, phpunit). phpstan is not installed in the `PhpSpreadsheet-fork` environment (no source in `composer.lock`): CI checks it on the PR. | `CONTRIBUTING.md`; `composer.json` `scripts`; `.github/workflows/main.yml` jobs `php-cs-fixer`, `phpcs`, `versions`, `phpstan` |
| Tests: assertions in the test itself, not an abstract parent; own `setUp()`/`tearDown()`; reset any global setting (locale, Compatibility Mode) in `tearDown()`; `ExcelError` helpers for Excel error values; happy and unhappy paths in separate tests. | `CONTRIBUTING.md` "Unit Tests" |

## Building and testing locally
| Rule | Source |
|---|---|
| Install: the `PhpSpreadsheet-fork` environment's setup script runs `composer install --prefer-source` without `phpstan/*` (GitHub zip downloads are 403 behind the session proxy). By hand: the same command, with `phpstan/*` removed from `composer.json` for the install. | the environment's setup script (not versioned yet, `targets/phpspreadsheet/PhpSpreadsheet-fork.sh`); KNOWLEDGE.md "This analysis" |
| Run: `vendor/bin/phpunit --display-incomplete --display-skipped --display-deprecations --display-errors --display-notices --display-warnings`; narrow with the test file and `--filter`. | `.github/workflows/main.yml` job `test` |
| CI matrix: Linux PHP 8.2-8.6 (+ nightly experimental) with locales `language-pack-fr`, `language-pack-de`, `de_DE@euro`; Windows (`windowsci`) PHP 8.5, 8.6 (+ nightly); coverage job PHP 8.4. Some locale tests need those locales installed. | `.github/workflows/main.yml` jobs `test`, `windowsci`, `coverage` |
| Network tests: `WebServiceTest` (https cases) and `URLImageTest` skip when `SKIP_URL_IMAGE_TEST=1`; the session proxy may block their hosts, so a local "pass" can be a skip: check `--display-skipped`. | `tests/PhpSpreadsheetTests/Calculation/Functions/Web/WebServiceTest.php:34`; `tests/PhpSpreadsheetTests/Reader/Xlsx/URLImageTest.php:24` |
| Windows-only flakes (e.g. `Web\ServerTest`): reproduce on the fork's Windows runners (KNOWLEDGE.md key Windows repro); Actions must be enabled on `clfer/PhpSpreadsheet-fork` first (not checked yet). | KNOWLEDGE.md key Windows repro |

## User rules (from targets/symfony/CHECKLIST.md, apply to every stack)
| Rule | Source |
|---|---|
| Commit author and committer = `Clément FERRIER <6459155+clfer@users.noreply.github.com>`; unsigned (`--no-gpg-sign`); check `git log upstream/master..<branch> --format='%an <%ae> \| %cn <%ce> \| %G?'` (expect `N`). The `PhpSpreadsheet-fork` environment sets them (`GIT_AUTHOR_*`/`GIT_COMMITTER_*`). | user decisions 2026-11-22/23 |
| Keep the `Co-Authored-By: Claude` trailer; no `Claude-Session:` line. | user rules (`~/.claude/CLAUDE.md` "Git") |
| The user opens the upstream PR from a prefilled compare link in the board record's `draft_link`: `https://github.com/PHPOffice/PhpSpreadsheet/compare/master...clfer:PhpSpreadsheet-fork:<branch>?expand=1&title=…&body=…`. | targets/symfony/CHECKLIST.md "How a PR gets opened from here"; PROTOCOL.md section 0 |
