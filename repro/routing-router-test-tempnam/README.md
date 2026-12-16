# fix-48: RouterTest::setUp

- Board record: `fix-48` · entry id: `src/Symfony/Component/Routing/Tests/RouterTest.php:36#845f17da` · repository: `symfony/symfony` · base branch: `7.4`
- CI failures, `mkdir(): File exists` at the `mkdir()` of `setUp()`, Windows `x86 / minimal-exts / lowest-php`: push job [115284636312](https://github.com/symfony/symfony/actions/runs/38394037308/job/115284636312) (8.2, 2026-10-13), PR job [103909593198](https://github.com/symfony/symfony/actions/runs/34823306925/job/103909593198) (8.2, 2026-09-14)
- The other member of the cause, `ProcessTest.php:184#6977aa20`, has another mechanism and was already fixed upstream by #66995 (KNOWLEDGE.md section 6).

## Intent
`RouterTest` checks the options, loading, matcher and generator of `Router`. Only
`testDefaultLocaleIsPassedToCompiledGeneratorCacheClass` (9aa66e2f598) uses the cache dir: the generator built from the
dumped cache still receives the default locale, and the routes are loaded once to write that cache.

## Mechanism
`setUp()` (RouterTest.php:32-34 on 7.4) calls `tempnam(…, 'sf_router_')`, unlinks the file, then `mkdir()`s the same
name. On Windows `tempnam()` keeps 3 characters of the prefix and has 65535 names (`sf_XXXX.tmp`). The component suites
run in parallel and many tests call `tempnam('sf_…')`, so between the `unlink()` and the `mkdir()` another process can
get the name and create it as a file.

Windows evidence, from fix-35 (same three steps): alone 0/20000, with 8 parallel workers 150/35000, the path being a
file after each failure. The CI log of fix-48 only has the warning, which does not show what held the path: the
mechanism is likely, not proven, for these two jobs.

## Deterministic repro
`inject.patch` shadows `tempnam()` with a single `sf_` name, which another process takes as soon as it is free.

    git apply <kb>/repro/routing-router-test-tempnam/inject.patch
    WD=$PWD <kb>/php84.sh php phpunit src/Symfony/Component/Routing/Tests/RouterTest.php

Before the fix, 13/13 tests report `mkdir(): File exists`; after it (`git apply --recount -C1`), 13 OK.

## Fix and verification
Branch `fix-routing-router-test-tempnam` (35dbca57367, d14adb19744), test-only: stable per-file dir
(`sys_get_temp_dir().'/sf_routing_'.hash('xxh32', __FILE__)`, the #68520 convention), emptied in `setUp()`. `setUp()` does not
create it: the `Router` does when it writes the cache, and only one test needs it (no `@mkdir()` to hide real errors).
- The cleanup is needed: with a cache file left by an interrupted run, the cache dir test run alone fails without it
  (`load()` never invoked) and passes with it.
- Mutations of `Router::getGenerator()`: default locale not passed, or cache written without loading the routes: the
  fixed test fails on both. No assertion removed or weakened.
- Routing suite with the fix (PHP 8.4): 1678 OK on 7.4, 1846 on 8.2, 1947 on 8.3.
- Windows (fork, `windows-2022`, PHP 8.4.1 x86; branches `ci-repro-fix48`
  [before](https://github.com/clfer/symfony-fork/actions/runs/49889014029), `ci-repro-fix48-after`
  [after](https://github.com/clfer/symfony-fork/actions/runs/49889014082)):
  - another process calls `tempnam()` until it gets the freed name, cache dir test only: before 3/3 fail with
    `mkdir(): File exists`, after 0/3 (all the `tempnam()` names tried, none is the test's dir);
  - 8 parallel `tempnam()` workers, nothing forced: 0/300 class runs fail before and after, so no evidence either way;
  - Routing suite 3/3 OK on both.
- Two independent reviews GREEN, the second on both commits.
- Same pattern, no failure seen, not changed: `GeneratedConfigTest` (Config, 7.4 only), `ManagerRegistryTest` (Doctrine
  bridge, prefix `sym`).

## Links
- KNOWLEDGE.md section 6 row: `mkdir(): File exists`
