# Symfony UX PR checklist (for flaky-test fixes)

Each rule names its source. Paths are in `symfony/ux` on branch `3.x` (upstream tip `e12c89b`, 2026-11-28). **Re-verify before each PR**; edit this file only when something changed (update the date).
Last verified: 2026-11-28 (ux coordinator, stack setup).

Cloud environment: `ux-fork`; its Part 2, extra hosts and variable names are in `targets/ux/ux-fork.sh` (`CLOUD.md` section 4).

## Branches
| Rule | Source |
|---|---|
| Maintained branches: `2.x` and `3.x` (`1.x`, `2.9.x` are not maintained). Merge-up runs 2.x -> 3.x. | `.agents/skills/merge-up/SKILL.md` step 1a; `git ls-remote --heads` 2026-11-28 |
| **Target `3.x`** for bug fixes and test fixes. `2.x` only receives security fixes (`security-triage` skill). A PR against 2.x for anything else gets retargeted. | `.agents/skills/pr-authoring/SKILL.md` "Before writing code"; `pr-review-merge-prep/SKILL.md` line 20; PR template comment |
| 3.x: PHP >= 8.4, PHPUnit 11/12, test metadata as **attributes** (`#[Group(...)]`, `#[DataProvider(...)]`); doc-comment metadata is ignored, so a `@group` tag silently does nothing. | `AGENTS.md`; `merge-up/SKILL.md` conflict table |
| CI excludes `--exclude-group skip-on-lowest` (lowest deps) and `--exclude-group transient-on-windows` (Windows). Check the group is really excluded before calling a failure flaky. | `.github/workflows/unit-tests.yaml` line 105; `merge-up/SKILL.md` |

## PR text and commit
| Rule | Source |
|---|---|
| Body = template table (Bug fix?, New feature?, Deprecations?, Documentation?, Issues `Fix #…` or empty, License MIT); drop the `<!-- -->` hints; replace them with the description. | `.github/PULL_REQUEST_TEMPLATE.md`; `pr-authoring/SKILL.md` "Before opening it" |
| **A test-only change is not a bug fix, even for a flaky test: `Bug fix? no`**, no `Bug` label. | `pr-review-merge-prep/SKILL.md` line 63 |
| Title / commit subject: package prefix `[LiveComponent] …`. One commit (squash); its message is the PR (subject, table, description). | `pr-authoring/SKILL.md` "Before opening it" |
| No CHANGELOG entry for a plain bug fix or test-only change. | `pr-review-merge-prep/SKILL.md` line 29 |
| Description: problem in one paragraph, fix in one paragraph; say which checks ran and their result, and what was not covered. Plain English, short sentences, factual tone, **no em-dashes**. | `pr-authoring/SKILL.md` "Before opening it", "House rules" |
| Change only what the fix needs; report other findings separately. Never reference an issue/PR from code or tests; no narrating comments or docblocks in tests. | `pr-authoring/SKILL.md` "While working", "House rules" |
| **No `Co-Authored-By` trailer and no credit to Claude/AI tools** in code, commits, PR titles/bodies or comments. For symfony/ux this overrides the user's general trailer rule (user decision 2026-11-28: follow upstream). So the PR footer of KNOWLEDGE.md key PR text is left out too. | `pr-authoring/SKILL.md` "House rules"; `pr-review-merge-prep/SKILL.md` line 83 |
| Opening a PR is an outward action: ask the user first. Push only to the fork (`origin` = clfer/ux-fork), never to upstream. | `pr-authoring/SKILL.md` "Opening it" |

## Building and testing locally
| Rule | Source |
|---|---|
| Tools: PHP >= 8.4, Composer, Node >= 22.18, pnpm >= 11.21 (Corepack). Root: `composer install`, `pnpm install`. | `CONTRIBUTING.md` "Setting up the development environment"; `AGENTS.md` |
| PHP, one package at a time: `cd src/<Package> && composer update && php vendor/bin/phpunit` (bridges: from `src/<Package>/src/Bridge/<Bridge>`). Never all packages at once. Narrow with `--filter`, then the package's full suite. Read the summary line, not only the exit code. | `pr-authoring/SKILL.md` "Running the tests"; `AGENTS.md` |
| Vitest: `cd src/<Package>/assets && pnpm run test:unit` (runs each peer-dependency combination; no watch mode). Single file: `pnpm exec vitest --run test/unit/x.test.ts`. Don't commit temporary `package.json` edits. | `CONTRIBUTING.md` "Working with Unit tests"; `AGENTS.md` |
| Playwright: needs the `apps/e2e/` app (see its README); `cd src/<Package>/assets && pnpm run test:browser`; single file `pnpm exec playwright test test/browser/x.test.ts`. In cloud sessions pass `--trace off`. | `CONTRIBUTING.md` "Working with End-to-End (E2E) tests"; `AGENTS.md`; session environment |
| After any change under `assets/src/`: `pnpm run build` in the package and commit `dist/` (CI fails otherwise). | `AGENTS.md`; `CONTRIBUTING.md` "Working with assets" |
| Style on touched files: `pnpm run fmt` + `pnpm run lint` (oxfmt/oxlint), `php vendor/bin/php-cs-fixer fix`, `php vendor/bin/twig-cs-fixer lint`. Toolkit snapshots: `php vendor/bin/phpunit -d --update-snapshots`. | `AGENTS.md` "Before committing" |
| After every rebase onto `upstream/3.x`, rerun the touched packages' tests (`GIT_EDITOR=true`). | `pr-authoring/SKILL.md` "Running the tests" |

## User rules (from targets/symfony/CHECKLIST.md, apply to every stack)
| Rule | Source |
|---|---|
| Commit author and committer = `Clément FERRIER <6459155+clfer@users.noreply.github.com>`; unsigned (`--no-gpg-sign`); check `git log upstream/3.x..<branch> --format='%an <%ae> \| %cn <%ce> \| %G?'` (expect `N`). | user decisions 2026-11-22/23 |
| No `Claude-Session:` line. The general rule to keep `Co-Authored-By: Claude` does **not** apply to symfony/ux: drop it (see above). | user decisions 2026-11-21, 2026-11-28 |
| No draft PRs unless the repo accepts them; PR stages `created` / `ci-failed` / `waiting-for-review` and later (PROTOCOL.md, "PR stages"). The user opens the upstream PR from a prefilled compare link stored in the board record's `draft_link`: `https://github.com/symfony/ux/compare/3.x...clfer:ux-fork:<branch>?expand=1&title=…&body=…`. | targets/symfony/CHECKLIST.md "How a PR gets opened from here"; PROTOCOL.md section 0 |
