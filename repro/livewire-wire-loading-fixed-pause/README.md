# lw-02: Livewire\Features\SupportWireLoading\BrowserTest::test_an_island_can_show_targeted_loading

- Board record: `lw-02` · cause `livewire-wire-loading-fixed-pause` (7 entries, 27 failures, 2026-09-05..12-09): `test_a_component_can_show_loading_without_showing_island_loading#15904228`, `test_an_island_can_show_loading_without_showing_component_loading#01ea4f21`, `test_an_island_and_component_can_show_different_loading_states#15904228`, `test_an_island_can_show_targeted_loading#391b97b7`, `test_a_second_component_request_doesnt_cancel_loading#15904228`, `test_a_second_island_request_doesnt_cancel_loading#01ea4f21`, `test_a_cancelled_component_request_cancels_loading#15904228` · repository: `livewire/livewire` · base branch: `4.x`
- CI failures: `Element [body [dusk="<loader>"]] is not visible.` (Browser 2 shards, all Laravel/PHP versions, push and PR runs). The 23 failures whose logs are still readable (20 jobs; 4 logs expired) all fail on the **first `assertVisible` after `click()` + `pause(10)`**: lines 738, 782, 826, 864, 981, 1031, 1089, 1154 of 4.x/main at the failing SHAs (same file on both). Example: run 48340628052, job 148434116719 (main a7ff284ce3, 2026-12-09), line 981.

## Intent
`wire:loading` is scoped: a component request shows only the component's loaders (and the `wire:target`-matching ones
anywhere), an island request only the island's; a second request that Livewire defers behind the first keeps the
loader on; a cancelled request clears it before the request would have ended. Read from the tests (moved into this
file by 6ae284e3, 2025-10-21), `js/directives/wire-loading.js` (island/component filter, `onSend`/`onFinish`) and
`js/request/interactions.js` (a second action on a busy scope is deferred until the in-flight message finishes).

## Mechanism
A loader is shown by `wire-loading.js` in the message's `onSend`, which runs from a 5 ms `setTimeout` send buffer
(`js/request/messageBus.js:81-85`), and hidden when the request ends, a fixed `usleep(500 * 1000)` later. The tests
assert between those two points with fixed pauses:
- **too early:** `click()` then `pause(10)` then `assertVisible()`: on a loaded runner the send timer can fire after
  the click returned + 10 ms;
- **too late:** each Dusk command is a WebDriver round trip (measured 30-200 ms locally, more under CPU limits), so the
  assertions after the first, or after `pause(200)`/`pause(300)`, can land after the 500 ms request has ended.
The CI message is the same for both sides. Timing probe (local, MutationObserver + Dusk timestamps): the click returns
20-100 ms after the loaders appear, and 4 assertions take 140-400 ms.

## Deterministic repro
Setup (local session, 2026-12-10): everything in Docker, no host ports, so a parallel Dusk run cannot interfere.
`selenium/standalone-chromium` (Chromium + chromedriver 156) runs as `lw02-chrome` (KNOWLEDGE.md section 4, "Livewire Dusk tests") with its own chromedriver on 9515
(`docker exec -d lw02-chrome chromedriver --port=9515`; `tests/TestCase.php` hardcodes `localhost:9515`); PHP runs in
`sf-php84` joined to that container's network namespace (`--network container:lw02-chrome`, `-e
DUSK_DRIVER_URL=http://localhost:9515` so testbench-dusk does not start its own driver). `composer install` in sf-php84
with `--ignore-platform-req=ext-zip` (zip is only for `dusk-updater`), `dist/` built with `node:22-slim`
(`npm ci && npm run build`). On this laptop `docker` needs `sg docker -c '…'`.

    git apply <kb>/repro/livewire-wire-loading-fixed-pause/inject-late-send.patch     # then npm run build
    phpunit src/Features/SupportWireLoading/BrowserTest.php --filter '<the 9 tests>'

- `inject-late-send.patch` (send buffer 5 → 300 ms, product JS, applies before and after the fix): before the fix 8/8
  fail at exactly the CI lines (738, 782, 826, 921, 981, 1031, 1089, 1154) with the CI message; after it 9/9 pass.
- `inject-slow-dusk-before-fix.patch` / `inject-slow-dusk-after-fix.patch` (an 800 ms pause right after each click,
  i.e. a slow WebDriver round trip): before 8 failures at the CI lines + 1 timeout (the cancelled island test);
  after 9/9 pass.
- Natural: `docker update --cpus 1 lw02-chrome` + `DOCKER_OPTS=--cpus=1`: before, 5/5 runs fail at :835 (late side,
  `component-loading` gone right after the island click); after: see below.

## Fix and verification
Test-only. `slowRequest()` no longer sleeps 500 ms: it calls `BrowserTest::holdRequestUntilReleased()`, which logs the
request and waits until the test writes a one-shot release file (the Dusk server is a single-worker `php -S`, so held
requests are served in order; a 10 s cap keeps an unreleased request from wedging the server). The test waits for the
loader with `waitFor()` (visible, up to 5 s), runs its assertions while the request is provably held, then releases it.
- Second-request tests: release the first request, wait until the second reaches the server (2 held requests: the
  deferred action is only sent after the first message finished), then assert the loader is still visible.
- Cancel tests: the 200 ms `setTimeout(() => message.cancel())` is replaced by a test-triggered
  `window.cancelMessage()` while the request is held, so only the cancellation can clear the loader. This also covers
  the sibling `test_a_cancelled_island_request_cancels_loading` (maintainer waitUntil version, be538ab9), whose first
  `waitUntil` had to see the loader within the 200 ms before the timer cancelled the request (100 ms polling). Its
  cancel check itself was sound: under the "cancel no longer clears loading" mutation the upstream version also fails.
- Also converted: `test_a_component_can_show_targeted_loading` (same pattern, no CI failure recorded; failed at :921
  under the injection).
- No assertion removed. `assertVisible(X)` right after a click became `waitFor(X)`; in the island test
  `assertMissing('@component-loading')` now runs after the island loader is visible (before, it could run before the
  request started). Removed pauses: every `pause(10)`, `pause(200)` (different states), `pause(300)` (second request).

Mutation checks (product JS mutated, `dist/` rebuilt, fixed tests run):
- island filter removed (`hasActionForIsland` check) → 5 tests fail (`Saw unexpected element [@island-loading]`);
- component filter removed (`hasActionForComponent`) → 5 tests fail (`Saw unexpected element [@component-loading]`);
- `wire:target` matching broken → both targeted tests fail;
- `finishLoading()` dropped from `onFinish` (cancel no longer clears) → both cancel tests time out;
- a loader shown at most once → both second-request tests fail and different-states times out.

Results (fix commit 1e747a96 on `fix-wire-loading-fixed-pause`, base 4.x 502483cd): the 9 converted tests pass 5/5
runs unloaded and 5/5 with `--cpus=1` on both containers (the unfixed tests failed 5/5 there); the whole
`SupportWireLoading\BrowserTest` class passes (26 tests, 161 assertions). The two remaining `usleep(500)` + `pause(300)`
tests of the file (`test_wire_loading_with_target_{outside,inside}_island_…`, typing + 150 ms debounce) have the same
shape but no recorded CI failure: left unchanged.

## Links
- KNOWLEDGE.md section 6 row: `Element [body [dusk="…loading…"]] is not visible.` (Livewire Dusk, fixed pause vs. a timed request)
- Sibling card `livewire-data-loading-fixed-pause` (SupportDataLoading BrowserTest): same pattern, fixed separately as lw-03 (`repro/livewire-data-loading-fixed-pause/README.md`).
- PR: <upstream PR, once opened>
