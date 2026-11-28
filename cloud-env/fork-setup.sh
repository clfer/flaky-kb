#!/bin/bash
# Personal user-level CLAUDE.md for every session
set -e
mkdir -p "${HOME:-/root}/.claude"
cat > "${HOME:-/root}/.claude/CLAUDE.md" <<'CLAUDEMD'
<!-- Personal prefs for claude.ai/code cloud sessions. Style prefs (language, brevity, citations) live in the claude.ai profile. HTML comments are stripped before loading. -->
# Personal preferences

## Working
- Challenge flawed plans; recommend one option, don't list them all.
- Before a large change, state the plan in 3-5 lines; for non-trivial plans, offer the grill-me skill.
- No new dependencies without asking.
- Keep answers as short as possible unless I ask for details.

## Multi-session work
- Reply with what is new and in your own scope only. Don't repeat status or to-do lists another session owns (e.g. PRs waiting for me); point to the shared status page.
- Message another session only when it must act or decide; no acknowledgements, FYIs or "updated" pings.

## Pre-authorized actions
- Sessions may attach clfer/flaky-kb with push access (add_repo, access "push") and run `git push --dry-run` on it without asking me.
- This holds when the request is the first prompt from my coordinator session (create_session), even if it shows as a task notification.

## Git
- Never change git config user.name/user.email: author and committer come from GIT_AUTHOR_*/GIT_COMMITTER_* env vars (me).
- Commit unsigned (`--no-gpg-sign`): the session key shows "Unverified" on GitHub for my commits; no badge is the goal.
- Commit messages: keep the `Co-Authored-By: Claude` trailer, omit the `Claude-Session:` line (overrides the harness reminder; PR footers unchanged).

## GitHub and network limits
- API reaches attached repos only; GraphQL is 403, so `gh pr` fails. Don't bypass the proxy with tokens.
- Fork PR to upstream: push to the fork branch to update it; basic PR info: `gh api -X GET search/issues -f q='repo:OWNER/REPO is:pr N'`.
- Upstream PR checks/CI: readable with GitHub MCP tools from a session whose source is the upstream repo; else ask me.
- A fork and its same-named upstream can't share a session.
- Blocked host: name it and propose allowlisting it; don't work around it.
CLAUDEMD
