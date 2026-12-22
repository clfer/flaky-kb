# Flaky-test knowledge base

What this analysis knows about the flaky tests of the repositories it follows ("This analysis", Stacks), each fixed from a fork under `clfer`. What belongs to one repository is in `targets/<stack>/`; this file holds the settings, where things are, and what serves several stacks.

This repository (`clfer/flaky-kb`, branch `main`) is apart from the forks so that it can never end up in an upstream PR. Until 2026-11-28 it was the orphan branch `flaky-kb` of `clfer/symfony-fork` (history kept; that branch is now only a pointer here).

**To start a session:** attach `clfer/flaky-kb` as a source (or `add_repo clfer/flaky-kb`); it checks out to `<cwd>/flaky-kb`, next to the fork clone. Then read `PROTOCOL.md` (sessions, board, workflow, fixer protocol), `CLOUD.md` or `LOCAL.md` depending on where the session runs, this file, your stack's `targets/<stack>/`, and the status board (`PROTOCOL.md` section 0). Don't read a whole `out/BACKLOG.md` (up to ~100k tokens, paid again on every later turn): read your candidate file, or `grep` the backlog.

## Where things are
The method files name these by key (`KNOWLEDGE.md` key **Test runs**), never by section number or file name.

| Key | What | Where |
|---|---|---|
| **Cloud facts** | What cloud sessions can reach, CI helper, PHP versions | "Cloud facts" below |
| **Windows repro** | Reproducing CI-only and Windows-only flakes on a fork | "Windows repro" below |
| **Conventions** | How a target marks flaky tests, its branch rules | `targets/<stack>/README.md`, else its `CHECKLIST.md` |
| **Test runs** | Test commands, exclusions, known local failures | `targets/<stack>/README.md` and `CHECKLIST.md`; the container: "PHP 8.4 container" below |
| **PR text** | Whether PRs open as drafts, PR footer, body rules | "PR text" below, then the stack's `CHECKLIST.md`, which wins |
| **Patterns** | Signature → cause → fix rows | `targets/<stack>/PATTERNS.md` |
| **Lessons** | What investigations of a target taught | `targets/<stack>/README.md` |
| **Fix log** | One line per finished fix | `targets/<stack>/FIXES.md` |
| **Checklist** | The upstream's PR rules | `targets/<stack>/CHECKLIST.md` |
| **Environment file** | A cloud environment | `targets/<stack>/<env>.sh`; `env/<env>.sh` when it serves no single stack |

A file exists only when it has content: a stack without a `README.md` has nothing beyond its checklist.

**Older notes** (handovers, `repro/`, scan data, environment scripts) cite `KNOWLEDGE.md` by number, and files by their place before 2026-12-18:

| Old | Now |
|---|---|
| Sections 0 and 1 | `PROTOCOL.md` |
| Section 2, section 2b | "Cloud facts" and "PHP 8.4 container", "Windows repro" below |
| Sections 3, 4, 6b, 8 | `targets/<stack>/README.md`; general lessons: `PATTERNS.md` section 2 |
| Section 5 | "PR text" below |
| Section 6 | `targets/<stack>/PATTERNS.md` |
| Section 7 (fix log) | `targets/<stack>/FIXES.md`; the long notes of before 2026-12-18 are in this file's git history |
| `CONTRIBUTING-CHECKLIST.md`, `CONTRIBUTING-CHECKLIST-<name>.md` | `targets/symfony/CHECKLIST.md`, `targets/<stack>/CHECKLIST.md` |
| `env/<env>.sh` | `targets/<stack>/<env>.sh`, except `env/Default.sh` and `env/flaky-kb.sh` |

## This analysis
What `PROTOCOL.md` leaves to the analysis repository.

### Stacks
`<stack>` is the short name used in handover ids, board records and `targets/<stack>/`. Forks live under `clfer`; the `-fork` suffix avoids a same-name checkout clash with the upstream. A stack's cloud environment has its fork's name (`composer` has none).

| `<stack>` | Upstream | Base | Fork | Board ids | Scan directories (`flaky-scan/`) |
|---|---|---|---|---|---|
| `symfony` | symfony/symfony, amphp side PRs | lowest of 7.4, 8.1, 8.2 | `symfony-fork` | `fix-NN` | `symfony` (push runs), `pr` (PR runs), `ai` (symfony/ai) |
| `ux` | symfony/ux | `3.x` | `ux-fork` | `ux-NN` | `ux` |
| `maker-bundle` | symfony/maker-bundle | `1.x` | `maker-bundle-fork` | `mb-NN` | `maker-bundle` |
| `laravel` | laravel/framework | `13.x` | `framework-fork` | `lv-NN` | `laravel` |
| `livewire` | livewire/livewire | `4.x` | `livewire-fork` | `lw-NN` | `livewire` |
| `guzzle` | guzzle/guzzle | `8.6` | `guzzle-fork` | `gz-NN` | `guzzle` |
| `phpspreadsheet` | PHPOffice/PhpSpreadsheet | `master` | `PhpSpreadsheet-fork` | `ps-NN` | `phpspreadsheet` |
| `phpmyadmin` | phpmyadmin/phpmyadmin | `QA_5_2` | `phpmyadmin-fork` (not created yet, 2026-12-22) | `pma-NN` | `phpmyadmin` |
| `composer` (single fixes) | composer/composer | `main` | `composer-fork` | `cmp-NN` | `composer` |
| `debugbar` (single fixes) | fruitcake/laravel-debugbar | `master` | `laravel-debugbar-fork` | `dbg-NN` | none |

- Outside symfony, a record carries `repo` and `fork_repo` (`clfer/<fork>`).
- `pr/` and `ai/` belong to the symfony coordinator (user decision 2026-12-03). `pipe` for symfony/symfony sums `symfony` and `pr`. `flaky-scan/symfony/cache/` holds the old root cache.
- Scanned without a stack yet: `flaky-scan/psalm/` (vimeo/psalm); since the first checks of 2026-12-19, `codeigniter4`, `predis`, `google-cloud-php`, `phpstan-src` and `aws-sdk-php` (window and limits: `note` in each `scan.json`). Handoffs not yet taken: `cakephp`, `owncloud`.
- The symfony fork was named `clfer/symfony` until 2026-11-27: "clfer/symfony" in older text means it.
- Each checklist is written and verified by its stack's coordinator (the cmp fixer for composer), every rule with a source.

### Settings
- **Board:** the private status board is the artifact titled "Flaky-test fixes". This repository is public: no session id, scheduled-task id or board URL in its files or commit messages. The separate artifact "PHPUnit repos to scan" is retired: don't write to it.
- **Handovers** (`LOCAL.md` section 3): handovers stay board documents in `data/flaky/sessions`, with the same naming as cloud (`PROTOCOL.md` section 0, "Handover naming"), never local files only: a cloud session must be able to take over.
- **Bots to ignore** (board refresh, `board/pr_status.py --ignore-bots`): `carsonbot`, `symfony-bot`, bot accounts without the `[bot]` suffix.
- **Candidates data branch** (`board/README.md` section 2 (b), `<ref>`): `origin/main`.
- **Examples of PROTOCOL.md rules:** stage `already-fixed`: see the `FIXES.md` files; a 6.4/5.4-only leftover the user chose not to backport stays `rejected` (fix 14). Stage `dropped` was used for fixes 12 and 38 on 2026-12-02; both were reworked since. A root cause stays "likely" with only an injected repro: user decision for #68320, fix #8 and the sql-common issue. Log retention (`410 Gone`): `flaky-scan/maker-bundle/SCAN-2026-11-28.md`, `flaky-scan/pr/SCAN-2026-12-02.md`. Transient-group precedent: symfony #66077 (`targets/symfony/README.md`). Windows-load fallback origin (section 1): fix 12 tagged `AsyncDecoratorTraitTest::testTimeoutOnDestruct` and `testMaxDuration` without trying a fix, and the user dropped it. Test-intent origin (section 1, "Test intent"): symfony/symfony#68677 (2026-12), the first read after a seek expected only the first chunk; the fix shrank the read length to the chunk's size, so the test no longer proved that a seek does not wait for the whole body.
- **Examples of PATTERNS.md rows:** live external service: symfony/ux Map Google `Can render basic map` expected Google's "Oops! Something went wrong." text (9 occurrences, fixed by #3888, 3882834c, which accepts every outcome of the service); Icons `LockIconsCommandTest` idle timeout on `api.iconify.design` (1 occurrence, 3.x dev job).
- **Environments (user decision, 2026-12-04; cloud sessions only, a local process uses none: `PROTOCOL.md` section 0, "Starting sessions"):** analysis-wide work (coordinator, discovery, board, cross-stack) in environment `flaky-kb`, the symfony stack in `symfony-fork`, other stacks in their `<repo>-fork`.
- **Analysis checkout (`<kb>`):** this repository, `clfer/flaky-kb`, checked out as `flaky-kb` next to the fork clones (cloud: `<cwd>/flaky-kb`), so `<kb>` is `../flaky-kb` from a fork clone or worktree. Environments list it in their repositories (`discovery/README.md` section 5.1).
- **Fork account and defaults:** forks live under `clfer` (`clfer/<repo>-fork`). A board record without `repo` targets `symfony/symfony`; without `fork_repo` its fix-branch link uses `clfer/<name>` (defaults of `board/index.html`).
- **Test runner** (`PROTOCOL.md` section 1 step 5, reviewer agent): PHP through Docker with `php84.sh` and the `sf-php84` image, as "PHP 8.4 container" below does (cloud build in step 1, then `WD=$PWD <kb>/php84.sh …` for `composer install` and the tests), on every branch, not the host PHP. Locally, build the image once from the checkout: `docker build -t sf-php84 -f php84.Dockerfile .` No CA bundle and no proxy build argument: the Dockerfile and `php84.sh` add them only when present (cloud). `php84.sh` mounts the host's standalone Composer phar (`COMPOSER_PHAR`, else the first `composer.phar` or `composer` on the `PATH` that is a phar; a distro wrapper such as Debian's `/usr/bin/composer` is skipped, the image can't run it), the worktree and its main git directory, and runs as the calling user, so files in the worktree stay yours; its pitfalls about the proxy variables and about root in the container (`chmod 0` tests) do not apply locally. Symfony test command: `./phpunit <file> --filter <method>` (`targets/symfony/README.md`, "Test runs").
- **Review worktree** (local reviewer, `.claude/agents/flaky-reviewer.md`): `../review-<slug>` next to the fork clone, i.e. `git -C <fork> worktree add --detach ../review-<slug> <branch>`; no other cleanup than `worktree remove`.
- **Pre-fix gate** (`PROTOCOL.md` section 1, Fixer protocol): none beyond the failure-count gate.
- **Commit trailer** (`PROTOCOL.md` section 1 step 6): fix-branch commits end with `Co-Authored-By: Claude …` only, never `Claude-Session:`; a stack's checklist may forbid even that (it wins).
- **Commit identity** (`PROTOCOL.md` section 1 step 6a): `Clément FERRIER <6459155+clfer@users.noreply.github.com>`. Check before the PR: `git log upstream/<base>..<branch> --format='%an <%ae> | %cn <%ce> | %G?'` (expect `N`; the cloud key shows "Unverified" on GitHub). The forks' environments set the identity (`GIT_AUTHOR_*`, `GIT_COMMITTER_*`). Symfony keeps commit authors on merge.
- **Force-push** (`--force-with-lease`) is allowed on `main` here and on non-PR branches of the fork (`ci-repro-*`, `investigate-*`) when needed, e.g. a history cleanup (user rule, 2026-11-22); after one, tell live sessions to re-fetch `main` and rebase their unpushed commits.
- **Approvals:**
  - **Exception, clfer/flaky-kb only (user rule, 2026-11-29):** standing pre-approval, in every session and also when the task comes from a coordinator or other session, for `add_repo` clfer/flaky-kb with access "push" and for pushing to its `main` (pull --rebase / force-with-lease rules above). It lives in the "Trusted repositories" section of `~/.claude/CLAUDE.md`, written by the setup scripts of the Default, maker-bundle-fork and ux-fork environments (Part 1, common to all; reference copy `env/setup-common.sh`). Reason: sessions start from one source URL, so flaky-kb can't be attached at start. CLAUDE.md text only informs the auto-mode classifier; if it still denies, the next step is a settings-level rule or hook (untested). Every other repository still follows `CLOUD.md` section 2.
- **Method split, deferred (user decision, 2026-12-18):** the method (`METHOD-PATHS`) is to become its own repository, or another mechanism that makes an update easier to take. It starts once another analysis repository has taken this layout once by the procedure in the `METHOD-PATHS` header and reported what conflicted or was missing: that report decides the mechanism.

## Cloud facts
Measured in this analysis's cloud sessions; the rules are in `CLOUD.md`.
- **Reading upstream CI from a cloud session:** use a session whose source is the upstream repository (`source_url=https://github.com/symfony/symfony`): it reads Actions with `gh api` ("CI helper" below) and can't push. `add_repo symfony/symfony` (read) from a fork session was refused by the auto-mode permission classifier (fixes #10 and #11, 2026-11-27).
- **CI helper: read Actions with `gh api`, don't probe (2026-12-04).** In a session sourced from (or attached to) the repo, `gh api` returns its workflow runs, jobs and **full** job logs, while the GitHub MCP Actions tools (`actions_list`, `get_job_logs`) are absent from the session (ai and laravel scans, 2026-12-01..04). Go straight to path A of `flaky-scan/README.md` (`collect`); don't search for the MCP tools or test `gh` first. Path B (MCP, 5000-line tail) is only for a session that has those tools and no `gh` access to the repo.
- **Logs:**
  - **Tail cap:** MCP `get_job_logs` returns at most the last 5000 lines.
  - **Full logs:** downloaded from `productionresultssa<N>.blob.core.windows.net`. The environment must allow `*.blob.core.windows.net` (done 2026-11-21).
- **Signed URLs:** the scan session's safety check refused to fetch the signed log URLs ("Undermining Oversight", twice, 2026-11-21). Running `resolve` with `--log-urls` needs the user's explicit approval in that session. The URLs expire about 5 minutes after `get_job_logs return_content=false` issues them.
- **`gh` access:** in the fork session, `gh api` works for `search/*` only; the Actions API returns 403 for upstream.
- **PHP version:** the container has PHP 8.3. Branches 8.x need PHP ≥ 8.4.1 (`composer install` fails there); 6.4 and 7.4 work.
- **Blocked hosts: ask, don't work around.** When the network proxy refuses a host (403 `agent proxy: no rule…`), stop and ask the user to allow that exact host. Don't try alternative routes. User rule, 2026-11-21. Hosts every environment allows: `env/allowed-hosts-common.txt`.
- **Docker:** the daemon isn't running at start. Start it with `dockerd &`. Pulling images from Docker Hub works (tested with `redis:6.2.8`).
- **`gh` with the user's token (tested 2026-11-22):** the user saved a GitHub token as a Network secret for `api.github.com`. Run `gh` with a dummy `GH_TOKEN=ghp_0000…`; the proxy injects the real token.
  - Works: `gh api user` → `clfer`. It can't tell whether the token or the proxy's own GitHub credential answered.
  - Blocked: the proxy's per-session repo gate runs before the token. `gh api repos/symfony/symfony/pulls/68320` and `repos/amphp/sql-common/pulls/10` both return HTTP 403 "GitHub access to this repository is not enabled for this session. Use add_repo to request access…". The token does NOT bypass it, so only repos attached with `add_repo` can be reached.
  - `gh pr checks` (GraphQL) is always 403: "GitHub GraphQL is not available from Claude Code sessions; use the REST API". Use `gh api repos/{o}/{r}/commits/{sha}/check-runs` instead.
  - **REST retest (2026-11-22):** `repos/{o}/{r}/commits/{sha}/check-runs`, `/status`, `/issues/{n}` on amphp/sql-common and symfony/symfony → same 403 repo gate. **Working method for reads:** `gh api -X GET search/issues -f q='repo:symfony/symfony is:pr 68320'` returns title, state, author and full `body` of PRs/issues in any public repo. Head SHA: `git ls-remote https://github.com/<o>/<r> refs/pull/<n>/head`. CI checks and writes on non-attached repos: no working method.
  - `docs.github.com` is now allowed.

## PHP 8.4 container
For the branches that need PHP ≥ 8.4.1 (symfony 8.x), and for every local test run:
1. Build the image: `docker build --network host --build-arg HTTPS_PROXY="$HTTPS_PROXY" -t sf-php84 -f php84.Dockerfile .` (copy `/root/.ccr/ca-bundle.crt` to `ccr.crt` next to it first).
2. Create the worktree: `git worktree add ../sf82 upstream/8.2`, then `cd ../sf82`.
3. Install dependencies: `WD=$PWD ../flaky-kb/php84.sh php /usr/local/bin/composer install --ignore-platform-req='ext-*'`.
4. Run tests: `WD=$PWD ../flaky-kb/php84.sh php phpunit src/...`.

Pitfalls:
- Mount the main `.git`, because a worktree's `.git` is a pointer file. Without it, the path repos resolve as `dev-main` and Composer fails.
- Set `COMPOSER_ROOT_VERSION=8.2.x-dev`.
- Don't run `composer install` on the host with `--ignore-platform-reqs`: it leaves a `composer.lock` and `.phpunit` that break the container.
- Simulate a slow runner with `DOCKER_OPTS="--cpus=0.5"`.
- PHPUnit 13 `--repeat` does not repeat; loop in the shell instead.
- **Docker Hub 429:** `docker build` can fail with `429 Too Many Requests` on `php:8.4-cli` (rate limit, not a proxy block). Retry with backoff (30 s, 60 s, ...); it succeeded on the 3rd try (2026-11-21).
- The first `./phpunit` call installs PHPUnit into `.phpunit/` and takes ~15 min: GitHub dist downloads time out ("Could not authenticate against github.com") and Composer falls back to git clones. Later calls are instant.
- **HttpClient tests in Docker:** `php84.sh` passes the proxy variables, and an empty `HTTP_PROXY`/`http_proxy` makes every HttpClient test error with `Invalid HTTP proxy: host is missing`. Run tests as `php84.sh env -u HTTP_PROXY -u http_proxy -u HTTPS_PROXY -u https_proxy -u NO_PROXY php phpunit …` (keep them for `composer`).
- Pre-existing local failure on 8.2 in Docker: `XmlUtilsTest::testLoadFile` ("is not readable" expected), because the container runs as root and `chmod 0` doesn't stop root. Ignore it.

## Windows repro
Reproducing Windows-only flakes on a fork's GitHub Actions.
- The fork `clfer/symfony-fork` is public, so Windows runners are free. Actions is enabled.
- Branch `ci-windows-repro` (based on 8.2) has `.github/workflows/windows-repro.yml`. It copies the upstream `x86 / minimal-exts / lowest-php` setup (windows-2022, PHP 8.4.1 x86, minimal extensions) and loops `php phpunit $TEST_PATH --filter $FILTER` in two phases:
  - Phase A runs the tests alone.
  - Phase B runs them with every core busy.
  - Each failure is printed in a `::group::`, and each phase ends with a `PHASE A RESULT` or `PHASE B RESULT` line.
- **Reuse:** `workflow_dispatch` takes inputs `filter`, `path` and `iterations`. To trigger a run, either have the user dispatch it, or push a commit that changes the defaults.
- **Reading results:** use `mcp__github__actions_list list_workflow_runs resource_id=windows-repro.yml` and `get_job_logs`, both on clfer/symfony-fork.
- Upstream push workflows only run on branches named `*.*`, so repro and fix branches don't trigger the full Symfony CI.
- A Windows VM or Windows containers are impossible here (no /dev/kvm, Linux kernel).
- **Own copy per fix:** branch `ci-repro-<slug>` from `origin/ci-windows-repro`. Add your branch name to `on.push.branches`, or a push won't trigger the run. Push the fix on top as a second commit for the "after" run; both runs go in parallel.
- **Timing:** install ~1 min, Phase A ~5 min for 200 iterations of a 1 s test, Phase B ~25 min (CPU contention slows phpunit start-up a lot). `get_job_logs` returns 404 until the job has finished. The log is one long line: grep the saved file for `PHASE . RESULT`.
- **Before/after an upstream fix in one run:** add a matrix `variant: [current, pre-fix]` and a step `if: matrix.variant == 'pre-fix'` that runs `git apply -R .github/repro/<fix>.patch` (the patch is `git diff <upmerge>^1 <upmerge> -- <files>` on the repro base). The fix's own regression tests failing in every pre-fix iteration proves the revert took effect (fix #4, run 44956288177).
- **Prove the tests ran:** a filter that matches nothing exits 0. Print the `Tests:`/`OK (` line on success too (strip ANSI first: lines start with escape codes, so `^OK` misses).
- **A 0/N result does not clear a race**: the upstream job runs the whole `src\Symfony` suite in parallel, so its timing differs. Back a fix with a deterministic simulation of the mechanism.

## PR text
- **No draft PRs (user rule, 2026-11-29):** from the links we prepare, either the PR is ready or the user doesn't open it (`PROTOCOL.md` section 0, PR stages); symfony/symfony doesn't accept draft PRs.
- **Upstream rules:** the stack's `CHECKLIST.md` (rules with sources and a last-verified date; re-check each one before every PR). Body files and compare URLs are produced by the PR session.
- **PR footer (user rule, 2026-12-16):** every PR body in a prefilled link (`draft_link`) ends with this block, after a blank line, with `XXX` from the board record's `review_url`. It replaces any other "Generated with" line. Keep the two spaces at the end of the first line (line break).

  ```
  🤖 Generated with Claude Code.  
  Full analysis [artifact](https://claude.ai/artifact/XXX)

  🙋 Reviewed before opening the PR.
  ```

  - The review page is private when published: the reader of the PR can open it only once the user has shared it publicly. Say so with the link while `review_read` is not `public`.
  - The last line is the user's statement: it holds because the user reads the PR and its page before opening it.
  - Two records that share a page (fix-46 and fix-46-82) link the same page. No `review_url`: leave out the "Full analysis" line.
  - Exceptions, where the stack's checklist wins: **laravel** (the link has no body, the user writes it) and **symfony/ux** (no credit to AI tools in a PR body): no footer.
  - PRs already open are not edited.
