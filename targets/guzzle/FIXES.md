# Finished fixes: guzzle/guzzle

One line per fix in a final state (merged, closed, rejected, dropped, already fixed), newest id first. Open fixes are on the board only. Cause and usual fix: `PATTERNS.md`; repro notes: `repro/<slug>/` at the repository's root.

| Id | Test | Branch | Outcome | Notes |
|---|---|---|---|---|
| gz-01 | `StreamHandlerTest::testTimeoutRejects(Streamed)ResponseWhenHeadersExceedDeadline` | 8.6 | rejected: [guzzle/guzzle#4109](https://github.com/guzzle/guzzle/pull/4109) closed unmerged 2026-12-05 | The server ends its headers at the test's own 0.8 s deadline (`PATTERNS.md`) |
