# fix-47: DatePointTest::testNativeClockGivesSameResultAsReferenceDate

- Board records: `fix-47` (product fix, 7.4) and `fix-47-82` (test fix, 8.2) · entry ids: `Symfony\Component\Clock\Tests\DatePointTest::testNativeClockGivesSameResultAsReferenceDate#9f59d95f`, `#c0e3d45f` · repository: `symfony/symfony` · base branches: `7.4`, `8.2` (the test exists on 8.2+ only)
- CI failures (8, all PR runs on 8.2):
  - 6 jobs of e05d362ed, 2026-11-01 06:33 UTC (124773269117, -176, -223 Windows, -302, -313, -335), only data set #20 `('now', 'America/New_York')`: `Failed asserting that 1793514789 matches expected 1793511189.` (3600 s)
  - job 122485420004, 2026-10-27, `('now Asia/Tokyo', null)`: `Failed asserting that 1793137177 matches expected 1793137173.` (4 s)
  - job 145627323283, 2026-12-05, `('now Asia/Tokyo', null)`: `Failed asserting that true is identical to false.`

## Intent
The NativeClock fast path of `new DatePoint($datetime, $timezone)` (symfony/symfony#66702, f6f4158b990) gives the same
date, timezone and microsecond handling as the path that applies `$datetime` to a reference date.

## Mechanism
Three, one per failure shape:
1. **Product bug (6 failures).** `DatePoint::__construct()` with a reference copies it into `$this` with
   `__unserialize()`, i.e. through its wall time, ambiguous in the fall-back hour. The fallback of #66833 retries with
   `Y-m-d H:i:s.u e`. East of UTC the first form gives the second occurrence and the fallback the first one; west of UTC
   both give the first (timelib `tm2unixtime.c`, the `have_zone` branch, takes the second only when `dst` is 0).
   So the reference path (`$expected`), not the native one, was 1 h early. #66833 tested Europe/Paris only.
   `Y-m-d\TH:i:s.uP e` (offset, then zone) sets `dst` to 0, keeps the zone id and raises no warning.
2. **Stall (1 failure).** More than 1 s between the two clock reads; the source of the stall is not identified.
3. **Microsecond 0 (1 failure).** `0 === getMicrosecond()` is compared between two reads; one read in 10^6 is 0.

The triage idea (freeze the clock) does not work: `mockTime()` installs a `MockClock`, which skips the fast path under
test, and `ClockMock` does not reach `new \DateTimeImmutable()`. It would also have hidden the product bug.

## Deterministic repro
On 8.2 without the fixes, through `php84.sh`:

    # 1. clock at 06:33:09 UTC (shim: repro/dst-clock-shim): fails data set #20 only, 3600 s off; one hour earlier it passes
    DOCKER_OPTS="-v <dir>:<dir> -e LD_PRELOAD=<dir>/clockshim.so -e CLOCKSHIM_TARGET=1793514789" WD=$PWD <kb>/php84.sh \
      php phpunit src/Symfony/Component/Clock/Tests/DatePointTest.php
    # 2. `sleep(4);` before `$date = new DatePoint(...)`: 4 s off
    # 3. after it, `while (0 !== $date->getMicrosecond()) { $date = new DatePoint($datetime, $timezone); }` on `now Asia/Tokyo`:
    #    'true is identical to false'

All zones, all offset changes 2015-2030 (`sweep.php <DatePoint.php> <worktree>`), PHP 8.4: 4019 of 35376 instants wrong
before, 123 after (8.3: 3914 and 18). The rest has no string form in PHP, with or without the fix: negative DST
(Europe/Dublin, Africa/Casablanca, Africa/Windhoek before 2018) and changes of the standard offset.

## Fix and verification
- **7.4, product** (`fix-clock-datepoint-fold-first-occurrence`): try `Y-m-d\TH:i:s.uP e` after `Y-m-d H:i:s.u e`, each
  kept only when it gives the reference's instant. Four America/New_York rows in `testFallBackHourWithReference`; the two
  of the second occurrence fail without the fix. PHP 8.2 not run: its `tm2unixtime.c` is identical to 8.3's.
- **8.2, test** (`fix-clock-datepoint-native-clock-bounds`): the date must be between two dates built from references read
  before and after it. Replaced: the 1 s delta and the microsecond check, both implied by the bounds. Mutations of the
  fast path (zone of `$datetime` not re-read, fraction kept for `10:00`, microseconds lost, clock timezone ignored, 1 h
  late) fail the old and the new test; 1 s late fails only the new one. Passes with the stall and microsecond 0 injected.
- The 8.2 test still fails in the US fall-back hour until the 7.4 fix is merged up.
- Independent reviews: GREEN for both branches (2026-12-15, PHP 8.4); the 7.4 one twice, the second time on 37fbd1c814d
  with the alias change.

## Not fixed, never seen in CI
For 30 minutes a year (23:00-23:30 UTC on the eve of the European fall-back), data set #2 `('+90 minutes', null)` fails:
the fast path returns the second occurrence (native constructor), `modify()` the first. 8.2+ only, watch.

## Alias zone IDs: no more exception, still one hour off
In the repeated hour, `new parent($date)` of #66833 (ff09c17c24f) threw `DateMalformedStringException` for the IDs PHP
cannot parse in a date string: CST6CDT EST5EDT GB-Eire MST7MDT NZ-CHAT Portugal PST8PDT US/Alaska US/Aleutian US/Central
US/East-Indiana US/Eastern US/Indiana-Starke US/Michigan US/Mountain US/Pacific (W-SU before 2015). First review's finding;
the 7.4 fix uses `date_create_immutable()`, which returns false there, and keeps the copied local time: right zone and
local time, instant still one hour off in one of the two occurrences. `ALL_WITH_BC`, 2015-2030, PHP 8.4: 976 of 52720
instants threw before, 0 after. `listIdentifiers()` leaves out these aliases: sweep with `ALL_WITH_BC`.

Tried, none gives the other occurrence with the right zone name: relative hours, seconds or microseconds from an earlier
local time (the constructor applies them to the local time), the zone as an object, the zone in parentheses, another case
(`Us/eastern` parses but renames the zone; EST5EDT and Portugal still fail). The offset alone (`Y-m-d\TH:i:s.uP`) gives
the right instant but drops the zone: left to the maintainers.

Still off every year among the usual zones, as before the fix: Europe/Dublin (first occurrence, negative DST).

## Links
- PHP side of the zones still off (Europe/Dublin, Africa/Casablanca): `PHP-UPSTREAM.md`. timelib accepts nothing written with an AI.
- KNOWLEDGE.md section 6 row: `Failed asserting that N matches expected M.` in `DatePointTest`
- PR: not opened yet
