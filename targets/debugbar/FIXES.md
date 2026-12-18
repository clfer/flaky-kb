# Finished fixes: fruitcake/laravel-debugbar

One line per fix in a final state (merged, closed, rejected, dropped, already fixed), newest id first. Open fixes are on the board only. Cause and usual fix: `PATTERNS.md`; repro notes: `repro/<slug>/` at the repository's root.

| Id | Test | Branch | Outcome | Notes |
|---|---|---|---|---|
| dbg-03 | Unit jobs on Laravel 11: `composer update` unresolvable | master | merged 2026-12-07, [fruitcake/laravel-debugbar#2111](https://github.com/fruitcake/laravel-debugbar/pull/2111) | Not flaky: Composer 2.11 blocks versions with security advisories; tracked here at the user's request |
| dbg-02 | static-analysis: phpstan `ignore.unmatchedLine` | master | merged 2026-12-07, [fruitcake/laravel-debugbar#2110](https://github.com/fruitcake/laravel-debugbar/pull/2110) | Not flaky; tracked here at the user's request |
| dbg-01 | `LivewireBrowserTest::testLivewireCollectsView` | master | merged 2026-12-07, [fruitcake/laravel-debugbar#2109](https://github.com/fruitcake/laravel-debugbar/pull/2109) | `waitForText` on data loaded by a second AJAX call. `repro/livewire-view-wait-for-request` |
