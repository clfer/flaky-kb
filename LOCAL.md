# Working from a local Claude Code session (a laptop)

`PROTOCOL.md` and `KNOWLEDGE.md` describe cloud sessions (claude.ai/code) and stay the reference. This file lists
only what **differs in a local session**, so a fix can be worked on locally or in the cloud and move between the two
(section 4). Where this file says nothing, they apply unchanged.

A local session reads `PROTOCOL.md` sections 0-1, then this file, then the status board.

## 1. Local or cloud: which work goes where
| Work | Local | Cloud |
|---|---|---|
| KB edits, candidate triage from committed data, board writes | yes (board tools: section 3) | yes (ArtifactData) |
| Scan (`collect`, `resolve`: Actions runs and job logs) | yes: path A of `flaky-scan/README.md` with `gh` on the laptop. Actions logs of a public repository are readable with any authenticated `gh`, so no CI helper sub-session | CI helper session sourced from the upstream repo (`KNOWLEDGE.md` section 2) |
| Fixer steps 0-3 (triage, mechanism, injected repro, fix) | yes: a worktree of the local fork clone, PHP through Docker (`php84.sh`, section 2) | yes |
| Reviewer (Fixer protocol step 5) | a separate local session (`PROTOCOL.md` section 1, "Reviewer") | reviewer subagent |
| PR prep (step 6: PR text, compare link, board write) | yes; the user pushes the branch (section 3) | yes; the session pushes |
| `/flaky-kb-board-refresh` | yes: local path of the skill (`gh api` reads the PRs of public repositories directly) | yes |

## 2. Prerequisites
- **`gh` authenticated** (`gh auth status`) with read access to public repositories: scans, duplicate searches,
  board refresh.
- **Docker** running. Build the image once from the flaky-kb checkout: `docker build -t sf-php84 -f php84.Dockerfile .`
  No CA bundle and no proxy build argument: the Dockerfile and `php84.sh` add them only when present (cloud).
  `php84.sh` mounts the host's `composer` (the standalone phar on the `PATH`), the worktree and its main git
  directory, and runs as the calling user, so files in the worktree stay yours. The `KNOWLEDGE.md` section 2 pitfalls
  about the proxy variables and about root in the container (`chmod 0` tests) do not apply.
- **Local clones of the stacks' forks** (`<fork account>/<repo>-fork`, `KNOWLEDGE.md` "This analysis"), placed so
  that the analysis checkout is reachable from a fork worktree by the path "This analysis" gives (`<kb>` below), each
  with the upstream as remote `upstream`:
  `git clone https://github.com/<fork account>/<repo>-fork && git -C <repo>-fork remote add upstream https://github.com/<owner>/<repo> && git -C <repo>-fork fetch upstream`.
- **Git identity on fix branches** per `PROTOCOL.md` section 1 step 6a (noreply address, unsigned). A machine's
  global identity and signing may differ, so never rely on them: pass the identity on each commit,
  `git -c user.name='<name>' -c user.email=<email> -c commit.gpgsign=false commit …` (the commit identity of
  `KNOWLEDGE.md` "This analysis"), or set it once in the fork clone's local config (`git -C <fork> config user.name …`,
  `user.email …`, `commit.gpgsign false`). The same identity applies to KB commits in the analysis repository.

## 3. Rules that change
- **One local session per fix, in its own `git worktree`** of the fork clone:
  `git -C <fork> worktree add ../<fork>-fix-<slug> -b fix-<slug> upstream/<base>`, then the steps of
  `KNOWLEDGE.md` section 2 "PHP 8.4" from step 3 (`WD=$PWD ../flaky-kb/php84.sh php /usr/local/bin/composer install …`).
  Use `php84.sh` on every branch, not the host PHP. Remove the worktree once the fix is final
  (`git -C <fork> worktree remove ../<fork>-fix-<slug>`); the branch stays.
- **The session never pushes**, neither the fix branch nor the analysis repository's `main`, and never force-pushes. When a push is the
  next step, it hands the user the exact command in a `bash` block, e.g.
  `git -C <worktree> push -u origin fix-<slug>` or `git -C <kb> pull --rebase origin main && git -C <kb> push origin main`.
  Commits stay local until the user pushes: a claim or a `manual.json` change is visible to other sessions only once
  pushed, so the board record is the claim (`PROTOCOL.md` section 1 step 1).
- **Handovers stay board documents** in `data/flaky/sessions`, with the same naming as cloud (`PROTOCOL.md`
  section 0, "Handover naming"), never local files only: a cloud session must be able to take over.
- **Board tools:** the claude-artifacts tools instead of ArtifactData. Find the board with `list_artifacts`
  (`query`: the board title, `KNOWLEDGE.md` "This analysis") and use its slug; never write it in this repository. `get` → `db_get`
  (`path: "data/flaky/fixes/fix-NN"`); `query` → `db_query` (`where` as a list of `{field, op, value}`, `orderBy`);
  `list` → `db_list`; `set` / `update` / `batch` → `db_write` with one or several `ops` (`ifVersion` = the version
  read; several ops commit all or none); `str_replace` → `db_str_replace`. There is no `out_dir`: query with a
  `where` and a `limit` narrow enough to keep the result small.
- **The local session's account must be an editor of the board** (or its owner). A refused write means it is not:
  stop and ask the user, don't route the write through another session.
- **Candidates tab data needs the board owner's account:** `upload_asset` refuses the three JSON files from any other
  account, so a session of another account writes only the page and notes "Candidates tab stale" in its handover
  (`PROTOCOL.md` section 0, "Candidates tab data").
- **Starting another session** (reviewer): `start_session` of the desktop app, not `create_session`; no cloud
  environment, `add_repo` or `permission_mode` rule of `PROTOCOL.md` section 0 "Starting sessions" applies.
- **Do not apply locally:** cloud environments and their sync (`env/`, "Lazy sync of Part 1"), `add_repo` approvals,
  the session proxy and blocked hosts, the CA bundle, the GitHub connector workarounds of section 0 "Lessons".
- **Tool output to a file, then `tail`/`grep` it** (phpunit, composer, docker, CI logs), as in `PROTOCOL.md`
  section 0 "Token cost" rule 3; write it outside the worktree (e.g. under `/tmp`).

## 4. Moving a fix between local and cloud
The state that moves is the board record (stage, `fix_branch`, `note`), the latest handover document and the pushed
fix branch; nothing else.
- **Local → cloud:** commit on the fix branch, record the state on the board and write the handover; the user pushes
  the fix branch and the analysis repository's `main` (commands from the session). The cloud session fetches `fix-<slug>` from the fork
  and follows the handover.
- **Cloud → local:** the cloud session pushes its fix branch and writes its handover. Locally:
  `git -C <fork> fetch origin && git -C <fork> worktree add ../<fork>-fix-<slug> fix-<slug>`, then
  `git -C <kb> pull --rebase origin main`, then the handover.
