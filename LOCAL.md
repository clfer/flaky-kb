# Working from a local Claude Code session (a laptop)

`PROTOCOL.md` holds the rules for every session. This file adds what is **specific to a local session**. A process
runs whole on one side, local or cloud (`PROTOCOL.md` section 0, "Starting sessions"); section 4 says what a change of
side between two processes needs. Its counterpart for cloud sessions (claude.ai/code) is `CLOUD.md`, which a local
session can skip.

A local session reads `PROTOCOL.md` sections 0-1, then this file, then the status board.

## 1. Local or cloud: which work goes where
| Work | Local | Cloud |
|---|---|---|
| KB edits, candidate triage from committed data, board writes | yes (board tools: `PROTOCOL.md` section 0) | yes, with board tools (`PROTOCOL.md` section 0) |
| First check of candidate repos | yes: one session for all of them, `discovery/README.md` section 3.1 | one analyst session per repo, section 3.2 there |
| Setup of a new stack (fork, checklist, first scan) | yes: the local steps of `discovery/README.md` section 5.1, no cloud environment | the cloud steps of that section |
| Scan (`collect`, `resolve`: Actions runs and job logs) | yes: path A of `flaky-scan/README.md` with `gh` on the laptop. Actions logs of a public repository are readable with any authenticated `gh`, so no CI helper sub-session | CI helper session sourced from the upstream repo (`KNOWLEDGE.md` key **Cloud facts**) |
| Fixer steps 0-3 (triage, mechanism, injected repro, fix) | yes: a worktree of the local fork clone, tests through the analysis's test runner (section 2) | yes |
| Reviewer (Fixer protocol step 5) | a separate local session (`PROTOCOL.md` section 1, "Reviewer") | reviewer subagent |
| PR prep (step 6: PR text, compare link, board write) | yes; the session pushes (section 3) | yes; the session pushes |
| `/flaky-kb-board-refresh` | yes: local path of the skill (`gh api` reads the PRs of public repositories directly) | yes |

## 2. Prerequisites
- **`gh` authenticated** (`gh auth status`) with read access to public repositories: scans, duplicate searches,
  board refresh.
- **The analysis's test runner**, set up for a local session as `KNOWLEDGE.md` "This analysis" ("Test runner")
  says, e.g. a container image built once from the analysis checkout. Cloud-only pitfalls it lists do not apply.
- **Local clones of the stacks' forks** (`<fork account>/<repo>-fork`, `KNOWLEDGE.md` "This analysis"), placed so
  that the analysis checkout is reachable from a fork worktree by the path "This analysis" gives (`<kb>` below), each
  with the upstream as remote `upstream`:
  `git clone https://github.com/<fork account>/<repo>-fork && git -C <repo>-fork remote add upstream https://github.com/<owner>/<repo> && git -C <repo>-fork fetch upstream`.
- **Git identity on fix branches** per `PROTOCOL.md` section 1 step 6a (noreply address, unsigned). A machine's
  global identity and signing may differ, so never rely on them: pass the identity on each commit,
  `git -c user.name='<name>' -c user.email=<email> -c commit.gpgsign=false commit …` (the commit identity of
  `KNOWLEDGE.md` "This analysis"), or set it once in the fork clone's local config (`git -C <fork> config user.name …`,
  `user.email …`, `commit.gpgsign false`). The same identity applies to every commit in the analysis repository and in
  the method repository, merges included: set it in the local config of each of their clones (scratch ones too), since
  `git merge` and `git pull` make commits that no `-c` on the command line reaches.
- **The analysis checkout** (`<kb>`) with the remote `method`, push URL `DISABLED` (`METHOD-PATHS` header). A method
  change is made in a clone of the method repository, never in `<kb>`.

## 3. Rules that change
- **Two worktrees per fixer, never a shared checkout** (user rule, 2026-12-17):
  - **The fix**, in a worktree of the fork clone:
    `git -C <fork> worktree add ../<fork>-fix-<slug> -b fix-<slug> upstream/<base>`, then install the dependencies and
    run every test through the analysis's test runner (`KNOWLEDGE.md` "This analysis"), on every branch, never with
    the host's own tools unless the runner says so. Remove the worktree once the fix is final
    (`git -C <fork> worktree remove ../<fork>-fix-<slug>`); the branch stays.
  - **Its KB work** (claim, `manual.json`, `causes.json`, repro notes, `KNOWLEDGE.md` rows), in a worktree of the
    analysis repository: start the fixer with `start_session` `use_worktree: true` from the analysis checkout (the app
    puts it in `.claude/worktrees/<name>` on `claude/<name>`). The analysis checkout itself (`<kb>`, read by fork
    worktrees and reviewers) stays on `main`, with no session's commits; nobody works on a long-lived shared branch.
    `out/` is git-ignored, so run `flaky_scan.py --dir flaky-scan/<dir> all` in the worktree before reading candidates.
- **The fixer pushes its own work** (user rule, 2026-12-17; never a force-push without the user's yes):
  - **KB commits go straight to `main`, landed by their author**, not handed to a merger: the author knows what its
    change means, a merger would have to rediscover it, and KB commits are small. Push the claim as soon as it is
    committed (a claim is visible to other sessions only once on `main`), then again at the end (step 8):
    `git pull --no-rebase origin main && git push origin HEAD:main`; on a rejected push, the same again. The pull
    makes a merge commit, so the identity of section 2 is set first; never rebase (`PROTOCOL.md` section 0).
    Conflicts: in `manual.json` or `causes.json`, take `origin/main`'s side (`git checkout --theirs <file>`) and re-run
    your own `annotate` / `cause` commands; in prose files, keep both sides. If a conflict needs a judgement on another
    session's content, stop and ask the user; don't push a branch for someone else to merge.
  - **The fix branch**, once the reviewer is `GREEN` (step 7): `git -C <worktree> push -u origin fix-<slug>`.
    `/flaky-kb-board-refresh` writes `pushed_at`. The user still opens the upstream PR.
  - **When done** (the fix pushed and its KB commits on `main`, or the fixer stops), remove the KB worktree as well:
    the app's worktree cleanup, or `git -C <kb> worktree remove .claude/worktrees/<name>` and
    `git -C <kb> branch -d claude/<name>` (`-d` refuses while a commit is not on `main`).
- **Where handovers live** is an analysis setting: `KNOWLEDGE.md` "This analysis", key **Handovers**.
- **Board tools:** `PROTOCOL.md` section 0, **Board tools**: the desktop app's local sessions have the
  `claude-artifacts` tools (since 2026-12-08), with the action names mapped there.
- **The local session's account must be an editor of the board** (or its owner). A refused write means it is not:
  stop and ask the user, don't route the write through another session.
- **Candidates tab data, any editor account:** a session publishes the rows with `board-ops` and `db_write` from any
  account that is an editor of the board (`board/README.md` section 2 (b)). Uploading the three
  files is the owner's, from the board's settings view or by a session of the owner's account ((c)); initialising the
  database is the owner's, from that view; a re-initialisation from files
  picked on disk is open to any editor there ((c)). The batch, answer and listing files stay outside the worktree's
  tracked files (`flaky-scan/out/` is git-ignored; the listings under `/tmp`).
- **Starting another session** (reviewer): `start_session` of the desktop app, not `create_session`; no cloud
  environment, `add_repo` or `permission_mode` rule of `CLOUD.md` applies. The "Session titles" rule of `PROTOCOL.md`
  section 0 does: the fixer renames itself once its board record is claimed, and titles its reviewer.
- **Do not apply locally:** all of `CLOUD.md` (environments and their sync, `add_repo` approvals, the session proxy, the
  GitHub connector workarounds), blocked hosts, the CA bundle.
- **Tool output to a file, then `tail`/`grep` it** (phpunit, composer, docker, CI logs), as in `PROTOCOL.md`
  section 0 "Token cost" rule 3; write it outside the worktree (e.g. under `/tmp`).

## 4. Changing side between two processes
A fix, a check, a setup or a scan never changes side on its way (`PROTOCOL.md` section 0, "Starting sessions"): finish it
where it started, or wait for that side. Between two processes the user may change side, e.g. a stack scanned locally and
fixed in the cloud, or a later rework of a PR, which is a new process. The state that moves is the board record (stage,
`fix_branch`, `note`), the latest handover document, what is on the analysis's `main` and the pushed fix branch; nothing
else (a local `cache/` stays behind).
- **Local, then cloud:** the local session has landed its KB commits on `main`, pushed its fix branch if there is one
  (section 3), and written the board record and the handover. A stack set up locally has no cloud environment yet: the first
  cloud session follows the cloud steps of `discovery/README.md` section 5.1.
- **Cloud, then local:** the cloud session has done the same. Locally: the fork clone of section 2 if it is missing,
  `git -C <kb> pull --no-rebase origin main` (a merge commit when `<kb>` has commits of its own: identity of section 2),
  then the handover. For a rework:
  `git -C <fork> fetch origin && git -C <fork> worktree add ../<fork>-fix-<slug> fix-<slug>`.
