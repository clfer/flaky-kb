# dbg-01: LivewireBrowserTest::testLivewireCollectsView (fruitcake/laravel-debugbar)

- Board record: `dbg-01` · repo `fruitcake/laravel-debugbar` · fork `clfer/laravel-debugbar-fork` · base branch: `master`
- Fix branch: `fix-livewire-view-wait-for-request`
- CI failures (discovery analyst, 2026-12-03; run ids not re-checked): Livewire Tests push run 38217769800 (cde4795,
  master, 2026-10-12), scheduled Unit Tests run 38491935564, Unit Tests run 35983020572 attempt 1 (7f88159, failed, then
  passed on attempt 2 on the same commit). Message:
  `Did not see expected text [Tests\DataCollector\Livewire\DummyComponent] within element [body].` at
  `tests/LivewireBrowserTest.php:108`.

## Mechanism
`tests/LivewireBrowserTest.php:105-108` (master 749dc18): the test opens the debugbar's request tab, clicks "Increase",
waits for `You are #2`, then `assertSee('Tests\DataCollector\Livewire\DummyComponent')` with no wait.
`You are #2` is rendered by Livewire as soon as its update response arrives. The component class name only appears once the
debugbar has loaded the data of that Livewire request (`RequestCollector.php:159-174` resolves the component for
`X-Livewire` requests), which it fetches in a second AJAX call to the open handler (`OpenHandlerController::handle`).
If that call has not finished by the time Dusk's `waitForText('You are #2')` returns, the assertion fails.
The sibling `testLivewireCollectsComponents` (line 82) already waits for the same text with `waitForText`, and upstream
fixed the same race in `DebugbarBrowserTest` with `a1cbd48` "Add waitForText for API ping in Debugbar test (#2079)".

## Deterministic repro
From the fork checkout (cloud environment `laravel-debugbar-fork`; dependencies per its setup script, then
`vendor/bin/dusk-updater detect --auto-update`):

    git apply ../flaky-kb-clfer/repro/livewire-view-wait-for-request/open-handler-delay.patch
    DBG_REPRO_DELAY_MS=1000 vendor/bin/phpunit --filter testLivewireCollectsView tests/LivewireBrowserTest.php
    git checkout src/Controllers/OpenHandlerController.php

Expected (2026-12-04, PHP 8.3, Livewire ^4, Chrome 158): before the fix, 3/3 fail with the CI message at line 108;
without the delay, 30/30 pass. After the fix, 4/4 pass (delays 0, 1000, 2000, 1000 ms).

## Fix and verification
`->assertSee(...)` → `->waitForText(...)` (Dusk default wait, 5 s). Test-only change.
Full suite: 382 tests, all browser tests pass; the 5 failures are the unrelated deterministic
`testIsStorageOpenOnlyAllowsLocalAndPrivateIpsByDefault` data set #12 (`::ffff:192.168.1.10`), in files this fix doesn't touch (discovery analyst: failing in CI since 2026-11-30).

## Links
- KNOWLEDGE.md section 6 row: `Did not see expected text [...] within element [body]` (Dusk, debugbar AJAX data)
- PR: not opened yet
