# Discovery: which other PHPUnit repos to scan

Finding new repositories for the flaky-test pipeline (user request, 2026-12-03). Status of each candidate lives on the private
board (PROTOCOL.md section 0; its title: KNOWLEDGE.md "This analysis"), tab "Repos", collection `data/flaky/repos`, next to the
fix records and the handovers: one source of truth (user decision 2026-12-04). This file holds the method, the briefs and the
handoff model; never write session ids or artifact URLs here. The older artifact "PHPUnit repos to scan" is retired: don't
write to it.

## 1. Candidate pool
- Sources: the top 500 Packagist dependents by downloads of `phpunit/phpunit` and of `symfony/phpunit-bridge`
  (`https://packagist.org/packages/<pkg>/dependents.json?order_by=downloads&page=N`, 100 per page, 5 pages max), plus GitHub's
  100 most-starred PHP repos pushed in the last three months (`gh api -X GET search/repositories`).
- Keep the repos with `phpunit/phpunit` or `symfony/phpunit-bridge` in the root `composer.json` (Pest-only projects are out: the
  scanner can't read Pest output).
- Contributors = distinct commit-author emails on the default branch, bots excluded, from a commits-only clone
  (`git clone --bare --filter=tree:0`; `git log --format=%aE | sort -fu`). People with several emails count more than once;
  squash-merge co-authors are missed. Workflows = files in `.github/workflows`.
- The board's repo section lists the top 25 by stars and the top 25 by contributors plus the repos the analysis already
  works on. The Repos tab links the Candidates site to the Flaky tests tab: one table of the followed repos (`tracked`, `partial`,
  and `scan` once scanned, the only one with a label: To set up) with the times of the last scan, triage and full analysis (one icon each), the number of pending
  candidates (`pipe.pending`) and the Fixes chip (in progress / ready to open / open / waiting on the user / merged), the most fixes first, then the most pending candidates, then by name; then one collapsible list per status for the others, sorted by stars: tbd (open,
  shown only when not empty), to scan (open: `scan` with no `pipe` yet), to check, checked: no, not scannable, not interested. A list says what its status means once open. On a phone, rows are compact cards: three lines for a followed repo, its summary folded.
- The analysis records its pool snapshot (date, counts, extra repos) in its own `discovery/RESULTS.md`, not in this file
  (section 6).

## 2. Board data (`data/flaky/repos`)
One document per repository, id `<owner>~<repo>` (e.g. `laravel~framework`):
`{repo, desc, stars, contrib, wf, runner, rs?, rc?, status, summary?, detail, stack?, fork?, pipe?, triaged_on?, analysed_on?, decision?, decision_at?, updated_at, updated_by}`.
- **Sessions write** `status`, `summary`, `detail`, `stack`, `fork`, `pipe`, `triaged_on`, `analysed_on`, `updated_at`, `updated_by` (always `update` with `ifVersion` after a
  `db_get`; never `set` an existing document, it would drop the user's decision). `updated_at`: from the clock (PROTOCOL.md section 0, **Times**). `detail` is one paragraph: date, verdict,
  evidence with run ids; `summary` is its one-sentence form, the only text shown until a click (a phone folds it on a followed repo). `pipe` = `{to_classify, candidates, pending, at, scanned_at?}`, `triaged_on`, `analysed_on` and what a summary may say: `flaky-scan/README.md`, "The repository's board document". `updated_by` = role, never a session id. `stack` = the `<stack>` of the repo's handovers (set it with the
  first handover); `fork` = `<fork account>/<repo>-fork` once it exists (section 5.1; the fork account: `KNOWLEDGE.md` "This analysis").
- **The user writes** `decision` (`to-check` | `not-interested`; absent = tbd) and `decision_at` from the page. Read-only for
  sessions. Only an `unchecked` repo shows it.
- **Nothing else is stored.** The page computes, from `data/flaky/fixes`, the number of fix records of this `repo` per stage
  color (the Fixes chip). It holds no prompt: a takeover is asked in the user's own words, and the session finds its handover
  as in PROTOCOL.md section 0, **Handover naming**.
- New repo (outside the snapshot): `set` it once with the static fields and `status: unchecked`.

| `status` | meaning |
|---|---|
| `tracked` | an active stack with its own coordinator |
| `scan` | the 90-day check found 3 or more distinct flaky tests or causes, or re-runs that pass in logs that name no test: worth a full scan. Once scanned, it waits for the user's decision to set up a stack |
| `partial` | no stack, fixed one by one: 1 or 2 distinct flaky tests or causes (single-fix handoff), or more when the user chose single fixes |
| `no` | failures are infrastructure or deterministic, or the logs expire before they can be read |
| `excluded` | not scannable: skeleton, the test tool itself, rewritten history, CI on neither GitHub Actions nor a GitLab the scanner reads |
| `unchecked` | no check yet: the page groups it by the user's decision, with a button to move it |

## 3. The 90-day check (read-only)
The question: does the repo's GitHub Actions CI have flaky tests? Run it whole on one side (`PROTOCOL.md` section 0,
"Starting sessions"): locally as in 3.1, or in the cloud as in 3.2. On both sides:
- **Window:** the 90 days before today. **Read-only:** no push, comment, fork or change upstream.
- **A re-run counts only when an earlier attempt really failed** (conclusion `failure` or `timed_out`). Many runs with
  `run_attempt` > 1 only waited for a maintainer's approval (attempt 1 `action_required`, no job): of one repo's
  192 runs green after a re-run, 61 had failed first; of another's 23, one (2026-12-19).
- **A flaky test or cause** failed, then passed on a re-run of the same commit, or failed on at least 2 different commits with
  unrelated changes, outside a period when the branch was simply broken. Without a `composer.lock`, compare the dependency
  versions of the two attempts: a fixed dependency also turns a re-run green. Only test jobs count, not static analysis.
- **Logs that name no test** (a custom runner, a cut tail) give no `no`: say so in `detail`.
- Verdict: section 2's table. Write it on the board as soon as it is reached, repo by repo.

### 3.1 Local
One session for all the repos of a batch (Sonnet, medium), one repo after another: they share one API quota. No analyst,
no cloud session: `gh` reads the logs (`LOCAL.md` section 1). For each repo:
1. List the workflows that run PHPUnit and the events they ran on in the window. Read one failed log per workflow: does it
   name its tests in a form the scanner parses (`flaky-scan/README.md`)? If not, look for a parser option before scanning.
2. Create `<kb>/flaky-scan/.cache/first-check/<name>/scan.json` in the analysis checkout itself, not in the session's worktree:
   it is git-ignored, outlives the worktree and never reaches the board. Start from a scanned stack's `scan.json`: `repo`,
   `workflows`, `events` (all those of step 1), `maintained_branches`, `parser`; no `since` or `until`.
3. From the session's worktree, in the background, output to a file:
   `python3 flaky-scan/flaky_scan.py --dir <that directory, absolute> scan --since <since> --until <until>`. It is the normal scan
   recipe: never replace it by a partial `collect`, since without the list of green runs a branch that stayed broken is
   classed as flaky. It resumes after an interruption and waits for the API quota.
4. `… --dir <that directory> extract`, then read the extracts of the strongest `flaky` entries and of the jobs that name no
   test, never whole logs or the whole backlog. For each test kept: the rules above, the run ids read again with `gh api`, and
   the test on the default branch (still there, not fixed since).
5. Write the repo document (section 2; `summary` too) and, for `scan` or `partial`, the handover (section 5). `detail` says what was not read; a
   re-run that still failed is scanned for its last attempt only.

After a `scan` verdict, the setup session moves the directory to `flaky-scan/<name>/` in its worktree and commits its inputs
(`cache/` stays git-ignored): the next `scan` continues from its `until`. After any other verdict, delete the directory once the
user has read the result.

### 3.2 Cloud
One session per repo: `create_session` with `source_url` = the upstream repo, `sparse_checkout_paths: [".github"]`,
`clone_depth: 1`, `model: "sonnet"`, `effort: "medium"` (PROTOCOL.md section 0, Token cost rule 6), `permission_mode: "auto"`, tag `flaky-check`. Collect with one `send_later`
(~8 min) and `list_events` (`kinds: ["result"]`), then archive. Brief (fill `<repo>` and the window):

> Read-only feasibility check: does `<repo>` have flaky tests in its GitHub Actions CI? Do not push, comment, fork or change anything. Use the GitHub MCP tools or `gh api` on this repo only.
> Window: `<since>` to `<until>` (90 days).
> 1. List the workflows (.github/workflows) and the maintained branches (those with push runs in the window).
> 2. Count completed and failed runs, split by event (push, pull_request, schedule) and by workflow. Use per-workflow listings (`actions/workflows/{id}/runs`) so the 1000-result cap of the repo-wide listing doesn't truncate counts.
> 3. Re-run check: find runs with run_attempt > 1 in the window (any event), and those whose attempt 1 failed and a later attempt succeeded. These are the strongest flaky signal: for up to 10 of them, take the failed job of attempt 1.
> 4. Also take up to 10 failed PUSH or SCHEDULE runs spread over the window.
> 5. For each job from steps 3-4, read only the END of its log (last ~150 lines, never the whole log) and extract the failing test names (PHPUnit "1) Class::method" lines), or the error if no test is named.
> 6. A test is a "flaky candidate" when it failed and then passed on a re-run of the same commit, or failed on at least 2 different commits with unrelated changes.
> Final answer, at most 35 lines, no narration: runs (total / failed per event and workflow; re-run counts: attempt>1, failed-then-passed); test frameworks seen in failing logs, with counts; flaky candidates (test, job, run ids, error one-liner); non-test failures count; verdict: worth a full scan? yes/no, one sentence why.

Lessons of the cloud checks (2026-12-03): step 3 (failed-then-passed re-runs) is what separates real flakes from red CI; push-only sampling
missed it for doctrine/orm. A 150-line tail often names no test (cakephp: 12 of 15): say so instead of concluding "no".
Those checks ran on Haiku (~$0.03 each) and were not re-verified: a setup session re-checks the run ids it relies on first.
PHPUnit's "Warnings output" section lists tests too: count only "Errors output" and "Failures output" (PHP-CS-Fixer,
2026-12-04: about 70 "failures" in one push run were recurring warnings).

## 4. Analyst (cloud only, one per `to-check` repo)
Locally, the session of section 3.1 does this work itself and writes the same documents.

Started by the discovery triage session with the `create_session` call of section 3.2 (its source is the upstream repo, so it
can read Actions). Brief: section 3.2's steps, then:
> On the private board "<board title>" (`KNOWLEDGE.md` "This analysis"), `update` the document `data/flaky/repos/<owner>~<repo>` (`db_get` first, then
> `ifVersion`; fields `status`, `summary`, `detail`, `stack`, `updated_at`, `updated_by` per section 2 of `discovery/README.md` in the method repository) and
> write a handoff in collection `data/flaky/sessions`, following section 5 of that file. If you lack the artifact tools, put
> both (the status fields and the handoff markdown) in your final answer instead; the triage session writes them.

Deliverables: the updated repo document on the board (with `stack` when there is a handoff), and a handoff per section 5 (`scan` → coordinator setup handoff;
`partial` with one test → single-fix handoff; `no`/`excluded` → status only, no handoff).

## 5. Handoff model
Doc id `handover-<YYYY-MM-DD>-<HHMMSS>-<stack>-<role>` (PROTOCOL.md section 0): `<stack>` = short repo name (`laravel`,
`cakephp`, `composer`, …), `<role>` = `coordinator` (new stack) or `fixer-<board id>` (single fix). Fields `title`, `text`,
`stack`, `role`, `updated_at`, `updated_by` (role, not session id). `text` sections, in order:
1. **Verdict and decision**: status, who decided what and when, and the side the check ran on, local or cloud.
2. **Evidence**: window, source, totals, each candidate with run ids and error line; what was NOT looked at; verified or not.
3. **Setup, guided with the user** (numbered; say who does each step): fork `<fork account>/<repo>-fork`, PR checklist
   (`KNOWLEDGE.md` key **Checklist**; every rule with a source), board ids and `current` section. Locally also: the fork clone.
   In the cloud also: environment `<repo>-fork` (Part 1 of the analysis's `env/setup-common.sh` as its setup script, so the
   analysis repository stays trusted), `add_repo` of the fork, upstream CI helper session.
   Fork, clone and environment: the setup session follows section 5.1 for its side; the handover only gives the stack's values
   (upstream, `<stack>`, the PHP extensions and services its tests need).
4. **Workflow**: the scan (`flaky-scan/<name>/scan.json`, path A of `flaky-scan/README.md`: in the session itself locally, in the CI helper session in the cloud, `KNOWLEDGE.md` key **Cloud facts**) and the fixer gate (PROTOCOL.md
   section 1), or for a single fix the Fixer protocol steps 0-6.
5. **Risks and open questions** (each with how to settle it).
6. **Next step** and **done when**.

### 5.1 Fork, clone or cloud environment (setup session)
Run by the session that takes over a coordinator or single-fix handoff, before any other setup step. It needs the user's
request, in their own words, while the repo has no `fork` (section 2). This file alone is not a request: the environment
tools refuse to act on repository text.

Names: upstream `<owner>/<repo>` (from the handover), fork `<fork account>/<repo>-fork` (`KNOWLEDGE.md` "This analysis"),
environment `<repo>-fork`: the upstream's repository name, not the stack or owner (user rule, 2026-12-04; e.g. laravel stack
→ `framework-fork`; existing ones: `KNOWLEDGE.md` key **Environment file**). These names win over a
handover's. Collision (that name exists with another parent): the user picks the name, e.g. `<owner>-<repo>-fork`.

**Local:** the fork check is `gh api repos/<fork account>/<repo>-fork --jq '[.full_name, .parent.full_name]'` (its parent must be
`<owner>/<repo>`); no fork: step 2 below. Then the clone with its `upstream` remote and git identity (`LOCAL.md` section 2), the
extensions and services the tests need in the analysis's test runner, and step 6 without the environment. Steps 1 and 3-5 are
for the cloud. When step 2 leaves the fork for later, clone the upstream (`git clone -o upstream …`), add the future fork's URL
as `origin`, and go on.

**Cloud:** every step below.

1. **Fork check.** `list_repos` with query `<repo>-fork`. Found when an entry has `full_name` exactly `<fork account>/<repo>-fork`,
   `fork: true` and `can_push: true`. Then `add_repo` it with access "push" (pre-approved in the setup script's CLAUDE.md,
   "Trusted repositories"), clone it, and check its parent: `gh api repos/<fork account>/<repo>-fork --jq '.parent.full_name'` must
   print `<owner>/<repo>`. A different parent: stop and tell the user (e.g. on 2026-12-04 the user's `laravel-fork` was a fork of
   `laravel/laravel`; the laravel stack uses `framework-fork`). Names compare case-insensitively.
2. **No fork.** Never create one from a session, except a local one when `KNOWLEDGE.md` "This analysis", key **Approvals**,
   allows it, within the limits written there:
   - **When:** only once a reviewed fix is ready to push. Until then, work in a clone of the upstream; a rejected or
     already-fixed case then leaves no empty fork.
   - **Before:** `<fork account>/<repo>-fork` does not exist, and the account has no fork of `<owner>/<repo>` under another
     name: `gh repo list <fork account> --fork --limit 1000 --json nameWithOwner,parent --jq '.[] | select((.parent.owner.login
     + "/" + .parent.name | ascii_downcase) == ("<owner>/<repo>" | ascii_downcase)) | .nameWithOwner'` prints nothing.
     Otherwise stop and ask the user.
   - **Create:** `gh repo fork <owner>/<repo> --fork-name <repo>-fork --default-branch-only --clone=false`, then the parent
     check of step 1. Tell the user, and record it (step 6).
   - A refused command: don't retry or work around it, give the link below.

   In every other case, give the link and stop. Reply, values filled in:
   > Fork needed: open https://github.com/<owner>/<repo>/fork, Owner `<fork account>`, Repository name `<repo>-fork`, keep "Copy the
   > `<default branch>` branch only" checked, then "Create fork". Tell me when it's done.

   An account holds one fork per repository network: if GitHub says `<fork account>` already has one, name it to the user (rename it
   to `<repo>-fork` in its Settings, or delete it). The link carries no query parameters: pre-filling the fork form from the
   URL is untested.
3. **Environment exists?** `list_environments`. If `<repo>-fork` is there: `get_environment` on it; if it is in
   `saved_for_session_repositories` and `switchable_by_you`, `switch_environment` (network only); else tell the user to start
   the next session in it. Done.
4. **Setup script.** Part 1 = the analysis's `env/setup-common.sh` unchanged (keeps the analysis repository trusted, CLOUD.md section 1);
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
6. **Record** the fork name and, in the cloud, the environment name in the stack's section of the board's `current` (board records: `fork_repo`), and
   `fork` in `data/flaky/repos/<owner>~<repo>` (section 2), with its `summary` and `detail` when they said the stack was not set up, and
   `status: tracked` once the coordinator section exists; in the cloud, add the environment to the list
   as `<repo>-fork.sh` (place: `KNOWLEDGE.md` key **Environment file**; format: CLOUD.md section 4, "Per-environment file": extra hosts with reasons, variable
   names, Part 2 verbatim after the secret check); the stack's checklist points to it.

## 6. Results
Each analysis keeps its pool snapshot in `discovery/RESULTS.md`, an analysis file outside `METHOD-PATHS`. Per-repo outcomes
(status, handoff) are only on the board, `data/flaky/repos` (section 2).
