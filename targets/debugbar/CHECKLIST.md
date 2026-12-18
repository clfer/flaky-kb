# fruitcake/laravel-debugbar PR checklist (for flaky-test fixes)

Each rule links to its source. **Re-verify before each PR**, and edit this file only when something changed (update the date).
Last verified: 2026-12-04 (dbg-01 fixer), against upstream `master` at 749dc18.

Cloud environment: `laravel-debugbar-fork`; its Part 2, extra hosts and variable names are in `targets/debugbar/laravel-debugbar-fork.sh` (`CLOUD.md` section 4).

## Upstream rules

| Rule | Source |
|---|---|
| **Target branch:** `master` (default branch; CI `push` runs only on master). Other heads (`3.x`, `2.4`, ...) are old release lines or feature branches. | `git ls-remote --symref https://github.com/fruitcake/laravel-debugbar HEAD`; `.github/workflows/*.yml` |
| **No PR template, no CONTRIBUTING file:** body is plain prose (problem, cause, fix). | `.github/` (FUNDING.yml, release-drafter.yml, stale.yml, workflows only), repo root (2026-12-04) |
| Commit/PR title: capitalized imperative sentence, no prefix, no trailing period (e.g. "Add waitForText for API ping in Debugbar test"). Maintainers squash-merge and append ` (#N)`. | `git log origin/master` (last 40 commits) |
| No CHANGELOG entry: maintainers write `CHANGELOG.md` ("Update CHANGELOG" commits). | `git log origin/master` |
| Code style: Laravel Pint (`pint.json`); a workflow fixes style on push. Don't reformat lines the fix doesn't touch. | `pint.json`, `.github/workflows/fix-code-style.yml` |
| Security issues: follow `SECURITY.md`, never a public PR. | `SECURITY.md` |
| No AI/LLM contribution policy found (no `AGENTS.md`/`CLAUDE.md`, nothing in `.github/`). | 2026-12-04 |
| Fork PRs need a maintainer's approval before CI runs ("fork-approval gates": 51 of 53 re-run attempts in 90 days). | discovery analyst, 2026-12-03 |

## Running tests locally

| Fact | Source |
|---|---|
| CI (Livewire Tests): `composer remove --dev --no-update larastan/larastan phpstan/phpstan-phpunit laravel/pint phpstan/phpstan-strict-rules shipmonk/phpstan-rules laravel/ai`, `composer require "livewire/livewire:^3\|^4" --no-update`, `composer update --prefer-stable --prefer-dist`, `vendor/bin/dusk-updater detect --auto-update`, `composer test` (= `vendor/bin/phpunit`). PHP 8.2-8.5. Restore `composer.json` before committing. | `.github/workflows/livewire-tests.yml`, `composer.json` scripts |
| Cloud session: environment `laravel-debugbar-fork` (allows `googlechromelabs.github.io` for `dusk-updater`); GitHub dists are 403 at the proxy, so install with `--prefer-source` (~6 min). One Dusk test: `vendor/bin/phpunit --filter <method> tests/<File>.php` (~5 s). | dbg-01, 2026-12-04 |
| Known unrelated failures: `testIsStorageOpenOnlyAllowsLocalAndPrivateIpsByDefault` data set #12 (`::ffff:192.168.1.10`, 5 tests). | dbg-01 full suite, 2026-12-04 |

## User rules (same as symfony, from `targets/symfony/CHECKLIST.md`)

| Rule | Source |
|---|---|
| Fix-branch commits keep `Co-Authored-By: Claude …` but must NOT carry `Claude-Session:`. Check before the PR; if one is present, ask the user before amending and force-pushing. | user decision 2026-11-21 |
| Commit author/committer = `Clément FERRIER <6459155+clfer@users.noreply.github.com>`, unsigned (`--no-gpg-sign`). Check `git log origin/master..<branch> --format='%an <%ae> \| %cn <%ce> \| %G?'` (expect `N`). | user decisions 2026-11-22/23 |
| Sessions don't open upstream PRs: put a prefilled compare URL `https://github.com/fruitcake/laravel-debugbar/compare/master...clfer:laravel-debugbar-fork:<branch>?expand=1&title=…&body=…` in the board record's `draft_link` (record `dbg-NN`, `repo` fruitcake/laravel-debugbar, `fork_repo` clfer/laravel-debugbar-fork). The user opens it. | `targets/symfony/CHECKLIST.md` "How a PR gets opened from here"; PROTOCOL.md section 0 |
