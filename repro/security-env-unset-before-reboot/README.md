# fix-43: AccessTokenTest::testTheEnvVarsOfTheResourceAreResolvedWhenTheContainerIsCompiled

- Board record: `fix-43` · entry id: `Symfony\Bundle\SecurityBundle\Tests\Functional\SecurityRoutingIntegrationTest::testInvalidIpsInAccessControl#8ae4179f` (cause `security-env-unset-before-reboot`) · repository: `symfony/symfony` · base branch: `8.2` (the test exists on 8.2 and 8.3 only; merges cleanly into 8.3)
- CI failures: job [145608094873](https://github.com/symfony/symfony/actions/runs/47498862499/job/145608094873) (8.2, unit 8.5, sha 1464090cd6, 2026-12-05) and job [145706007631](https://github.com/symfony/symfony/actions/runs/47530387056/job/145706007631) (8.2, unit 8.6, sha 44e7fa9664): data set #0 fails with `RuntimeException: The value of the configuration option "security.firewalls.main.access_token.resource_metadata.resource" must be known when the container is compiled: Environment variable not found: "RESOURCE_URL".` from `KernelBrowser.php:281` (the `boot()` after the reboot's `shutdown()`) at `AccessTokenTest.php:135` (the second request), then 221 cascade errors `Booting the kernel before calling "...WebTestCase::createClient()" is not supported` (the class's member entry is one of them). The 7.4 high-deps hits of 12-09 in the same entry are another break (`FirewallListener::reset()` undefined), not this cause.

## Intent
Added by 5418490619d ("[Config][SecurityBundle] Make the `resource` of `resource_metadata` work across environments", with `->resolvesAtCompileTime()` on the `resource` node and the BaseNode support for env vars interpolated in a string): an env var in `resource` (whole value, or interpolated as `http://%env(RESOURCE_HOST)%/foo`) is resolved when the container is compiled, so the route and the `WWW-Authenticate` URL derived from its path agree, and the compiled container serves both the challenge and the metadata document **without the env var at runtime** (that is why the test unsets it right after `createClient()`).

## Mechanism
- `KernelBrowser::doRequest()` reboots the kernel before every request but the first: `shutdown()` then `boot()` (`src/Symfony/Bundle/FrameworkBundle/KernelBrowser.php:281` at 1464090cd6). In debug mode, `boot()` → `KernelTrait::initializeBundles()`/`initializeContainer()` check `ConfigCache::isFresh()` unless `KernelTrait::$freshCache[$path]` is already set; `$freshCache` is set only by a check that found the cache fresh, never after a build.
- The debug container tracks `Tests/Functional/app/config/reference.php` and `schema.json` (`FileResource`s added by `PhpConfigReferenceDumpPass`/`JsonSchemaConfigDumpPass`), which the build itself writes when their content changes; `AbstractWebTestCase::deleteTmpDir()` removes both in `setUpBeforeClass()`, so data set #0, the class's first debug build, writes them mid-build.
- `ResourceCheckerConfigCache::write()` dates the meta file back to the build start (`touch(meta, filemtime(meta) - (time() - buildTime))`, b2ef39a44a6), and freshness is `filemtime(resource) <= filemtime(meta)` at one-second granularity. A tracked file written in a later second than the meta's date makes the cache stale.
- `KernelTestCase::bootKernel()` reboots once after a build (cache warmer): a stale cache there is compiled again while the env var is still set. The failure needs a second stale check, at the reboot before request 2, after `unset($_ENV[$name])`: the container is compiled again without the env var → the CI message. `tearDown()`'s `ensureKernelShutdown()` then calls `boot()` again, which fails the same way before `$booted` is reset, so every later test of the process hits `Booting the kernel before calling createClient()` (and AutowiringTypesTest the RESOURCE_URL error, from the leftover kernel).
- Locally (PHP 8.4, Docker) the natural loop passed 25/25; the exact clock coincidence that gave two stale checks on the CI 8.5/8.6 runners is not identified (candidates: the meta write race of fix-03/fix-40 in the second build, coarse vs fine file timestamps). Root cause stays "likely". The log fingerprint (rebuild from `KernelBrowser.php:281`, line 135, then the cascade) matches.

## Deterministic repro
Patches in this directory, applied on the fix worktree (`symfony-fork-fix-security-env-unset-before-reboot`); `runN.sh N <filter>` runs the test N times (mount it with `DOCKER_OPTS="-v <dir>:<dir>"`).

    git apply <kb>/repro/security-env-unset-before-reboot/inject-meta-race-2s.patch
    DOCKER_OPTS="-v $D:$D" <kb>/php84.sh $D/runN.sh 6 testTheEnvVarsOfTheResourceAreResolved

- `inject-meta-race-2s.patch` (product side, `ResourceCheckerConfigCache::write()`: meta dated 2 s before the build start): base 6/6 fail with `Environment variable not found: "RESOURCE_URL"` at `AccessTokenTest.php:135`; fixed 6/6 pass.
- `inject-meta-race.patch` (the same, 1 s: the write race forced in every build): base 2/10 fail with the same message and line; fixed 10/10 pass.
- `inject-leftover-schema-mtime.patch` (test side, base test only: `schema.json` dated 2 s ahead right after `createClient()`): whole `Tests/Functional/` directory, base: data set #1 fails with `RESOURCE_HOST` at line 136, then 236 errors / 1 failure out of 243 tests, 225 of them `Booting the kernel before calling createClient()` (the CI cascade); fixed (same line inserted before `disableReboot()`): 243 tests OK.

## Fix and verification
- Branch `fix-security-env-unset-before-reboot` on 8.2, commit 43c726e9db7 (one file, test only): `$client->disableReboot()` right after the `try`/`finally` that unsets the env var. Both requests use the container compiled with the env var and still run without it. No assertion changed or removed; no longer exercised: the reboot between the two requests (not what the test is about; the first boot already loads the dumped container from the cache file).
- Rejected: the triage idea (keep `$_ENV[$name]` set until the last request). It drops the "without the env var at runtime" half of the intent: mutation M3 below passes data set #0 with it.
- Mutations, fixed test: M1, `->resolvesAtCompileTime()` removed from the `resource` node (`AccessTokenFactory.php:121`): 2/2 fail (`InvalidConfigurationException`, got "" / `http://%env(RESOURCE_HOST)%/foo`). M3, metadata `resource` read from `%env(RESOURCE_URL)%` at runtime: 2/2 fail (`500 is identical to 200`, line 141); with the env kept set (triage idea) data set #0 passes. Reverting the BaseNode hunk of 5418490619d no longer applies on 8.2 (not run).
- Suite: `src/Symfony/Bundle/SecurityBundle/` 999 tests OK (PHP 8.4, sf-php84).

## Links
- KNOWLEDGE.md section 6 row: `security-env-unset-before-reboot` (added at step 6)
- PR: not opened yet
