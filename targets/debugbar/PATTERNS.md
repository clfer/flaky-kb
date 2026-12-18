# Flaky-test patterns: fruitcake/laravel-debugbar

Seen in this target. Patterns that hold for any target: `PATTERNS.md` at the repository's root (its section 1 gives the
format of a row). `flaky_scan.py candidates` matches the rows of both.

## 1. Classification patterns

| Signature | Cause | Usual fix |
|---|---|---|
| `Did not see expected text [Tests\DataCollector\Livewire\DummyComponent] within element [body]` in laravel-debugbar Dusk `LivewireBrowserTest::testLivewireCollectsView` | after a Livewire update the page text (`You are #2`) appears at once, but the debugbar loads that request's data in a second AJAX call to the open handler; `assertSee` right after `waitForText('You are #2')` races it. Injected 1 s delay in `OpenHandlerController::handle`: 3/3 fail (dbg-01, `repro/livewire-view-wait-for-request/README.md`) | `waitForText(<debugbar text>)` instead of `assertSee` (upstream precedent a1cbd48, #2079) |
