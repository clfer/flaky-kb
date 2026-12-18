# Finished fixes: symfony/ux

One line per fix in a final state (merged, closed, rejected, dropped, already fixed), newest id first. Open fixes are on the board only. Cause and usual fix: `PATTERNS.md`; repro notes: `repro/<slug>/` at the repository's root.

| Id | Test | Branch | Outcome | Notes |
|---|---|---|---|---|
| ux-08 | Browser tests, `(0ms)` + `Error: read ECONNRESET` in one worker (6 entries) | 3.x | merged 2026-12-18, [symfony/ux#4529](https://github.com/symfony/ux/pull/4529) | CI infrastructure, `bin/get_browsers.mjs`: browsers resolved once. 8 look-alike Firefox/Map entries have other causes. `repro/playwright-browsers-resolve-once` |
| ux-06 | TwigComponent `TwigComponentDataCollectorTest::testLateCollectWithCollectedData` | 3.x | already fixed upstream, #4108 (cb495472, 2026-10-15) | Equal `microtime(true)` stamps gave a 0.0 render time; both failures ran on 2.x (security-only, not backported) |
| ux-05 | Autocomplete `FieldAutocompleterTest::testItReturnsBasicResults` | 3.x | already fixed upstream, #3881 (ed97b93b, 2026-09-16) | Faker category codes matched `LIKE %bar%`; later failures are 2.x-based PRs (out of scope) |
| ux-04 | Map `MortonClusteringAlgorithm` (product bug found in the ux-01 review) | 3.x | merged 2026-12-05, [symfony/ux#4405](https://github.com/symfony/ux/pull/4405) | Latitude and longitude mixed up, coordinates wrapped at high zoom |
| ux-03 | Toolkit `shadcn/navigation-menu` › closes on Escape and gives the focus back to the trigger without reopening | 3.x | already fixed upstream, #4400 (da12c43d, 2026-11-28); likely, no CI log | Tab sent while the viewport was still hidden: old test fails 3/5 locally, current one passes 60/60; 4 of 5 failures predate the fix |
| ux-02 | LiveComponent `LiveComponentHydratorTest::testCanDehydrateAndHydrateComponentWithTestCases` | 3.x | merged 2026-12-05, [symfony/ux#4403](https://github.com/symfony/ux/pull/4403) | `createFromFormat()` without `\|` takes the time of day from the clock |
| ux-01 | Map `ClusteringPerformanceTest::testScenarioWorld100000` | 3.x | merged 2026-12-05, [symfony/ux#4402](https://github.com/symfony/ux/pull/4402) | Product slowdown: colliding grid cell keys |
