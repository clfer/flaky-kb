# Laravel framework PR checklist (for flaky-test fixes)

Each rule names its source. Paths are in `laravel/framework` on branch `13.x` (fork `clfer/framework-fork`), docs from `laravel/docs` branch `13.x` (tip `dbb3ba7`, 2026-12-01; read from GitHub because `laravel.com` is blocked by the session proxy). **Re-verify before each PR**; edit this file only when something changed (update the date).
Last verified: 2026-12-04 (laravel coordinator v2, stack setup).

Cloud environment: `framework-fork`; its Part 2, extra hosts and variable names are in `targets/laravel/framework-fork.sh` (`CLOUD.md` section 4).

## Branches
| Rule | Source |
|---|---|
| Maintained branches: `13.x` (bug fixes until Q3 2027), `master` (upcoming 14.x). `12.x` gets security fixes only since 2026-08-13; `11.x` and older are out of support. | `laravel/docs` `releases.md` "Support Policy"; `git ls-remote --heads` 2026-12-04 |
| **Target `13.x`** for bug fixes, test fixes included. Never `master` unless the code exists only there. | `laravel/docs` `contributions.md` "Which Branch?"; `.github/PULL_REQUEST_TEMPLATE.md` |
| A flake seen only on `master` (PR titles `[14.x]`) targets `master`. | `contributions.md` "Which Branch?" |

## PR text and commit
| Rule | Source |
|---|---|
| **The PR description must be written entirely by the contributor; PRs with AI-generated descriptions are closed.** Mass-opened AI-generated PRs are closed and the account may be blocked. So the prefilled compare link carries the title only, plus the fixer's notes in the board record for the user to rewrite; the user writes the body. User decision 2026-12-04: go, the user writes each body; open few PRs, at a slow pace. | `contributions.md` "AI-Generated Contributions" |
| Title prefix: target branch in brackets, e.g. `[13.x] Fix flaky …` (precedent: #62188 `[9.x] Fix flaky faker locale test`, #62443 `[13.x] Speed up slow tests`). | merged PRs, `search/issues` 2026-12-04 |
| Body: descriptive title, thorough description, tests; describe the benefit and why nothing existing breaks. A PR without these is closed. Drop the `<!-- -->` template comment. | `.github/PULL_REQUEST_TEMPLATE.md`; `contributions.md` "Bug Reports" |
| Ready for review only, never draft: drafts are not reviewed and are closed after a few days. | `contributions.md` "Bug Reports" |
| Code style: PSR-2/PSR-4; StyleCI fixes style after merge, so no style-only churn. `pint.json` is in the repo for local checks. | `contributions.md` "Coding Style", "StyleCI"; `pint.json` |
| **No `Co-Authored-By: Claude` trailer** and no `Claude-Session:` line in laravel commits (overrides the user's general trailer rule). | user decision 2026-12-04, given the AI policy above |
| Change only what the fix needs. | `contributions.md` "AI-Generated Contributions" (review burden); KNOWLEDGE.md key PR text |

## Building and testing locally
| Rule | Source |
|---|---|
| PHP `^8.3` (container has 8.3.6); PHPUnit `^11.5.50 \|\| ^12.5.8 \|\| ^13.0.3`; `orchestra/testbench-core` for integration tests. | `composer.json` lines 21, 86, 90 |
| CI matrix: PHP 8.3-8.5 × PHPUnit 11.5/12.5/13.0 × prefer-lowest/prefer-stable, on `ubuntu-26.04` and `windows-2025`; experimental PHP 8.6 + PHPUnit 13.3. Install: `composer update --<stability> --prefer-dist --with="phpunit/phpunit:~<v>"`. | `.github/workflows/tests.yml` lines 24-84, 104-145 |
| Run: `vendor/bin/phpunit --display-deprecation --fail-on-deprecation --no-coverage` (Linux prefer-stable); Windows: `vendor/bin/phpunit --no-coverage`. Narrow with `--filter`, then the class's file. | `.github/workflows/tests.yml` lines 84, 145 |
| Linux tests use services (Memcached 1.6, MySQL 9.7, Redis 7.0, DynamoDB local): start them with Docker (`dockerd &`, KNOWLEDGE.md key Cloud facts) or `docker-compose.yml`. Other suites: `databases.yml`, `queues.yml`, `redis.yml`, `facades.yml`, `static-analysis.yml`. | `.github/workflows/tests.yml` lines 28-50; `docker-compose.yml` (same four services) |
| Windows-only flakes (e.g. `CommandSchedulingTest`): reproduce on the fork's Windows runners (KNOWLEDGE.md key Windows repro); Actions are enabled on `clfer/framework-fork` (user, 2026-12-04). | KNOWLEDGE.md key Windows repro |

## User rules (from targets/symfony/CHECKLIST.md, apply to every stack)
| Rule | Source |
|---|---|
| Commit author and committer = `Clément FERRIER <6459155+clfer@users.noreply.github.com>`; unsigned (`--no-gpg-sign`); check `git log upstream/13.x..<branch> --format='%an <%ae> \| %cn <%ce> \| %G?'` (expect `N`). | user decisions 2026-11-22/23 |
| No `Claude-Session:` line; no `Co-Authored-By` either (see above). | user decisions 2026-11-21, 2026-12-04 |
| The user opens the upstream PR from a prefilled compare link in the board record's `draft_link`: `https://github.com/laravel/framework/compare/13.x...clfer:framework-fork:<branch>?expand=1&title=…` (no `body`, so no PR footer either (KNOWLEDGE.md key PR text); see the AI rule above). | targets/symfony/CHECKLIST.md "How a PR gets opened from here"; PROTOCOL.md section 0 |
