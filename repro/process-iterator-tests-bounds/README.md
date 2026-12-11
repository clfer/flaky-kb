# fix-42: ProcessTest::testIteratorEndsAfterWaitUntilTimedOut + testIteratorInputDoesNotWaitForOutput

- Board record: `fix-42` · entry ids: `Symfony\Component\Process\Tests\ProcessTest::testIteratorEndsAfterWaitUntilTimedOut#1e4a200d`, `Symfony\Component\Process\Tests\ProcessTest::testIteratorInputDoesNotWaitForOutput#2a89d83a` (cause `process-test-windows-tight-bounds`) · repository: `symfony/symfony` · base branch: `7.4` (both test bodies identical on 7.4, 8.1, 8.2, 8.3)
- CI failures, all Windows `x86 / minimal-exts / lowest-php`:
  - (a) job 114823595678 (8.2, 2026-10-12) and 4 PR runs to 2026-12-08: `ProcessTimedOutException: The process "c:\php\php.exe -r "sleep(5);"" exceeded the timeout of 0.5 seconds.`, thrown from `Process::start()` (`Process.php:432` on 8.2).
  - (b) jobs 100994771842 (8.2), 101023195512 (7.4) … 14 hits: `Failed asserting that 0.2… / 0.93 / 1.45 is less than 0.2.` before #66204, `Failed asserting that 1.2476081848144531 is less than 1.` (8.2, 12-05), `1.2368…` (7.4, 12-08), `1.3019…` (PR, 12-07) after it.

## Intent
- (a) Added by e727b09c758 ("Fix waitUntil() missing output read by its own status updates"): once `waitUntil()` hits the process timeout, which stops and closes the process (`close()` unsets the callback), its `finally` must not restore `start()`'s callback, otherwise a non-blocking `getIterator()` never ends (`null !== $this->callback` keeps its loop alive).
- (b) Added by f9783808dfe (#65498), bound widened by d66751edad2 (#66204): items of an iterator input are written one after another without waiting `Process::TIMEOUT_PRECISION` for output in between (`AbstractPipes::write()` returns the stdin pipe while `hasReadyInput()`).

## Mechanism
- (a) The test calls `setTimeout(0.5)` before `start()`, and `start()` ends with `updateStatus(false)` + `checkTimeout()` (`Process.php:426` on 7.4). When `proc_open()` plus the first status read take over 0.5 s, `start()` throws, outside the test's `try`. Fingerprint in the logs: the stack goes through `Process::start()`, not `waitUntil()`.
- (b) A starved runner slows every turn of the `wait()` loop evenly. Measured on 7.4 Linux: 60 ms per turn gives 19 gaps of 60 ms, 1.15 s in all, the CI values. The bug instead makes every second turn wait a full `TIMEOUT_PRECISION` (one item is written by `isRunning()`'s non-blocking read, the next by the blocking read, which then waits): gaps `1 0 0 0 200 0 200 … 200`, 8 waits, **1.6 s in all**, not the "close to four seconds" of d66751edad2's message. So no total bound separates the bug (≥ 1.6 s) from the Windows noise (up to 1.45 s seen): the triage's fix idea (~10 s) or even 3 s would no longer catch the bug.

## Deterministic repro
`inject.patch` (in this directory) adds three env-driven delays: `FLAKY_START_DELAY` (µs, in `Process::start()` before its last `updateStatus()`), `FLAKY_TURN_DELAY` (µs, at each `UnixPipes::readAndWrite()`), `FLAKY_STALL_AT` (n: 0.5 s at turns n, n+1, n+2).

    git apply <kb>/repro/process-iterator-tests-bounds/inject.patch
    WD=$PWD <kb>/php84.sh env FLAKY_START_DELAY=600000 php ./phpunit src/Symfony/Component/Process/Tests/ProcessTest.php --filter testIteratorEndsAfterWaitUntilTimedOut
    WD=$PWD <kb>/php84.sh env FLAKY_TURN_DELAY=70000 php ./phpunit src/Symfony/Component/Process/Tests/ProcessTest.php --filter testIteratorInputDoesNotWaitForOutput

Expected, before the fix: (a) fails with `ProcessTimedOutException … exceeded the timeout of 0.5 seconds.` from `start()` (test line 246) at 600 ms, passes at 400 ms; (b) fails with `Failed asserting that 1.33… is less than 1.` at 70 ms (passes at 40 ms), and with `1.50… is less than 1.` with `FLAKY_STALL_AT=6`. After the fix: (a) passes at 0.6 s and 3 s; (b) passes at 60 and 120 ms per turn and with `FLAKY_STALL_AT=6`.

## Fix and verification
Branch `fix-process-iterator-tests-bounds` (7ca17b222db, test-only, one file):
- (a) `setTimeout(0.5)` moved after `start()`; `waitUntil()` still measures the timeout from the start time, so it times out at once if starting took longer. Mutation: `waitUntil()`'s `finally` always restoring the previous callback fails the fixed test (`Failed asserting that 10 is less than 10.`), with and without the 600 ms start delay.
- (b) the total bound `assertLessThan(1, end($writes) - $writes[0])` is replaced by a count of the gaps between writes that reach `0.75 * Process::TIMEOUT_PRECISION`, which must stay under 4. No longer checked: the total duration of the 20 writes. Mutation: reverting #65498 (`elseif (!$w)` in `AbstractPipes::write()`) fails the fixed test (`Failed asserting that 8 is less than 4.`), also with a 60 ms per-turn delay; the old test caught it too (1.6 s > 1 s).
- Process suite on 7.4 (sf-php84, Docker): 223 tests, 18 skipped, 1 failure `testWaitStoppedDeadProcess` (`255 is identical to 0`), the same on unmodified 7.4 in this container.
- The commit cherry-picks cleanly onto 8.1, 8.2 and 8.3.
- Independent reviewer (2026-12-12): GREEN. Mutations 3/3 each; repros also with random 20-120 ms per turn; suite also at `--cpus=1`. Not blocking: the fixed test still fails on 4 or more stalls of 150 ms or longer (10% of turns stalled 0.5 s failed it once in 3 runs); the CI values fit evenly stretched turns, but the logs carry no per-gap data. Windows itself was not run.

## Links
- Cause `process-test-windows-tight-bounds` (`flaky-scan/symfony/causes.json`).
- PR: not opened yet.
