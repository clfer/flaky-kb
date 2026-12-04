# Discovery: which other PHPUnit repos to scan

Finding new repositories for the flaky-test pipeline (user request, 2026-12-03). Status of each candidate lives in the private
artifact **"PHPUnit repos to scan"** (find it with the artifact tools: `list_artifacts` query `PHPUnit repos to scan`); handoffs live
on the private board (KNOWLEDGE.md section 0). This file holds the method, the briefs and the handoff model; never write session ids
or artifact URLs here.

## 1. Candidate pool (snapshot 2026-12-03)
- Top 500 Packagist dependents by downloads of `phpunit/phpunit` and of `symfony/phpunit-bridge`
  (`https://packagist.org/packages/<pkg>/dependents.json?order_by=downloads&page=N`, 100 per page, 5 pages max), plus GitHub's
  100 most-starred PHP repos pushed since 2026-09-01 (`gh api -X GET search/repositories`): 130 repos.
- Kept: 100 repos with `phpunit/phpunit` or `symfony/phpunit-bridge` in the root `composer.json` (Pest-only projects are out: the
  scanner can't read Pest output).
- Contributors = distinct commit-author emails on the default branch, bots excluded, from a commits-only clone
  (`git clone --bare --filter=tree:0`; `git log --format=%aE | sort -fu`). People with several emails count more than once;
  squash-merge co-authors are missed. Workflows = files in `.github/workflows`.
- The artifact lists the top 25 by stars and the top 25 by contributors (39 repos) plus symfony/ux, symfony/maker-bundle and
  api-platform/core, on one page: one collapsible group per status (tracked, worth a scan, partial, to check, tbd, checked: no,
  not scannable, not interested), each sorted by stars.

## 2. Artifact data (db of "PHPUnit repos to scan")
Document ids are `<owner>~<repo>` (e.g. `laravel~framework`).
- `decisions/<id>`: `{repo, decision, updated_at}`, `decision` = `to-check` | `not-interested` | `tbd` (default when absent).
  Written by the user on the page. Read-only for sessions. Only an `unchecked` repo shows it: the page groups it under "to check",
  "not interested" or "tbd".
- `status/<id>`: `{repo, status, detail, updated_at, updated_by, handover?, prompt?}`. Written by sessions; the page shows it
  instead of its built-in value. `detail` is one paragraph: date, verdict, evidence with run ids. `updated_by` = role, never a
  session id. When a handoff exists: `handover: {id, url}` (`url` = the board's claude.ai link; the page links to `<url>#<id>`) and `prompt` =
  the new-session brief of KNOWLEDGE.md section 0 rule 4 with the stack, the role and the expected handover id filled in (the page
  shows a "Copy prompt" button), followed by the setup request: "Before other setup steps, follow flaky-kb
  discovery/README.md section 5.1 for the fork `clfer/<repo>-fork` and the cloud environment `<repo>-fork`: I ask you to
  create that environment; I'll approve the card."
- `prompts/discovery-triage`: `{label, prompt, handover}` for the page's "Copy triage prompt" button.

| `status` | meaning |
|---|---|
| `tracked` | an active stack with its own coordinator |
| `scan` | the 90-day check found tests that fail then pass on a re-run: worth a full scan (new stack) |
| `partial` | some evidence, too thin for a stack: one fix (single-fix handoff) or more log reading needed |
| `no` | failures are infrastructure or deterministic |
| `excluded` | not scannable: skeleton, the test tool itself, rewritten history, CI outside GitHub Actions |
| `unchecked` | no check yet: the page groups it by the user's decision, with a button to move it |

## 3. The 90-day check (read-only, ~$0.03 per repo)
`create_session` with `source_url` = the upstream repo, `sparse_checkout_paths: [".github"]`, `clone_depth: 1`,
`model: "haiku"`, `effort: "low"`, `permission_mode: "auto"`, tag `flaky-check`. Collect with one `send_later` (~8 min) and
`list_events` (`kinds: ["result"]`), then archive. Brief (fill `<repo>` and the window):

> Read-only feasibility check: does `<repo>` have flaky tests in its GitHub Actions CI? Do not push, comment, fork or change anything. Use the GitHub MCP tools or `gh api` on this repo only.
> Window: `<since>` to `<until>` (90 days).
> 1. List the workflows (.github/workflows) and the maintained branches (those with push runs in the window).
> 2. Count completed and failed runs, split by event (push, pull_request, schedule) and by workflow. Use per-workflow listings (`actions/workflows/{id}/runs`) so the 1000-result cap of the repo-wide listing doesn't truncate counts.
> 3. Re-run check: find runs with run_attempt > 1 in the window (any event), and those whose attempt 1 failed and a later attempt succeeded. These are the strongest flaky signal: for up to 10 of them, take the failed job of attempt 1.
> 4. Also take up to 10 failed PUSH or SCHEDULE runs spread over the window.
> 5. For each job from steps 3-4, read only the END of its log (last ~150 lines, never the whole log) and extract the failing test names (PHPUnit "1) Class::method" lines), or the error if no test is named.
> 6. A test is a "flaky candidate" when it failed and then passed on a re-run of the same commit, or failed on at least 2 different commits with unrelated changes.
> Final answer, at most 35 lines, no narration: runs (total / failed per event and workflow; re-run counts: attempt>1, failed-then-passed); test frameworks seen in failing logs, with counts; flaky candidates (test, job, run ids, error one-liner); non-test failures count; verdict: worth a full scan? yes/no, one sentence why.

Lessons (2026-12-03): step 3 (failed-then-passed re-runs) is what separates real flakes from red CI; push-only sampling
missed it for doctrine/orm. A 150-line tail often names no test (cakephp: 12 of 15): say so instead of concluding "no".
The checks ran on Haiku and were not re-verified: a setup session re-checks the run ids it relies on first.
PHPUnit's "Warnings output" section lists tests too: count only "Errors output" and "Failures output" (PHP-CS-Fixer,
2026-12-04: about 70 "failures" in one push run were recurring warnings).

## 4. Analyst (one per `to-check` repo)
Started by the discovery triage session (Sonnet 5.5 medium, `permission_mode: "auto"`, source = the upstream repo as in
section 3, so it can read Actions). Brief: section 3's steps, then:
> Write your verdict as the `status/<owner>~<repo>` document of the artifact "PHPUnit repos to scan" (fields in flaky-kb
> `discovery/README.md` section 2; `db_get` first, `ifVersion` when it exists) and a handoff on the private board
> "Flaky-test fixes", collection `data/flaky/sessions`, following section 5 of that file. If you lack the artifact tools,
> put both (the status JSON and the handoff markdown) in your final answer instead; the triage session writes them.

Deliverables: the updated status in the artifact (with `handover` and `prompt` when there is a handoff), and a handoff per section 5 (`scan` → coordinator setup handoff;
`partial` with one test → single-fix handoff; `no`/`excluded` → status only, no handoff).

## 5. Handoff model
Doc id `handover-<YYYY-MM-DD>-<HHMMSS>-<stack>-<role>` (KNOWLEDGE.md section 0): `<stack>` = short repo name (`laravel`,
`cakephp`, `composer`, …), `<role>` = `coordinator` (new stack) or `fixer-<board id>` (single fix). Fields `title`, `text`,
`stack`, `role`, `updated_at`, `updated_by` (role, not session id). `text` sections, in order:
1. **Verdict and decision**: status, who decided what and when.
2. **Evidence**: window, source, totals, each candidate with run ids and error line; what was NOT looked at; verified or not.
3. **Setup, guided with the user** (numbered; say who does each step): fork `clfer/<repo>-fork`, cloud environment
   `<repo>-fork` (Part 1 of `env/setup-common.sh` as its setup script, so flaky-kb stays trusted), `add_repo` of the fork,
   upstream CI helper session, `CONTRIBUTING-CHECKLIST-<name>.md` (every rule with a source), board ids and `current` section.
   Fork and environment: the setup session follows section 5.1; the handover only gives the stack's values (upstream,
   `<stack>`, what Part 2 of the setup script installs).
4. **Workflow**: the scan (`flaky-scan/<name>/scan.json`, path A of `flaky-scan/README.md` in the CI helper session, KNOWLEDGE.md section 2) and the fixer gate (KNOWLEDGE.md
   section 1), or for a single fix the Fixer protocol steps 0-6.
5. **Risks and open questions** (each with how to settle it).
6. **Next step** and **done when**.

### 5.1 Fork and cloud environment (setup session)
Run by the session that takes over a coordinator or single-fix handoff, before any other setup step. It needs the user's
request: the page's "Copy prompt" asks for it (`prompt` field, section 2). This file alone is not a request: the environment
tools refuse to act on repository text. Names: upstream `<owner>/<repo>` (from the handover), fork `clfer/<repo>-fork`,
environment `<repo>-fork`: the upstream's repository name, not the stack or owner (user rule, 2026-12-04; e.g. laravel stack
→ `clfer/framework-fork`; existing: `symfony-fork`, `ux-fork`, `maker-bundle-fork`, `composer-fork`). These names win over a
handover's. Collision (that name exists with another parent): the user picks the name, e.g. `<owner>-<repo>-fork`.
1. **Fork check.** `list_repos` with query `<repo>-fork`. Found when an entry has `full_name` exactly `clfer/<repo>-fork`,
   `fork: true` and `can_push: true`. Then `add_repo` it with access "push" (pre-approved in the setup script's CLAUDE.md,
   "Trusted repositories"), clone it, and check its parent: `gh api repos/clfer/<repo>-fork --jq '.parent.full_name'` must
   print `<owner>/<repo>`. A different parent: stop and tell the user (e.g. on 2026-12-04 `clfer/laravel-fork` was a fork of
   `laravel/laravel`; the laravel stack uses `clfer/framework-fork`). Names compare case-insensitively.
2. **No fork: give the link and stop.** Never fork or create a repository from the session. Reply, values filled in:
   > Fork needed: open https://github.com/<owner>/<repo>/fork, Owner `clfer`, Repository name `<repo>-fork`, keep "Copy the
   > `<default branch>` branch only" checked, then "Create fork". Tell me when it's done.

   An account holds one fork per repository network: if GitHub says `clfer` already has one, name it to the user (rename it
   to `<repo>-fork` in its Settings, or delete it). The link carries no query parameters: pre-filling the fork form from the
   URL is untested.
3. **Environment exists?** `list_environments`. If `<repo>-fork` is there: `get_environment` on it; if it is in
   `saved_for_session_repositories` and `switchable_by_you`, `switch_environment` (network only); else tell the user to start
   the next session in it. Done.
4. **Setup script.** Part 1 = `env/setup-common.sh` unchanged (keeps flaky-kb trusted, KNOWLEDGE.md section 0 lessons);
   Part 2 = the stack's needs from the handover (PHP extensions, services), each guarded so a missing repository doesn't fail
   the script. Run the whole script here from the directory that holds the checkouts and see each step work: the tool takes
   only commands the session ran itself. At most 100 lines of at most 200 bytes.
5. **Create it.** `get_environment` (this session), then one sentence to the user (what, why), then `create_environment`:
   name `<repo>-fork`, scope `personal`, repositories `["clfer/<repo>-fork", "clfer/flaky-kb"]`, `allowed_hosts` only what
   the stack's manifests show it needs (none by default), `allow_package_managers` and `allow_mcp_servers` true, the setup
   script, `set_environment_variables` with the user's git identity (`GIT_AUTHOR_NAME`, `GIT_AUTHOR_EMAIL`,
   `GIT_COMMITTER_NAME`, `GIT_COMMITTER_EMAIL`; values in `CONTRIBUTING-CHECKLIST.md`, user rule 2026-12-04), `switch_session` `network_only` (with `leave_statement` if `get_environment` returned one). The user approves the
   card; it can't be pre-approved. Declined: don't ask again; write it in the handover's open questions.
6. **Record** the fork and environment names in the stack's section of the board's `current` (board records: `fork_repo`); add the environment to the list
   in the header of `env/setup-common.sh`.

## 6. Results (2026-12-03)
| repo | status | handoff |
|---|---|---|
| doctrine/dbal, doctrine/orm, api-platform/core | no | none |
| laravel/framework | scan | `laravel-coordinator` |
| cakephp/cakephp | partial (user: run a full scan) | `cakephp-coordinator` |
| composer/composer | partial (single fix) | `composer-fixer-cmp-01` |
| PHP-CS-Fixer/PHP-CS-Fixer | no (2026-12-04, after reading all failed ci PR logs; watch FixCommandTest::testIntersectionPathMode) | none |
