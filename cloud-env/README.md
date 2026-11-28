# Cloud environment for `clfer/*-fork` sessions

Recipe for a claude.ai/code cloud environment where coordinator-spawned sessions on a fork
can attach `clfer/flaky-kb` with push access without waiting for a "go".
Validated 2026-11-28 on `flaky-kb-asset-mapper` (no approval prompt, `add_repo` appended, `git push --dry-run` OK).

## Settings (one environment per fork, personal scope)

| Setting | Value |
|---|---|
| Name | `<fork>` (e.g. `ux-fork`) |
| Repositories | `clfer/<fork>` (+ `clfer/flaky-kb` if attached when creating) |
| Network | limited, package managers on, MCP servers on, no extra hosts |
| Setup script | [`fork-setup.sh`](fork-setup.sh) verbatim |
| Env vars | `GIT_AUTHOR_NAME`, `GIT_AUTHOR_EMAIL`, `GIT_COMMITTER_NAME`, `GIT_COMMITTER_EMAIL` (noreply GitHub identity) |

## What each part does

- `fork-setup.sh` writes the user-level `~/.claude/CLAUDE.md` (Default env prefs + "Pre-authorized actions").
  The pre-authorization is what lets a child act on a coordinator prompt, which arrives as a task notification.
- The environment's Repositories list does **not** clone anything for `create_session`; only `source_url` does (one repo).

## Coordinator usage

```
create_session(environment_id=<fork env>, source_url=https://github.com/clfer/<fork>, prompt=...)
```
The child then calls `add_repo(clfer, flaky-kb, push)` itself.

## Lessons

- Repos listed on an environment are metadata; a session with no `source_url` starts empty.
- Without the pre-authorization, children refuse sensitive steps from a coordinator prompt (`text_not_typed`).
- Auto mode flagged testing this script as "Undermining Oversight" when requested by a coordinator; the user's "go" in the child session was needed to create/edit the environment.
- A session can only edit the environment it runs on (`update_environment`); setup/edits for a new fork are done from a session on that environment or via Settings.
- Setup-script lines must be ≤ 200 bytes.
