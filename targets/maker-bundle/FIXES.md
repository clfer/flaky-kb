# Finished fixes: symfony/maker-bundle

One line per fix in a final state (merged, closed, rejected, dropped, already fixed), newest id first. Open fixes are on the board only. Cause and usual fix: `PATTERNS.md`; repro notes: `repro/<slug>/` at the repository's root.

| Id | Test | Branch | Outcome | Notes |
|---|---|---|---|---|
| mb-01 | `MakeWebhookTest`, `MakeScheduleTest`, `MakeCustomAuthenticatorTest`: maker process over 30 s | 1.x | merged 2026-11-30, [symfony/maker-bundle#1865](https://github.com/symfony/maker-bundle/pull/1865) | Dependencies installed before the maker runs |
