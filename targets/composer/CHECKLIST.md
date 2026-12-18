# composer/composer PR checklist (for flaky-test fixes)

Each rule links to its source. **Re-verify before each PR**, and edit this file only when something changed (update the date).
Last verified: 2026-12-03 (cmp fixer), against upstream `main` at e9fcd9b (`clfer/composer-fork` `main` is identical).

## Upstream rules

| Rule | Source |
|---|---|
| **Target branch:** bug fixes go to the oldest branch where the fix applies, otherwise `main`. Maintained heads: `main` and `2.2` (LTS); the others are dependabot branches. A test that doesn't exist on `2.2` (e.g. anything about `audit`) targets `main`. | `.github/pull_request_template.md`; `git ls-remote --heads https://github.com/composer/composer` (2026-12-03) |
| **PR template** is only that branch reminder (an HTML comment): no required sections. Body: problem, root cause, fix in plain prose. | `.github/pull_request_template.md` |
| Fork, feature branch, pull request. Code follows PSR-2; php-cs-fixer config is `.php-cs-fixer.php`. **No CS-only PRs**: don't reformat lines the fix doesn't touch. | `.github/CONTRIBUTING.md` "Contributing policy", "Coding Style Fixes" |
| Commit/PR title: plain capitalized imperative sentence, no prefix, no trailing period (e.g. "Validate installed.php before plugin loaders make InstalledVersions read it"). Maintainers squash-merge and append ` (#N)`. | `git log upstream/main` (last 40 commits) |
| No CHANGELOG entry: `CHANGELOG.md` is written by maintainers at release time ("Update changelog" commits), and only lists user-facing changes. | `git log upstream/main`; `CHANGELOG.md` |
| Security issues go to security@packagist.org, never a public PR. | `.github/CONTRIBUTING.md` "Security Reports" |
| No AI/LLM contribution policy found (searched `.github/`, root files, no `AGENTS.md`/`CLAUDE.md`). | 2026-12-03 |
| Draft PRs: no rule found; open as a normal PR, like symfony/symfony. | searched `.github/` 2026-12-03 |

## Running tests locally

| Fact | Source |
|---|---|
| `composer install`, then `vendor/bin/simple-phpunit` (symfony/phpunit-bridge, PHPUnit 9.6). One class: `vendor/bin/simple-phpunit tests/Composer/Test/Command/AuditCommandTest.php`. Groups `slow` and `legacy` are excluded by default. | `.github/CONTRIBUTING.md` "Installation from Source"; `phpunit.xml.dist` |
| CI: `vendor/bin/simple-phpunit --verbose`, one process; setup-php with `extensions: intl, zip`; PHP 7.2-8.6, ubuntu/windows/macOS, deps `locked`/`highest`/`lowest`. Skipped-test messages appear in failed-run logs: don't read a skip reason as a failure (cmp-01). PHPStan: `composer phpstan`. | `.github/workflows/continuous-integration.yml`, `phpstan.yml` |
| Command tests use `TestCase::initTempComposer()`: with a `repositories` key it adds `packagist.org: false`; without one, packagist.org stays enabled and the command may hit the network. | `tests/Composer/Test/TestCase.php:150-178` |
| Cloud-session workarounds (local only, never committed): run as root with `COMPOSER_ALLOW_SUPERUSER=1` (else a root warning breaks output assertions); GitHub dist zipballs fail at the proxy, so `composer config -g preferred-install source`; `phpstan/phpstan` has no git source, so drop `phpstan/*` from `composer.json`/`composer.lock` for the install and restore both files afterwards. | cmp-02, 2026-12-03 |

## User rules (same as symfony, from `targets/symfony/CHECKLIST.md`)

| Rule | Source |
|---|---|
| Fix-branch commits keep `Co-Authored-By: Claude …` but must NOT carry `Claude-Session:`. Check before the PR; if one is present, ask the user before amending and force-pushing. | user decision 2026-11-21 |
| Commit author/committer = `Clément FERRIER <6459155+clfer@users.noreply.github.com>`, unsigned (`--no-gpg-sign`). Check `git log upstream/main..<branch> --format='%an <%ae> | %cn <%ce> | %G?'` (expect `N`). | user decisions 2026-11-22/23 |
| Sessions don't open upstream PRs: put a prefilled compare URL `https://github.com/composer/composer/compare/main...clfer:composer-fork:<branch>?expand=1&title=…&body=…` in the board record's `draft_link` (record `cmp-NN`, `repo` composer/composer, `fork_repo` clfer/composer-fork). The user opens it. | `targets/symfony/CHECKLIST.md` "How a PR gets opened from here"; PROTOCOL.md section 0 |
