# Flaky-test patterns: symfony/maker-bundle

Seen in this target. Patterns that hold for any target: `PATTERNS.md` at the repository's root (its section 1 gives the
format of a row). `flaky_scan.py candidates` matches the rows of both.

## 1. Classification patterns

| Signature | Cause | Usual fix |
|---|---|---|
| `ProcessTimedOutException: The process "php bin/console make:…" exceeded the timeout of 30 seconds.` in maker-bundle `tests/Maker/*` (make:webhook, make:schedule, make:security:custom), mostly Windows (8.2, highest) | `MakerTestEnvironment::createInteractiveCommandProcess()` gives the maker process 30 s (not the 60 s Process default), and the maker runs its own network-bound `composer require <pkg>` inside it (`InstallDependencyTrait`, `MakeSchedule::generate()`) when the test didn't pre-install the package. Injected delay on that call only (PATH `composer` shim, 2-arg `require`): +25 s pass, +28 s fail (mb-01) | test-only: `addExtraDependencies('<pkg>')` so composer runs at app build (no timeout). symfony/scheduler needs symfony/messenger, or its recipe's cache:clear fails (hidden before: make:schedule ignores its composer result) (mb-01) |
