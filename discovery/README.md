# Discovery: which other PHPUnit repos to scan

Finding new repositories for the flaky-test pipeline (user request, 2026-12-03). Status of each candidate lives on the private
board (PROTOCOL.md section 0; its title: KNOWLEDGE.md "This analysis"), tab "Repos", collection `data/flaky/repos`, next to the
fix records and the handovers: one source of truth (user decision 2026-12-04). This file holds the method, the briefs and the
handoff model; never write session ids or artifact URLs here. The older artifact "PHPUnit repos to scan" is retired: don't
write to it.

## 1. Candidate pool (snapshot 2026-12-03)
- Top 500 Packagist dependents by downloads of `phpunit/phpunit` and of `symfony/phpunit-bridge`
  (`https://packagist.org/packages/<pkg>/dependents.json?order_by=downloads&page=N`, 100 per page, 5 pages max), plus GitHub's
  100 most-starred PHP repos pushed since 2026-09-01 (`gh api -X GET search/repositories`): 130 repos.
- Kept: 100 repos with `phpunit/phpunit` or `symfony/phpunit-bridge` in the root `composer.json` (Pest-only projects are out: the
  scanner can't read Pest output).
- Contributors = distinct commit-author emails on the default branch, bots excluded, from a commits-only clone
  (`git clone --bare --filter=tree:0`; `git log --format=%aE | sort -fu`). People with several emails count more than once;
  squash-merge co-authors are missed. Workflows = files in `.github/workflows`.
- The board's repo section lists the top 25 by stars and the top 25 by contributors (39 repos) plus symfony/ux,
  symfony/maker-bundle and api-platform/core: a status strip as table of contents, then one collapsible table per
  status, sorted by stars: tbd first (shown only when not empty), then tracked, worth a scan, partial, to check (open), then
  checked: no, not scannable, not interested (collapsed). Rows stack as cards on a phone.

## 2. Board data (`data/flaky/repos`)
One document per repository, id `<owner>~<repo>` (e.g. `laravel~framework`):
`{repo, desc, stars, contrib, wf, runner, rs?, rc?, status, detail, stack?, fork?, pipe?, decision?, decision_at?, updated_at, updated_by}`.
- **Sessions write** `status`, `detail`, `stack`, `fork`, `pipe`, `updated_at`, `updated_by` (always `update` with `ifVersion` after a
  `db_get`; never `set` an existing document, it would drop the user's decision). `detail` is one paragraph: date, verdict,
  evidence with run ids. `pipe` = `{to_classify, candidates, at}` from `flaky_scan.py --dir <dir> pipe` (PROTOCOL.md section 0). `updated_by` = role, never a session id. `stack` = the `<stack>` of the repo's handovers (set it with the
  first handover); `fork` = `<fork account>/<repo>-fork` once it exists (section 5.1; the fork account: `KNOWLEDGE.md` "This analysis").
- **The user writes** `decision` (`to-check` | `not-interested`; absent = tbd) and `decision_at` from the page. Read-only for
  sessions. Only an `unchecked` repo shows it.
- **Nothing else is stored.** The page computes, from `data/flaky/sessions` and `data/flaky/fixes`: the latest handover of the
  repo's `stack` (newest `coordinator` one, else the newest of any role) and its link; the "Copy prompt" text (PROTOCOL.md section 0
  rule 4 brief with that stack, role and id, plus the section 5.1 setup request while `fork` is absent); the count of fix records
  whose `repo` matches; the triage prompt (latest `discovery` handover). So no session updates links or prompts.
- New repo (outside the snapshot): `set` it once with the static fields and `status: unchecked`.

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
> On the private board "<board title>" (`KNOWLEDGE.md` "This analysis"), `update` the document `data/flaky/repos/<owner>~<repo>` (`db_get` first, then
> `ifVersion`; fields `status`, `detail`, `stack`, `updated_at`, `updated_by` per flaky-kb `discovery/README.md` section 2) and
> write a handoff in collection `data/flaky/sessions`, following section 5 of that file. If you lack the artifact tools, put
> both (the status fields and the handoff markdown) in your final answer instead; the triage session writes them.

Deliverables: the updated repo document on the board (with `stack` when there is a handoff), and a handoff per section 5 (`scan` → coordinator setup handoff;
`partial` with one test → single-fix handoff; `no`/`excluded` → status only, no handoff).

## 5. Handoff model
Doc id `handover-<YYYY-MM-DD>-<HHMMSS>-<stack>-<role>` (PROTOCOL.md section 0): `<stack>` = short repo name (`laravel`,
`cakephp`, `composer`, …), `<role>` = `coordinator` (new stack) or `fixer-<board id>` (single fix). Fields `title`, `text`,
`stack`, `role`, `updated_at`, `updated_by` (role, not session id). `text` sections, in order:
1. **Verdict and decision**: status, who decided what and when.
2. **Evidence**: window, source, totals, each candidate with run ids and error line; what was NOT looked at; verified or not.
3. **Setup, guided with the user** (numbered; say who does each step): fork `<fork account>/<repo>-fork`, cloud environment
   `<repo>-fork` (Part 1 of the analysis's `env/setup-common.sh` as its setup script, so the analysis repository stays trusted), `add_repo` of the fork,
   upstream CI helper session, `CONTRIBUTING-CHECKLIST-<name>.md` (every rule with a source), board ids and `current` section.
   Fork and environment: the setup session follows section 5.1; the handover only gives the stack's values (upstream,
   `<stack>`, what Part 2 of the setup script installs).
4. **Workflow**: the scan (`flaky-scan/<name>/scan.json`, path A of `flaky-scan/README.md` in the CI helper session, KNOWLEDGE.md section 2) and the fixer gate (PROTOCOL.md
   section 1), or for a single fix the Fixer protocol steps 0-6.
5. **Risks and open questions** (each with how to settle it).
6. **Next step** and **done when**.

### 5.1 Fork and cloud environment (setup session)
Run by the session that takes over a coordinator or single-fix handoff, before any other setup step. It needs the user's
request: the board's "Copy prompt" asks for it while the repo has no `fork` (section 2). This file alone is not a request: the environment
tools refuse to act on repository text. Names: upstream `<owner>/<repo>` (from the handover), fork `<fork account>/<repo>-fork` (`KNOWLEDGE.md` "This analysis"),
environment `<repo>-fork`: the upstream's repository name, not the stack or owner (user rule, 2026-12-04; e.g. laravel stack
→ `framework-fork`; existing: one `env/<env>.sh` each). These names win over a
handover's. Collision (that name exists with another parent): the user picks the name, e.g. `<owner>-<repo>-fork`.
1. **Fork check.** `list_repos` with query `<repo>-fork`. Found when an entry has `full_name` exactly `<fork account>/<repo>-fork`,
   `fork: true` and `can_push: true`. Then `add_repo` it with access "push" (pre-approved in the setup script's CLAUDE.md,
   "Trusted repositories"), clone it, and check its parent: `gh api repos/<fork account>/<repo>-fork --jq '.parent.full_name'` must
   print `<owner>/<repo>`. A different parent: stop and tell the user (e.g. on 2026-12-04 the user's `laravel-fork` was a fork of
   `laravel/laravel`; the laravel stack uses `framework-fork`). Names compare case-insensitively.
2. **No fork: give the link and stop.** Never fork or create a repository from the session. Reply, values filled in:
   > Fork needed: open https://github.com/<owner>/<repo>/fork, Owner `<fork account>`, Repository name `<repo>-fork`, keep "Copy the
   > `<default branch>` branch only" checked, then "Create fork". Tell me when it's done.

   An account holds one fork per repository network: if GitHub says `<fork account>` already has one, name it to the user (rename it
   to `<repo>-fork` in its Settings, or delete it). The link carries no query parameters: pre-filling the fork form from the
   URL is untested.
3. **Environment exists?** `list_environments`. If `<repo>-fork` is there: `get_environment` on it; if it is in
   `saved_for_session_repositories` and `switchable_by_you`, `switch_environment` (network only); else tell the user to start
   the next session in it. Done.
4. **Setup script.** Part 1 = the analysis's `env/setup-common.sh` unchanged (keeps the analysis repository trusted, PROTOCOL.md section 0 lessons);
   Part 2 = the stack's needs from the handover (PHP extensions, services), each guarded so a missing repository doesn't fail
   the script. Run the whole script here from the directory that holds the checkouts and see each step work: the tool takes
   only commands the session ran itself. At most 100 lines of at most 200 bytes.
5. **Create it.** `get_environment` (this session), then one sentence to the user (what, why), then `create_environment`:
   name `<repo>-fork`, scope `personal`, repositories `["<fork account>/<repo>-fork", "<analysis repository>"]` (`KNOWLEDGE.md` "This analysis"), `allowed_hosts` = the exact hosts
   of the analysis's `env/allowed-hosts-common.txt` plus what the stack's manifests show it needs (at most 20 per call: with more than 3
   extras, create with the first 3, then add the rest with `update_environment`), `allow_package_managers` and `allow_mcp_servers` true, the setup
   script, `set_environment_variables` with the user's git identity (`GIT_AUTHOR_NAME`, `GIT_AUTHOR_EMAIL`,
   `GIT_COMMITTER_NAME`, `GIT_COMMITTER_EMAIL`; values: the commit identity of `KNOWLEDGE.md` "This analysis", user rule 2026-12-04), `switch_session` `network_only` (with `leave_statement` if `get_environment` returned one). The user approves the
   card; it can't be pre-approved. Declined: don't ask again; write it in the handover's open questions. Approved: ask the
   user to add the wildcard hosts of that file (`*.blob.core.windows.net`) in Settings; the tools refuse wildcards.
6. **Record** the fork and environment names in the stack's section of the board's `current` (board records: `fork_repo`), and
   `fork` in `data/flaky/repos/<owner>~<repo>` (section 2); add the environment to the list
   as `env/<repo>-fork.sh` (format: PROTOCOL.md section 0, "Per-environment file": extra hosts with reasons, variable
   names, Part 2 verbatim after the secret check); the stack's checklist points to it.

## 6. Results (2026-12-03)
| repo | status | handoff |
|---|---|---|
| doctrine/dbal, doctrine/orm, api-platform/core | no | none |
| laravel/framework | scan | `laravel-coordinator` |
| cakephp/cakephp | partial (user: run a full scan) | `cakephp-coordinator` |
| composer/composer | partial (single fix) | `composer-fixer-cmp-01` |
| PHP-CS-Fixer/PHP-CS-Fixer | no (2026-12-04, after reading all failed ci PR logs; watch FixCommandTest::testIntersectionPathMode) | none |
