# Livewire PR checklist (for flaky-test fixes)

Each rule names its source. Paths are in `livewire/livewire` on branch `4.x` (fork `clfer/livewire-fork` at upstream `e8ffabe`, 2026-12-01). **Re-verify before each PR**; edit this file only when something changed (update the date).
Last verified: 2026-12-04 (livewire coordinator, stack setup).

Cloud environment: `livewire-fork`; its Part 2, extra hosts and variable names are in `targets/livewire/livewire-fork.sh` (`CLOUD.md` section 4).

## Branches
| Rule | Source |
|---|---|
| Branches: `4.x` (default), `main`, `3.x` (also `1.x`, `2.x`). Merged PRs since 2026-09-01: 70 on `4.x`, 20 on `main` (mostly `[main] Carry … from 4.x` / `Sync …`). Maintainers port fixes themselves (`[3.x] Backport …`, `[main] Carry …`). | `git ls-remote --heads` 2026-12-04; `search/issues` `is:merged base:<b>` 2026-12-04 |
| **Target `4.x`** for a test fix, from a feature branch of the fork: "Main branch PR's will be closed" refers to the head branch ("commit your changes to a separate branch (avoid using `main`)"). | `.github/PULL_REQUEST_TEMPLATE.md` 2️⃣; `docs/contribution-guide.md` "Preparing your pull request branch" |
| CI on a PR (`Test PRs`): JS tests, Unit (PHP 8.4/8.5 × Laravel 11/12/13), Browser in 3 shards per PHP × Laravel, Legacy browser jobs. Push to `4.x` runs `Test 4.x` (adds Legacy: PHP 8.1-8.5 × Laravel 10-13). | `.github/workflows/test-prs.yml`, `test-4.x.yml` |
| **Browser shards retry inside the job:** `vendor/bin/phpunit <files> \|\| vendor/bin/phpunit <files> --order-by=defects --stop-on-failure`. A first-pass failure that passes on the retry leaves the job green, so a failed run means the test failed twice. | `test-prs.yml` lines 206-207 |
| Existing maintainer workaround for a known flaky: `SupportFileUploads\BrowserTest::test_can_cancel_an_upload` is skipped unless `FORCE_RUN=1`, and CI runs it alone with the same `\|\|` retry. Shows retries/skips are accepted there; a root-cause fix is still preferred. | `src/Features/SupportFileUploads/BrowserTest.php` line 70; `test-prs.yml` line 213 |

## PR text and commit
| Rule | Source |
|---|---|
| Body answers the template's five questions (wanted/needed? own branch? one change only? tests included (required)? thorough description with small code snippets). For a flaky-test fix, "tests" = the fixed test plus the evidence (CI runs, local repro). | `.github/PULL_REQUEST_TEMPLATE.md`; `docs/contribution-guide.md` "Submitting your pull request" |
| One fix per PR ("Does it contain multiple, unrelated changes? Please separate the PRs out."). | `.github/PULL_REQUEST_TEMPLATE.md` 3️⃣ |
| Maintainer review standard: the test must isolate the root cause and fail without the fix (prove it by stashing the fix and re-running); names must be self-evident. For a flaky fix, show the failure rate before and after (repeated runs), since "fails without the fix" is probabilistic. | `.claude/skills/review-pr/SKILL.md` steps on tests (lines 68-80); `.claude/rules/reviewing-prs.md` |
| **Never commit `dist/`** (built in CI). If JS changed, `npm run build` locally only to test. | `CLAUDE.md` "Build JS assets"; `.claude/rules/general.md` |
| JS style: no semicolons, `let` (no `const`). | `CLAUDE.md` "Code Patterns" |
| Title: maintainers use `[4.x] …` for branch-specific work; plain titles are common too. Use `[4.x] Fix flaky <Feature> browser test` style. | merged PR titles, `search/issues` 2026-12-04 |
| No upstream rule on AI credit found (repo ships its own `.claude/` rules and skills). The user's general rule applies: keep `Co-Authored-By: Claude`, no `Claude-Session:` line. | `CLAUDE.md`, `.claude/rules/*`, `.github/*` read 2026-12-04; user CLAUDE.md |
| Opening a PR is an outward action: the user opens it. Push only to the fork (`origin` = clfer/livewire-fork), never to upstream. | PROTOCOL.md section 0 "PR links"; targets/symfony/CHECKLIST.md "How a PR gets opened from here" |

## Building and testing locally
| Rule | Source |
|---|---|
| Setup: `composer setup` = `composer install`, `npm install`, `dusk-updater detect --auto-update`, `npm run build`. In the `livewire-fork` cloud environment, `composer install --prefer-source` is done by the setup script (GitHub archives are 403 through the proxy, KNOWLEDGE.md section 6b); run `npm install`, `vendor/bin/dusk-updater detect --auto-update --no-interaction` (hosts `googlechromelabs.github.io`, `storage.googleapis.com` allowed) and `npm run build` yourself. Container: PHP 8.3 with all CI extensions, Node 22, `/usr/bin/google-chrome`. | `composer.json` `scripts.setup`; environment check 2026-12-04 |
| **Never run the full browser suite.** One test: `composer test:browser -- --filter="<test>"`; legacy: `vendor/bin/phpunit --testsuite LegacyBrowser --filter "<test>"`; unit: `composer test:unit -- --filter "<test>"`. | `CLAUDE.md` "Testing"; `phpunit.xml.dist` testsuites |
| Headless is the default (`tests/TestCase.php` line 20: headed only with `DUSK_HEADLESS_DISABLED=true`). The docs' "headed by default" is outdated. | `tests/TestCase.php`; `docs/contribution-guide.md` "Running the tests" |
| Timing flakes: inject the delay at the suspected point (Fixer protocol step 2); repeated filtered runs and CPU load only confirm. Send output to a file. Say if it only reproduces on CI. | PROTOCOL.md section 1, KNOWLEDGE.md section 4 |
| Before committing, check the branch (`git branch`). | `.claude/rules/general.md` |

## User rules (from targets/symfony/CHECKLIST.md, apply to every stack)
| Rule | Source |
|---|---|
| Commit author and committer = `Clément FERRIER <6459155+clfer@users.noreply.github.com>`; unsigned (`--no-gpg-sign`); check `git log upstream/4.x..<branch> --format='%an <%ae> \| %cn <%ce> \| %G?'` (expect `N`). | user decisions 2026-11-22/23 |
| No draft PRs; PR stages per PROTOCOL.md "PR stages". The user opens the upstream PR from a prefilled compare link in the board record's `draft_link`: `https://github.com/livewire/livewire/compare/4.x...clfer:livewire-fork:<branch>?expand=1&title=…&body=…`. | targets/symfony/CHECKLIST.md "How a PR gets opened from here"; PROTOCOL.md section 0 |

## Open questions
- Do maintainers take flaky-test fixes from outside contributors, or prefer the `||` retry they already have? Template 1️⃣ asks whether a discussion was opened first. Decide per fix with the user.
