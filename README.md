# flaky-kb

A method for finding flaky tests in the CI of open-source projects and fixing them upstream: a protocol, a scanner and a
status board.

A flaky test passes or fails on the same code. It blocks unrelated pull requests, and people learn to ignore a red build.
This method looks for the cause of the failure, so that the fix is more than a retry or a longer timeout.

The work is done by [Claude Code](https://claude.com/claude-code) sessions, directed by a person. Most files here are
written for those sessions; this page is for people.

> This file is the same in the method repository and in every analysis repository that takes the method. An analysis
> describes itself in its own `.github/README.md`.

## How it works
1. **Scan.** The scanner reads the failed CI jobs of a project and lists each failure with its error signature.
2. **Triage.** Failures are classified (flaky, real bug, CI environment, unknown) and grouped by cause.
3. **Fix.** One cause at a time: explain the mechanism, reproduce it, then write the fix.
4. **Review.** A separate session that has not seen the fixer's reasoning checks the fix.
5. **Propose.** The fix goes upstream, following that project's contribution rules.
6. **Record.** The causes and lessons worth reusing are written down for the next fix.

[PROTOCOL.md](PROTOCOL.md) has the full rules.

## Method and analyses
- The **method** repository holds what serves any project, and no project's data.
- An **analysis** repository follows a set of projects. It adds its `KNOWLEDGE.md` (settings, and where things are), its
  scans, and its notes on each project. It takes the method with `git merge`.

[METHOD-PATHS](METHOD-PATHS) lists the method's files; its header explains how to take them and how to start from an
existing analysis.

## What is here
| Path | What |
|---|---|
| [PROTOCOL.md](PROTOCOL.md) | The rules: sessions, status, workflow, fix and review |
| [LOCAL.md](LOCAL.md), [CLOUD.md](CLOUD.md) | What changes when a session runs on a laptop or in the cloud |
| [PATTERNS.md](PATTERNS.md) | Causes and lessons that hold for any project |
| [REVIEW-ARTIFACT.md](REVIEW-ARTIFACT.md) | The page that presents a fix for review before its pull request |
| [flaky-scan/](flaky-scan/README.md) | The scanner, its file formats and its tests |
| [board/](board/README.md) | The private status board's page and the public site of candidates to fix |
| [discovery/](discovery/README.md) | How to choose new projects to follow |
| [repro/TEMPLATE.md](repro/TEMPLATE.md) | Template for the notes of an investigation |
| [.claude/](.claude) | The reviewer agent and the board refresh skill |

## The scanner
It needs Python 3.9 or later and nothing else to install, except the [GitHub CLI](https://cli.github.com/) (`gh`) to
collect from GitHub Actions. GitLab projects are read without a token.

```bash
python3 flaky-scan/flaky_scan.py selftest
python3 flaky-scan/flaky_scan.py --help
```

[flaky-scan/README.md](flaky-scan/README.md) explains how to scan a project.

## Changing the method
Method files are edited in the method repository only; analyses then merge the change. `selftest` passes before every push
that touches `flaky-scan/` or `board/`. The other rules are in [CLAUDE.md](CLAUDE.md).

## Licence
Copyright 2026 Clément FERRIER. Free to use, change and share, companies included, but **not to sell**: Apache License 2.0
with the Commons Clause. This makes it source-available, not open source. The exact terms are in [LICENSE](LICENSE);
keep [NOTICE](NOTICE) when you share it.

Quoted logs and code stay under the licence of the project they come from. A fix proposed to a project is under that
project's licence.
