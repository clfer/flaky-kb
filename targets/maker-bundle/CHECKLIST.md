# symfony/maker-bundle PR checklist (for flaky-test fixes)

Each rule links to its source. **Re-verify before each PR**, and edit this file only when something changed (update the date).
Last verified: 2026-11-28 (maker-bundle coordinator), against upstream `1.x` at 713997f (`clfer/maker-bundle-fork` `1.x` is identical).

Cloud environment: `maker-bundle-fork`; its Part 2, extra hosts and variable names are in `targets/maker-bundle/maker-bundle-fork.sh` (`CLOUD.md` section 4).

## Upstream rules

| Rule | Source |
|---|---|
| Follow the Symfony contribution guidelines (commit/PR conventions as for symfony/symfony; see `targets/symfony/CHECKLIST.md` for the general ones that apply: change only the files the fix needs, no draft PR unless the repo accepts it, no CHANGELOG entry for test-only changes). | `CONTRIBUTING.md` (links https://symfony.com/doc/current/contributing/index.html) |
| **One maintained branch: `1.x`.** Target it. Other upstream heads (`feature/make-webauthn`, `security/validate-maker-options`) are topic branches. | `git ls-remote --heads https://github.com/symfony/maker-bundle` (2026-11-28); CI triggers on push to `1.x` only (`.github/workflows/ci-linux.yaml`) |
| **No PR template** in `.github/` (only `workflows/`). Body: explain the problem, root cause and fix in plain prose; mention any break. | `git ls-tree upstream/1.x .github` (2026-11-28); `CONTRIBUTING.md` "Prefer non-breaking changes, and document any break in the PR" |
| Commit/PR title: `[make:<command>] Capitalized imperative sentence`, no trailing period; a non-maker change has no prefix (e.g. "Run PHPStan against Symfony 8.2"). Merge commits are `bug|feature|minor|tidy #N … (author)`, added by the merger. | `git log upstream/1.x` (last 25 commits) |
| Every maker must work with `--no-interaction`; never keep a value on a property; errors are `RuntimeCommandException`; booleans are `VALUE_NONE` options. Add a non-interactive happy path per option. Windows: double quotes in test arguments. | `AGENTS.md`, `CONTRIBUTING.md` "Non-interactive makers" |
| Templates are a public contract: don't rename/move templates or change their variables without saying so in the PR. | `CONTRIBUTING.md` "Avoid breaking template compatibility" |
| CS: `tools/php-cs-fixer/vendor/bin/php-cs-fixer fix` (install with `composer update --working-dir=tools/php-cs-fixer`). Static analysis: `tools/phpstan/vendor/bin/phpstan` (after `composer update` in the root, `tools/phpstan`, `tools/phpstan/includes`). | `CONTRIBUTING.md` "Static Analysis", "Style Checking"; `ci-static-analysis.yaml` |
| fabbot runs on PRs (style/headers); fix what it reports. | `.github/workflows/fabbot.yml` |

## Running tests locally

| Fact | Source |
|---|---|
| `composer install`, then `./vendor/bin/simple-phpunit` (PHPUnit 9.6 via `SYMFONY_PHPUNIT_VERSION`; CI also runs 11.5 on PHP 8.5). Suites: `makers` (`tests/Maker`, slow: generated apps) and `utils` (the rest). Filter one test: `./vendor/bin/simple-phpunit tests/Maker/MakeWebhookTest.php --filter 'it_makes_webhook_not_final'`. | `CONTRIBUTING.md` "Running Tests"; `phpunit.xml.dist`; `ci-linux.yaml` |
| **Generated-app functional tests** (`tests/Maker/*`): each case clones a cached `composer create-project symfony/skeleton` flex app (under `tests/tmp/cache/flex_project<version>`), requires packages, then runs `php bin/console make:…` in a `MakerTestProcess`. Needs network to Packagist/GitHub. Symfony version from `SYMFONY_VERSION` (CI matrix: `7.4.*`, `^8`, `8.*`). | `src/Test/MakerTestEnvironment.php`; `ci-linux.yaml` |
| **Env vars** (set in `phpunit.xml.dist` or the shell): `MAKER_PROCESS_TIMEOUT` (seconds for every test process; `null` disables it for step debugging; unset = Symfony Process default 60 s), `MAKER_TEST_DUMP_OUTPUT` (dump a maker's CLI output), `MAKER_SKIP_MERCURE_TEST` (skip the Mercure broadcast entity test; needs the `dunglas/mercure` service on :1337, see `docker-compose.yml`), `MAKER_SKIP_PANTHER_TEST` (skip Panther tests; need Chrome), `MAKER_TEST_WINDOWS` (skips Windows-incompatible cases), `MAKER_DISABLE_FILE_LINKS`, `TEST_DATABASE_DSN` (default SQLite). | `phpunit.xml.dist`; `src/Test/MakerTestProcess.php:54`; `tests/Maker/MakeEntityTest.php:40`, `MakeTestTest.php:122`, `MakeControllerTest.php:173`; `src/Util/MakerFileLinkFormatter.php:39` |
| Pitfall (to verify): these flags are read with `getenv()` truthiness, so `phpunit.xml.dist`'s `value="false"` is a non-empty string and may count as set. Set them in the shell (`MAKER_SKIP_PANTHER_TEST=1` or unset) rather than trusting the XML value. | `phpunit.xml.dist`; `getenv()` calls above |
| Windows CI: one job, PHP 8.2, highest deps, `MAKER_SKIP_MERCURE_TEST=1`, `MAKER_SKIP_PANTHER_TEST=1`, `MAKER_TEST_WINDOWS=1`, `MAKER_DISABLE_FILE_LINKS=1`, `core.autocrlf input`, SQLite via choco. Linux CI: PHP 8.4 × {7.4.*, ^8} highest, PHP 8.2 + 7.4.* lowest, PHP 8.5 + 8.* highest with PHPUnit 11.5; Mercure service container. | `.github/workflows/ci-windows.yaml`, `ci-linux.yaml` |

## User rules
Shared by every stack (author, unsigned commits, trailer, PR footer, the user opens the PR from the board's `draft_link`): `PROTOCOL.md` section 1 steps 6 to 7, with the values in `KNOWLEDGE.md` "This analysis" and "PR text". For this stack:
- Compare link: `https://github.com/symfony/maker-bundle/compare/1.x...clfer:maker-bundle-fork:<branch>?expand=1&title=…&body=…`.
- Draft PRs: no upstream rule found (searched `CONTRIBUTING.md`, `.github/` 2026-11-28); open as a normal PR.
