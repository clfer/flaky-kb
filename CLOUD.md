# Working from a cloud session (claude.ai/code)

What applies only to cloud sessions: the GitHub proxy, sub-sessions, cloud environments, scheduled tasks. This file
belongs to the method (`METHOD-PATHS`). `PROTOCOL.md` holds the rules for every session; `LOCAL.md` is this file's
counterpart for a laptop. What this analysis measured in its own environments (hosts, PHP versions, CI helper):
`KNOWLEDGE.md` key **Cloud facts**.

A cloud session reads `PROTOCOL.md` sections 0-1, then this file, then the status board.

## 1. Reaching GitHub from a cloud session
- Every github.com / api.github.com request goes through the session proxy; for a repo not attached to the session it answers 403 "GitHub access to this repository is not enabled for this session". `add_repo` read access on a public repo attaches nothing: anonymous git fetch works (including `refs/pull/N/head`), the API doesn't. `add_repo` push for a repository outside the user's account was refused by the permission classifier; don't route around a refusal from another session.
- request_credential does not cover GitHub; a token goes in the environment's Network secrets, entered by the user.
- **GitHub connector (tested 2026-12-03):** the `mcp__github__*` tools (api.githubcopilot.com, the user's account) are **not** behind the proxy's repo gate. From a session not attached to the upstream repository, `pull_request_read` returned the PR, check runs, combined status, reviews, comments and review threads of upstream PRs, while `gh api` on the same PR answered 403. Not covered: Actions job logs (this toolset has no `actions_list`/`get_job_logs`: still a CI helper session sourced from the upstream repo, which reads them with `gh api`, `KNOWLEDGE.md` key **Cloud facts**, "CI helper") and the issue timeline (draft/ready, labels, pushes). Scheduled-task sessions had no `mcp__github__*` tools on 2026-11-29 (section 5); not retested. Write tools (create PR, comment, merge) exist; untested, and upstream PRs are still opened by the user. The sub-session method below is now only a fallback for the timeline.
- **Reading an upstream PR's checks, reviews and timeline (tested 2026-11-29):** the proxy's repo gate answers 403 for any repo not attached to the session, with or without the user's token (`gh`, `curl` with Bearer, anonymous). Working method: a **sub-session** started with `create_session` and `source_url` = the upstream repo (`sparse_checkout_paths: [".github"]`, `clone_depth: 1`, `model: "haiku"`, the analysis's own environment (`KNOWLEDGE.md` "This analysis"), not Default): ~20 s and ~$0.007 per repo. Rules learned:
  - Put the whole task in its first prompt: it treats later `send_message` text from another session as untrusted and won't act on it.
  - Cloning the analysis repository and running its scripts there was refused by the safety check ("Undermining Oversight") until the environment's CLAUDE.md declared it a trusted repository of the user's ("Trusted repositories" section of Part 1 of the setup script, section 4; first used on 2026-11-29). A new environment needs the same section.
  - Collect the results with one `send_later` (1 min) and `list_events` (`kinds: ["result"]`), not one wake per sub-session; archive them afterwards.
  - Bot accounts without a `[bot]` suffix exist; filter them by name (`KNOWLEDGE.md` "This analysis", key **Bots to ignore**).

## 2. Approvals
- **Approvals:** the user approves `add_repo` in each new session itself; an approval relayed from another session isn't enough (2026-11-28). Standing exceptions the user granted: `KNOWLEDGE.md` "This analysis", key **Approvals**.
- **The method repository:** taking the method needs no `add_repo`, since an anonymous `git fetch` of a public repository works (section 1). Changing it needs `add_repo` with access "push" on the method repository, approved like any other unless the analysis's **Approvals** cover it.

## 3. Starting a session
- **User rule:** every new session (create_session) starts with `permission_mode: "auto"`, unless the user explicitly asks for another mode.
- Titles: `PROTOCOL.md` section 0, "Session titles".

## 4. Cloud environments
- **Cloud environments (user rule, 2026-12-04):** every creation or change of a Claude Code cloud environment goes through a call from the session (`create_environment`, `update_environment`); the user approves the card when needed. Send the user to Settings only for what those tools can't change. Every new environment sets `GIT_AUTHOR_NAME`, `GIT_AUTHOR_EMAIL`, `GIT_COMMITTER_NAME`, `GIT_COMMITTER_EMAIL` (values: the commit identity in `KNOWLEDGE.md` "This analysis"); an environment found without them gets them in an `update_environment` call. Also in Part 1 of the analysis's setup script (next point).
- **Common setup files of the analysis.** Every environment of an analysis runs one setup script in two parts: Part 1, common to all its environments (the environments' CLAUDE.md: trusted repositories, standing approvals, identity), and Part 2, the environment's own. The analysis repository keeps Part 1 in `env/setup-common.sh` and the hosts every environment allows in `env/allowed-hosts-common.txt`. Both are analysis files, not method files (`METHOD-PATHS` header): their text names the analysis's own repositories.
- **Lazy sync of Part 1 (user rule, 2026-12-04):** `update_environment` edits only the environment the session runs in. So at start, a session compares its environment's setup-script Part 1 (`get_environment`) with the analysis's `env/setup-common.sh` Part 1; if they differ, or the git identity variables are missing, it sends one `update_environment` card for its own environment (Part 1 replaced, Part 2 kept, missing variables added). It also compares the environment's allowed hosts with the analysis's `env/allowed-hosts-common.txt` and adds the missing exact hosts in that same single card (never removes per-env extras); a missing wildcard (`*.blob.core.windows.net`): tell the user to add it in Settings, as the tools refuse wildcards. No session moves to another environment only to sync it.
- **No pipeline session on Default (user decision, 2026-12-04):** start analysis-wide work (coordinator, discovery, board, cross-stack) in the analysis's own environment and each stack in its `<repo>-fork` environment (names: `KNOWLEDGE.md` "This analysis"); `create_session` passes that `environment_id` (`list_environments`), never the Default one.
- **Per-environment file (user decision, 2026-12-04):** the stack's `<env>.sh` (`KNOWLEDGE.md` key **Environment file**) is the registry of environments and holds, for its environment, the extra hosts (`# hosts` line, beyond `env/allowed-hosts-common.txt`, each with a reason; wildcards are Settings-only), the variable names (`# vars`, never values) and Part 2 verbatim (everything after the first `CLAUDEMD` line of the setup script). The repository is the intended state, the environment is what runs: change the file first, then one `update_environment` card. At start, after the Part 1 check, a session in `<env>`:
  1. No such file, or its Part 2 "not versioned yet": copy Part 2 from `get_environment` into it. **Public repository:** before committing, grep it for `token`, `auth`, `http-basic`, `bearer`, `password`, `secret`, `ghp_`, `github_pat_` (case-insensitive); any match: stop and ask the user. Two sessions racing: the first push wins; the other pulls (`git pull --no-rebase origin main`, never a rebase: `PROTOCOL.md` section 0; the pull makes a merge commit, so the environment's `GIT_AUTHOR_*` and `GIT_COMMITTER_*` variables of point **Cloud environments** above must hold the commit identity) and drops an identical copy.
  2. The environment has a host the file lacks: add it to `# hosts` with "reason unknown, found in env <date>" and ask the user once. The file lists a host the environment lacks: ask the user (they may have removed it in Settings); never re-add it on your own.
  3. Part 2 differs from the file with no commit explaining it: ask the user which one wins.
  4. Variable names differ: update `# vars`; values are never compared (`get_environment` returns names only).
  Host lists of other environments are readable with `get_environment(environment_id)`; their Part 2 is not.

## 5. Scheduled check-ins
Test on 2026-11-29 (one-shot task, `create_new_session_on_fire`, a fork environment): the fresh session had **no repos checked out** (the environment's saved repositories aren't cloned), **no `mcp__github__*` tools** (`create_trigger` refuses `connectors` for this organization) and no `create_trigger`; it had the board (Artifact, ArtifactData), `Agent` and `SendMessage`. Cost of the cold check: $0.29, ~60k context. So:

- read-only checks (board, PR state through `gh api -X GET search/issues`) → a fresh session per fire, with a standalone brief;
- board PR stages → `/flaky-kb-board-refresh` on demand (`PROTOCOL.md` section 0, Live status board), not a scheduled task;
- anything that needs a checkout, a push or the GitHub MCP tools → fire into the owning session, and only within 55 min of its last turn; otherwise wait for the user or the next event.

## 6. Handover: retarget scheduled tasks (user rule, 2026-11-23)
- **First choice (2026-11-29):** avoid scheduled tasks that fire into a session (`PROTOCOL.md` section 0, Session lifecycle). At an idle handover (its rule 2) there is no successor yet: list each task (id, name, cron, full prompt) in the handover document and disable it; the successor recreates what it still needs. The mechanics below apply when a successor already exists.
- **Expected:** when a session hands over, moving its scheduled tasks to the successor is part of the handover. It needs no separate approval.
- **Mechanics:** `update_trigger` can't change `persistent_session_id`, so recreate each task: `get_trigger` → `create_trigger` (same name, cron, prompt; `persistent_session_id` = successor) → check the new task exists → `delete_trigger` the old one. Losing the old run history is accepted. Fix stale session IDs in the prompt while you're at it.
- **Order:** start the successor (its brief lists the tasks it inherits) → retarget → tell the coordinator the new session ID → archive the old session.
- **Who retargets — weigh it each time:**
  - *Predecessor (default):* already knows the task IDs, prompts and reasons; each call is expensive on a large context, but there are few calls.
  - *Successor:* cheap calls, but it must rediscover the tasks (`list_triggers`) from a brief and starts with less context, so it may garble or miss a prompt.
  - *Dedicated agent whose only job is the retarget:* small, clean context, but one more session to brief. Worth it when the predecessor is past the 300k handover threshold and has many tasks.
- **If blocked** (e.g. the safety check denies `create_trigger`): message the successor with each task's ID, name, cron and full prompt, so it can recreate it or ask the user. Never archive while a task still points at the old session without the successor knowing.
