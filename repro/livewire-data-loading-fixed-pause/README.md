# lw-03: Livewire\Features\SupportDataLoading\BrowserTest (4 data-loading tests)

- Board record: `lw-03` · cause `livewire-data-loading-fixed-pause` (8 entries, 24 failures, 2026-09-05..11-30):
  `test_data_loading_follows_an_event_origin_into_a_different_listener_component#07e6afde`, `#4ea8c5b4`;
  `test_data_loading_attribute_is_added_to_an_element_when_it_triggers_a_request#20acd96c`, `#ba28234b`;
  `test_data_loading_attribute_is_removed_from_an_element_when_its_request_has_finished_but_not_other_elements#00f849d0`,
  `#5d624f4f`, `#819a3c6a`; `test_data_loading_attribute_is_removed_from_an_element_when_its_request_is_cancelled#819a3c6a`
  · repository: `livewire/livewire` · base branch: `4.x` (file unchanged there since 76be920e, 2026-08-31)
- CI failures (Browser shards, 4.x and PR branches, all Laravel/PHP versions, passed on re-run). 8 logs still readable
  (the September ones expired), lines of the 4.x file:
  - early side, `Did not see expected attribute [data-loading] …`: :40 (`toast-action`), :115 and :163 (`slow-request`);
    from the excerpts also :67 (`refresh1`);
  - late side: `Saw unexpected attribute [data-loading] …` at :42 (`toast-action`), :76 (`refresh1`), :126
    (`slow-request`), and `Did not see expected attribute … slow-request2` at :127.
  Several jobs fail in both phpunit passes (the in-job `||` retry), e.g. job 105344665787 (:76 then :42), 141713008471
  (:115 then :76), 123405648630 (:163 then :42).

## Intent
`data-loading` is set on the element whose action (or whose dispatched browser event, for a `#[On]` listener in another
component) triggered a request, only while that request is in flight, and is removed from it when its request finishes
or is cancelled, without touching other elements or another element whose request is still in flight. Sources: the
test names and bodies (501149e0 #9502, 098e6801 cancel test, 76be920e event origin), `js/features/supportDataLoading.js`
(set in `onSend`, undone in `onFinish` via `releaseAfterNavigation`), `js/features/supportListeners.js`
(`setNextActionOrigin({ el: e.target })`).

## Mechanism
`data-loading` is set in the message's `onSend`, which runs from the 5 ms `setTimeout` send buffer
(`js/request/messageBus.js`), and removed when the request ends, a fixed `usleep(200/250/400 ms)` later. The tests
assert between those points with fixed pauses (`pause(6)`, `pause(10)`, then `pause(50)`, `pause(300)`, `pause(350)`):
- **too early:** on a loaded runner the send timer fires after click + 10 ms (:40, :67, :115); in the cancel test the
  50 ms `setTimeout(() => message.cancel())` starts when the message is intercepted and can fire before the first
  assertion (:163);
- **too late:** Dusk round trips and a slow server move the request end past the later assertions (:42, :76, :126:
  still set), or push the second request of the "not other elements" test past its own end (:127).

## Deterministic repro
Setup as lw-02 (KNOWLEDGE.md section 6 Livewire Dusk row / `repro/livewire-wire-loading-fixed-pause/README.md`):
`selenium/standalone-chromium` as `lw03-chrome` with chromedriver on 9515, PHP in `sf-php84` in its network namespace,
`dist/` built in `node:22-slim` (rebuild after any JS patch).

    git apply <kb>/repro/livewire-data-loading-fixed-pause/<patch>      # npm run build for JS patches
    phpunit src/Features/SupportDataLoading/BrowserTest.php

- `inject-late-send.patch` (lw-02's: send buffer 5 → 300 ms, product JS): before the fix 2/2 runs fail at :40, :67,
  :115, :163 with the CI message; after it 2/2 pass.
- `inject-slow-server.patch` (`HandleRequests::handleUpdate()` sleeps 400 ms first): before 2/2 fail at :42, :76,
  :126 (+ :163 once) with the CI message; after 2/2 pass.
- Natural, unfixed: 3/5 runs fail unloaded (:127, :163), 4/5 with `--cpus=1` on both containers (:127, :163).

## Fix and verification
Test-only, branch `fix-data-loading-fixed-pause` (fb019912, base 4.x 502483cd). As lw-02, but with its own release
files: the listener, `hydrate()` and the slow actions call `BrowserTest::holdRequestUntilReleased()` (logs the request,
waits for a one-shot release file, 10 s cap; Dusk's `php -S` is single-worker). `releaseHeldRequest()` also waits until
the held request took the release (5 s cap), so a release can never be left over for a later request.
- `pause()` before the first assertion → `waitUsing(… heldRequestCount() === N)`: the request reached the server.
  The attribute is set in the same JS task that calls `fetch()` (`sendRequest()` → `handlers.send` → `onSend`), and a
  WebDriver script runs in a later task, so the assertion that follows is deterministic and is not a wait on itself.
- Request end: release, then `waitUntilMissing('[dusk="x"][data-loading]')` before the existing
  `assertAttributeMissing()` (the removal is no longer bounded to 350 ms; never removed still fails).
- "Not other elements": the second click is deferred by `js/request/interactions.js` until the first message finishes
  (after its undo), so: release the first, wait until 2 held requests, then assert.
- Cancel: `window.cancelMessage()` from the test while the request is held instead of the 50 ms timer; the cancel runs
  `invokeOnFinish()` synchronously, so the attribute is asserted missing right away, then the request is released.
- No assertion removed. Removed: every fixed pause.

Mutation checks (product JS mutated, `dist/` rebuilt, fixed tests run; patches `mutation-*.patch`):
- `never-set` → 4/4 tests fail (`Did not see expected attribute`);
- `never-removed` → event-origin test (timeout waiting for removal) and cancel test fail; the two same-component tests
  pass because the morph of the re-rendered component drops the attribute anyway. The unfixed tests behave the same
  (checked: only :42 and :167 fail under this mutation, plus the natural :127 flake);
- `all-buttons` (every `wire:click` element of the component gets data-loading) → the two same-component tests fail;
- `no-event-origin` (supportListeners.js) → event-origin test fails;
- `cancel-keeps` (`invokeOnCancel()` no longer finishes the message) → cancel test fails.

Results: fixed tests 5/5 runs unloaded, 5/5 with `--cpus=1` on both containers (unfixed 4/5 fail there); both
injections pass. The class has 5 tests (the 5th, `…not_added_to_poll_directives`, unchanged, no CI failure).

## Review and PR
- Step 5: independent reviewer GREEN (2026-12-11): send-buffer injection fails the base test at :67 with the CI
  message and passes fixed; the server delay fails 3 base tests; the 5 mutations fail the fixed class; class 1x
  unloaded and 5x at 1 CPU; base, identity, unsigned commit, trailer, one file, no `dist/` checked.
- Step 6: upstream 4.x still 502483cd and no duplicate PR (2026-12-11); PR text `pr-body.md` (title
  `[4.x] Fix flaky data-loading browser tests`); compare link and push command on the board record.

## Links
- Sibling fix lw-02 (`SupportWireLoading`, same helper idea; this PR keeps its own copy so each PR stands alone).
- KNOWLEDGE.md section 6 row: `Did not see expected attribute [data-loading]` (Livewire Dusk, fixed pause vs. a timed request)
- PR: <upstream PR, once opened>
