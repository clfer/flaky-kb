# fix-49: TuiTest::testNothingIsDrawnOnceStopped

- Board record: `fix-49` · cause `tui-usleep-2ms-vs-1ms-timer` · repository: `symfony/symfony` · base branch: `8.1`
- Entries: `Symfony\Component\Tui\Tests\TuiTest::testNothingIsDrawnOnceStopped#c070a267`, `Symfony\Component\Tui\Tests\Widget\LoaderTest::testAnimationResumesWhenAStoppedTuiStartsAgain#ecfb8bba`
- CI failures, all in the Windows job `x86 / minimal-exts / lowest-php` (PHP 8.4.1), about 100 push runs since the tests exist:
  - `Failed asserting that true is false.` (TuiTest.php:814, data set "from a scheduled callback"): jobs 151834787888, 152359217682 (8.3)
  - `Failed asserting that two strings are not identical.` (LoaderTest): jobs 152548840310 (8.2), 152672032039 (8.3)

## Intent
- `testNothingIsDrawnOnceStopped` (#69379, cdc4d8a9b32): once `stop()` is called, here from a callback scheduled with `scheduleInterval()`, the same tick must not draw the pending change nor hide the cursor again.
- `testAnimationResumesWhenAStoppedTuiStartsAgain` (#69383, cc20803a88a): a running loader keeps its scheduled callback through `stop()` and `start()`, so the next due tick moves its spinner.

## Mechanism
Both tests schedule a callback 1 ms later, `usleep(2000)`, then call `tick()` once. The Tui is started at that point, so `TickScheduler::runDue()` skips the callback only when `next_run_at > microtime(true)`: less than 1 ms passed across the 2 ms sleep. The failure itself is the fingerprint. A stall, named in the triage, is excluded: it makes the timer more due.

Reason, measured on Windows (below): PHP on Windows implements `usleep()` with a relative waitable timer (php-src `win32/time.c`), which counts in system clock ticks (15.6 ms by default), and `microtime()` with `GetSystemTimePreciseAsFileTime()`. A short sleep started just before a tick ends on that tick. Microsoft documents that a relative timer can expire up to one clock period early (Windows drivers, "Timer Accuracy").

`testScheduledCallbacksRunAgainWhenAStoppedTuiStartsAgain` sleeps 2 ms too, but cannot fail: its timer is due after either of its two sleeps, and the second one starts right after a tick.

## Deterministic repro
`windows-usleep.php` replaces `usleep()` in the two test namespaces with a model of that timer. `PHASE_MS` is the time since the last clock tick when the sleep starts; unset, it comes from the real clock. Load it with an ini file holding `auto_prepend_file=<path>/windows-usleep.php` in a directory given by `PHP_INI_SCAN_DIR=:<dir>` (simple-phpunit does not pass `-d`):

    PHASE_MS=15.5 PHP_INI_SCAN_DIR=:<dir> php ./phpunit src/Symfony/Component/Tui --filter 'OnceStopped|WhenAStoppedTui'

| start of the sleep | before the fix | after the fix |
|---|---|---|
| 14.8 or 15.5 ms after a tick | both tests fail 3/3, with the CI messages | 3/3 pass (15.6 ms too) |
| 0 or 8 ms after a tick (and 14 ms, before the fix only) | 3/3 pass | 3/3 pass |
| real clock, whole Tui suite | 26/70 runs fail, these two tests only | 0/65 |

A `LoaderTest` run alone does not fail with the real clock (0/200): class loading between the scheduling and the sleep already takes 1 ms.

## Measured on Windows
[Run](https://github.com/clfer/symfony-fork/actions/runs/49899691348) of 2026-12-16 on a fork branch deleted since: `windows-2022`, PHP 8.4.1 x86, same setup as the failing job. Clock tick: median 15.62 ms.

| asked | machine | sleeps | shortest | median | longest | 1 ms timer not due |
|---|---|---|---|---|---|---|
| 2 ms | idle | 5000 | 0.06 ms | 7.6 ms | 19.4 ms | 294 (5.9%) |
| 2 ms | 8 busy processes | 5000 | 0.43 ms | 249 ms | 532 ms | 1 |
| 18 ms | idle | 2000 | 7.1 ms | 23.4 ms | 32.8 ms | 0 |
| 18 ms | 8 busy processes | 2000 | 10.6 ms | 26.7 ms | 401 ms | 0 |
| 50 ms | idle | 1000 | 37.8 ms | 54.1 ms | 65.5 ms | 0 |
| 50 ms | 8 busy processes | 1000 | 35.6 ms | 54.2 ms | 64.9 ms | 0 |

Tui suite in a loop, 4 runs in parallel: 104/400 runs fail without the fix (70 times `TuiTest`, 40 times `LoaderTest`, with the CI messages, no other test), 0/400 with it.

- 5.9% fits a start at a random moment of the tick (1 ms in 15.6, 6.4%). The rates in the loop, 17.5% and 10%, are higher and not explained: the start is probably not random within the suite (not checked). The CI shows about 2%.
- 18 ms would have been enough too; 50 ms keeps more margin.
- The four CI failures themselves can no longer be measured.

## Fix and verification
Branch `fix-tui-short-sleep-windows` (8.1), test-only: both sleeps last 50 ms. A sleep cut by one tick still leaves about 34 ms for a 1 ms timer. It stays below the loader's default 80 ms interval, so losing `setIntervalMs(1)` still fails the test. A 2 s stall passes (the loader moves at most 8 of its 10 frames per tick).

- No assertion changed; still one `tick()`. The triage's loop over `tick()` was not used: it would no longer show that a single tick runs the callback.
- `ClockMock` not used: Tui has no `SymfonyExtension` in its `phpunit.xml.dist`, and the clock reads are in `Tui\Loop`, outside the namespaces it mocks by default for these tests.
- Mutations, each failing the fixed tests as it fails the old ones: draw after `stop()` (#69379 reverted): 4/4 data sets; `stop()` drops the scheduled callbacks (#69383 reverted): LoaderTest; `setIntervalMs()` ignored: LoaderTest.
- Tui suite: 2410 tests green (PHP 8.4).
- Independent review: GREEN on ad0f5d830b3 (2026-12-16). Its own model of the timer: 62 and 65 failures in 1000 before the fix, 0 in 1000 after. The Windows run came after the review.

## Links
- KNOWLEDGE.md section 6 row: `Failed asserting that true is false.` in Tui `TuiTest::testNothingIsDrawnOnceStopped`
- PR: not opened yet
