# flaky-kb

The flaky-kb method: protocol, scanner and board for fixing flaky tests upstream. This file is the same in the method
repository and in every analysis repository that takes the method (`METHOD-PATHS` header), public or private, whatever
its layout. What holds for one analysis only (its visibility, where its targets' files are) is in its `KNOWLEDGE.md`.

No session id, scheduled-task id, board URL or secret in files or commit messages.

## What to read
| Task | Read |
|---|---|
| Any work on flaky tests | `PROTOCOL.md`, then `LOCAL.md` (laptop) or `CLOUD.md` (claude.ai/code), then the analysis's `KNOWLEDGE.md` |
| A fix in one repository | the stack's checklist, patterns and lessons (`KNOWLEDGE.md` keys **Checklist**, **Patterns**, **Lessons**); general patterns: `PATTERNS.md` |
| Scanning, triage, candidates | `flaky-scan/README.md` |
| The Candidates site, the board's page | `board/README.md` |
| A new repository to follow | `discovery/README.md` |
| Refreshing PR stages | the skill `/flaky-kb-board-refresh` |
| Taking or changing the method | the `METHOD-PATHS` header |

## Rules
- `METHOD-PATHS` lists the method's files. They hold no target's data and no account, name targets only in examples from public analyses, and refer to an analysis by the keys
  `PROTOCOL.md`'s introduction lists. They are edited in the method repository only; an analysis takes them with
  `git merge` and never edits them, so its own commits touch only its own files.
- A checkout that tracks no `KNOWLEDGE.md` is the method repository: it holds no analysis. Flaky-test work (scans,
  fixes, handovers, board updates) is done in the analysis repository; a session started here for such work, a cloud
  one whose environment still names this repository included, stops and asks the user which analysis repository to
  start on. Here, only method changes (`METHOD-PATHS` header).
- Never rebase an analysis's `main`: on a rejected push, `git pull --no-rebase origin main` (`PROTOCOL.md` section 0).
- One fact in one place: link to it, don't copy it. Fix status lives on the board only;
  `flaky-scan/fix-states.json` is a coarse snapshot of it that a command writes for the site, never edited nor read as the status.
- `python3 flaky-scan/flaky_scan.py selftest` passes before every push that touches `flaky-scan/` or `board/`, and
  after every method merge.
- Never read a whole `out/BACKLOG.md` or `failures.jsonl`: `grep` them, or use `flaky_scan.py seen`.
- Commits, merges included: the commit identity of the analysis you work for (`KNOWLEDGE.md` "This analysis", key
  **Commit identity**), unsigned, no `Claude-Session:` line.
