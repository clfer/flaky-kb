# Flaky-test patterns: guzzle/guzzle

Seen in this target. Patterns that hold for any target: `PATTERNS.md` at the repository's root (its section 1 gives the
format of a row). `flaky_scan.py candidates` matches the rows of both.

## 1. Classification patterns

| Signature | Cause | Usual fix |
|---|---|---|
| `Expected ResponseTimeoutException` in guzzle `StreamHandlerTest::testTimeoutRejects(Streamed)ResponseWhenHeadersExceedDeadline`, Linux, 2026-10-17..11-22 | `/guzzle-server/drip-timeout-headers` ends its header block on its 8th `setInterval(100)` tick, 0.8 s after receiving the request, the same as the test's 0.8 s deadline (set before `fopen()`); the overrun is only connect latency + timer lateness (2.6-6.6 ms measured), and libuv's ms loop clock lets each tick fire up to ~1 ms early. 99 ms ticks: 10/10 failures (gz-01) | test-only: a timing margin the test asserts must be real, not ms-level: queue a longer header block with `Server::enqueueRawByteParts` (gz-01) |
