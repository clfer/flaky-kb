# flaky-kb

Knowledge base, scanner and board for fixing flaky tests upstream. This repository is **public**: no session id, scheduled-task id, board URL or secret in files or commit messages.

## What to read
| Task | Read |
|---|---|
| Any work on flaky tests | `PROTOCOL.md`, then `LOCAL.md` (laptop) or `CLOUD.md` (claude.ai/code), then `KNOWLEDGE.md` |
| A fix in one repository | `targets/<stack>/`: `README.md`, `CHECKLIST.md`, `PATTERNS.md`; general patterns: `PATTERNS.md` |
| Scanning, triage, candidates | `flaky-scan/README.md` |
| The board's Candidates tab | `board/README.md` |
| A new repository to follow | `discovery/README.md` |
| Refreshing PR stages | the skill `/flaky-kb-board-refresh` |

## Rules for this repository
- `METHOD-PATHS` lists the method's files, shared with other analyses. They name no target and no account, and refer to the analysis by the keys of `KNOWLEDGE.md` "Where things are". A commit touches method files or analysis files, never both.
- One fact in one place: link to it, don't copy it. What belongs to one target goes in `targets/<stack>/`; fix status lives on the board only.
- `python3 flaky-scan/flaky_scan.py selftest` passes before every push that touches `flaky-scan/`.
- Never read a whole `out/BACKLOG.md` or `failures.jsonl`: `grep` them, or use `flaky_scan.py seen`.
- Commits: unsigned, no `Claude-Session:` line (`KNOWLEDGE.md` "This analysis").
