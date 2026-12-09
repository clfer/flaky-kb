# cmp-02: Composer AuditCommandTest::testAuditPackageWithNoSecurityVulnerabilities (+ testAbandonedReplacementIsPrintedLiterally)

- Board record: `cmp-02` · repo composer/composer · base branch: `main` · fix branch `clfer/composer-fork:fix-audit-tests-offline`
- CI failures (workflow "Continuous Integration", all `pull_request`; 92 failed jobs of 2026-09-04..12-03 grepped by a read-only sub-session):
  - runs 34519055343 (8.5 macOS, 2026-09-10), 41484892200 (8.2 ubuntu, 11-02; passed on attempt 2, same commit), 41717225292 (8.5 ubuntu, 11-03), 46757115522 (7.2 lowest ubuntu, 12-01) → `testAuditPackageWithNoSecurityVulnerabilities`
  - run 46755575135 (8.6 highest-ignore ubuntu, 12-01) → `testAbandonedReplacementIsPrintedLiterally`
  - message: `Composer\Downloader\TransportException: curl error 28 while downloading https://packagist.org/api/security-advisories/: Connection timed out after 10005 milliseconds`, stack through `ComposerRepository.php:808` ← `RepositorySet.php:317` ← `Auditor.php:86` ← `AuditCommand.php:114` ← `AuditCommandTest.php:57`.
- Found while rejecting cmp-01 (ZipTest: its "error" was a skip message).

## Mechanism
Both tests call `initTempComposer()` with no `repositories` key. `TestCase::initTempComposer()` (tests/Composer/Test/TestCase.php:171-177) only adds `packagist.org: false` when a `repositories` key exists, so packagist.org stays enabled. `audit --locked` then downloads `https://repo.packagist.org/packages.json` and POSTs to `https://packagist.org/api/security-advisories/`. When the runner's connection to packagist.org is slow, curl's 10 s connect timeout throws a TransportException. Every other test in the class uses a local `package` repository and never touches the network.

## Deterministic repro
`stall_proxy.py` (this directory) is a forward proxy that accepts `CONNECT packagist.org:443` and never answers; every other host is tunnelled through `$UPSTREAM`.

    UPSTREAM=$HTTPS_PROXY python3 -I ../flaky-kb-clfer/repro/audit-tests-offline/stall_proxy.py 18080 &
    HTTPS_PROXY=http://127.0.0.1:18080 https_proxy=http://127.0.0.1:18080 COMPOSER_ALLOW_SUPERUSER=1 \
      vendor/bin/simple-phpunit tests/Composer/Test/Command/AuditCommandTest.php

(Outside a proxied cloud session, use any upstream proxy, or point `HTTPS_PROXY` at an unreachable port to cut all network: same 2 tests, curl error 7.)

Result: before the fix, 2/13 error with exactly `curl error 28 while downloading https://packagist.org/api/security-advisories/: Connection timed out after 10006 milliseconds`; after it, 13/13 pass (32 assertions, same count as an online run), also with all network cut.

## Fix and verification
`initTempComposer(['repositories' => []])` in the 2 tests (the pattern of HomeCommandTest): packagist.org is disabled, the audit finds no advisory source and still prints "No security vulnerability advisories found." / the abandoned notice the tests assert. Test-only, 2 lines.
Full suite (cloud session, PHP 8.3.6): 4260 tests, the same 4 failures as unmodified upstream `main` (DiagnoseCommandTest x2, CompletionFunctionalTest #7, StatusCommandTest dist download: proxy and locally removed phpstan).

## Links
- Checklist: `CONTRIBUTING-CHECKLIST-composer.md`
- PR: (not opened yet)
