# guzzle PR checklist (for flaky-test fixes)

Each rule names its source. Paths are in `guzzle/guzzle` on `8.6` (tip `d55f64a`, 2026-12-01; fork `clfer/guzzle-fork`). PR numbers are guzzle/guzzle PRs, read with the GitHub connector on 2026-12-04. **Re-verify before each PR**; edit this file only when something changed (update the date).
Last verified: 2026-12-04 (guzzle coordinator v1, stack setup).

Cloud environment: `guzzle-fork`; its Part 2, extra hosts and variable names are in `targets/guzzle/guzzle-fork.sh` (`CLOUD.md` section 4).

## Branches
| Rule | Source |
|---|---|
| **Target `8.6`** (latest, PHP >=7.4,<8.7): fork from `8.6`, PR back from a fix branch. `7.17` is maintenance (PHP >=7.2.5,<8.7); `6.5` is end of life. | `README.md` "Version Guidance"; default branch `8.6` |
| A fix that applies to `7.17` too gets its own PR there; the maintainer opens such pairs and cross-references them in the bodies (e.g. #4104 on 8.6 / #4103 on 7.17, #3819 / #3820 for a flaky test). Ask the user before opening a `7.17` counterpart. | merged PRs #4103, #4104, #3819, #3820 |
| `8.7` and `9.0` are the next minor and major branches; `8.6` is merged up into them (#4089 fixes a merge of `8.6` into `9.0`). Don't target them unless the flake exists only there. | branch list (`git ls-remote`, 2026-12-04); PRs #4085, #4089 |

## PR text and commit
| Rule | Source |
|---|---|
| No PR template. Body = prose: the failing job (workflow, PHP version, OS) and message, the mechanism, why it is rare, how it was reproduced, what the change does and why the guarded regression is still caught. Code names in backticks. | `.github/` has no template; maintainer flaky fixes #3994, #3815, #3819 |
| Title: plain imperative sentence, code names in backticks (e.g. "Time only the attach in the ticking delayed request test", "Fix flaky stream handler timeout tests on slow CI runners"). | merged PRs #3994, #3815, #4104 |
| The maintainer (GrahamCampbell) already fixes flaky tests himself; outside PRs are often replaced by his own (#4093 → #4104, with credit) or left open (#4092, #4094). **Before a fix: search for an upstream fix of the same test** (e.g. `testDelayedRequestAttachesBeforeSiblingSelectTimeoutWhenTicking` was fixed by #3994 on 2026-10-25). | PRs #4093, #4104, #4092, #4094, #3994 |
| `CHANGELOG.md`: "Changes in behavior" need an entry in the unreleased section. Test-only fixes change no behavior: no entry (#3994, #3815 added none). | `AGENTS.md` line 55; PRs #3994, #3815 |
| Code: compatible with PHP 7.4; explicit character list for `trim()`/`ltrim()`/`rtrim()`; strict `preg_*` result checks; no locale-sensitive case functions (`strtolower()` etc.); and the other `AGENTS.md` "Code and tooling" rules. | `AGENTS.md` "Code and tooling" |
| PHPStan and PHP-CS-Fixer run only under PHP 7.4.x (`composer bin phpstan update`, `composer bin php-cs-fixer update`); the container has PHP 8.3, so CI checks them on the PR. | `AGENTS.md` lines 5-7; `.github/workflows/static.yml` |
| Markdown and PHPDoc prose wrapped at 80 columns, no em dashes. | `AGENTS.md` "Documentation" |
| cURL handler or connection-reuse changes: read `docs/contributing/curl-connection-reuse.md` first. | `AGENTS.md` "Contributor references" |

## Building and testing locally
| Rule | Source |
|---|---|
| Install: the `guzzle-fork` environment's setup script seeds Composer's cache for `guzzle/client-integration-tests` (dist-only, 403 behind the proxy) and runs `composer install --prefer-source` with `COMPOSER_ROOT_VERSION=8.6.x-dev`. | environment setup script; KNOWLEDGE.md key Cloud facts |
| Run: `./vendor/bin/http_test_server &` (Node 22), then `./vendor/bin/phpunit`; `tests/bootstrap.php` also starts the guzzle test server. Narrow with the test file and `--filter`. | `.github/workflows/ci.yml` steps "Start test servers", "Run tests"; `tests/bootstrap.php` |
| Unset the session's proxy variables when running tests: with them set, two `CurlFactoryTest` proxy tests fail every run (local only). | KNOWLEDGE.md key Cloud facts (2026-12-04) |
| CI matrix: Linux PHP 7.4-8.6 plus a lowest-deps job (PHP 7.4, `--prefer-lowest`), Windows (`windows-2025`) PHP 7.4-8.6. Timing tests fail mostly on Windows and slow runners. | `.github/workflows/ci.yml` jobs `build-lowest-version`, `build`, `build-windows` |
| Windows-only flakes: reproduce on the fork's Windows runners (KNOWLEDGE.md key Windows repro); Actions must be enabled on `clfer/guzzle-fork` first (not checked yet). | KNOWLEDGE.md key Windows repro |

## User rules (from targets/symfony/CHECKLIST.md, apply to every stack)
| Rule | Source |
|---|---|
| Commit author and committer = `Clément FERRIER <6459155+clfer@users.noreply.github.com>`; unsigned (`--no-gpg-sign`); check `git log upstream/8.6..<branch> --format='%an <%ae> \| %cn <%ce> \| %G?'` (expect `N`). The `guzzle-fork` environment sets them (`GIT_AUTHOR_*`/`GIT_COMMITTER_*`). | user decisions 2026-11-22/23 |
| Keep the `Co-Authored-By: Claude` trailer; no `Claude-Session:` line. | user rules (`~/.claude/CLAUDE.md` "Git") |
| The user opens the upstream PR from a prefilled compare link in the board record's `draft_link`: `https://github.com/guzzle/guzzle/compare/8.6...clfer:guzzle-fork:<branch>?expand=1&title=…&body=…`. | targets/symfony/CHECKLIST.md "How a PR gets opened from here"; PROTOCOL.md section 0 |
