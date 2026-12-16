1️⃣ **Wanted/needed?** No discussion opened. The `data-loading` browser tests fail intermittently in CI with `Did not see expected attribute [data-loading] …` or `Saw unexpected attribute [data-loading] …` on `toast-action`, `refresh1`, `slow-request` or `slow-request2`: 24 failures across 4 tests between 2026-09-05 and 2026-11-30 on `4.x` and PR branches, each passing on re-run. Several jobs fail in both passes of the shard's in-job retry: for example, job 105344665787 failed line 76, then line 42 on the retry.

2️⃣ **Own branch?** Yes, `fix-data-loading-fixed-pause` on my fork, targeting `4.x`.

3️⃣ **Unrelated changes?** No. One test file: `src/Features/SupportDataLoading/BrowserTest.php`.

4️⃣ **Tests?** This PR only changes tests.

5️⃣ **Description**

The actions sleep a fixed 200-400ms, and the tests check `data-loading` inside that window with fixed pauses:

```php
->click('@refresh1')
// Wait for the first request to start...
->pause(6)
->assertAttribute('@refresh1', 'data-loading', 'true')
// ...
// Wait for the first request to finish...
->pause(350)
```

Both ends of the window depend on timing, and CI shows both:

- `data-loading` is set in `onSend`, which runs from the 5ms send buffer (`setTimeout` in `js/request/messageBus.js`). On a loaded runner that timer can fire after `click()` returned and the pause elapsed: `Did not see expected attribute` (lines 40, 67, 115). In the cancel test, the 50ms `setTimeout(() => message.cancel())` can also fire before the first assertion (line 163).
- Each Dusk command is a WebDriver round trip, and the server can be slow. So the later assertions can run before the request ended (`Saw unexpected attribute`, lines 42, 76, 126), or after the second request already ended (line 127).

Both cases reproduce on demand. With the send buffer raised to 300ms, the tests fail at lines 40, 67, 115 and 163. With 400ms added to `HandleRequests::handleUpdate()`, they fail at lines 42, 76 and 126. Unmodified, the class failed 3 runs out of 5 on my machine, and 4 out of 5 with one CPU per container.

**The fix:** the listener, `hydrate()` and the slow actions hold the request on the server until the test releases it. The Dusk server handles one request at a time, so held requests finish in order. The tests wait until the request has reached the server instead of pausing, run the same assertions while the request is known to be in flight, then release it:

```php
public function hydrate() {
    BrowserTest::holdRequestUntilReleased();
}

// ...
->click('@refresh1')
->waitUsing(5, 25, fn () => static::heldRequestCount() === 1)
->assertAttribute('@refresh1', 'data-loading', 'true')
->assertAttributeMissing('@refresh2', 'data-loading')

->tap(fn () => static::releaseHeldRequest())
->waitUntilMissing('[dusk="refresh1"][data-loading]')
```

`data-loading` is set in the same JS task that calls `fetch()`, so it is there as soon as the server has the request. `holdRequestUntilReleased()` waits until the test writes a one-shot release file, and gives up after 10s so a request that is never released can't block the test server.

- **Second-request test:** Livewire defers the second click until the first request finishes. The test releases the first request, waits until the second one reaches the server, then asserts that only `slow-request2` is loading.
- **Cancel test:** the test cancels the request itself (`window.cancelMessage()`) while it is held, instead of using a 50ms timer, so only the cancellation can clear the attribute.

No assertion is removed. One check is looser: the attribute's removal after a finished request is now waited for (up to 5s), instead of being checked after a fixed 350ms. A request whose attribute is never removed still fails. Only the fixed pauses are gone.

To check that the tests still catch real regressions, I broke the JS in turn, rebuilt `dist/` and re-ran them. Each of these breaks fails the updated tests:

- `data-loading` is never set;
- it is never removed;
- it is set on every `wire:click` element of the component;
- the listener's event origin is dropped;
- a cancel no longer clears it.

**Results:**
- With either injected delay, the updated tests pass.
- They pass 5 runs out of 5 unloaded, and 5 out of 5 with one CPU per container.
- The whole `SupportDataLoading` browser test class passes (5 tests).

🤖 Generated with Claude Code.  
Full analysis [artifact](https://claude.ai/artifact/XXX)

🙋 Reviewed before opening the PR.
