# Finished fixes: laravel/framework

One line per fix in a final state (merged, closed, rejected, dropped, already fixed), newest id first. Open fixes are on the board only. Cause and usual fix: `PATTERNS.md`; repro notes: `repro/<slug>/` at the repository's root.

| Id | Test | Branch | Outcome | Notes |
|---|---|---|---|---|
| lv-01 | `CommandSchedulingTest::testExecutionOrder@Background` (Windows) | 13.x | already fixed upstream, #61768 (b8547eb4, 2026-09-28) | The background process still held the `artisan` script open at `tearDown()`; 0 failures in 534 later push runs |
