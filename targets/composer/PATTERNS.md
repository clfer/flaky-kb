# Flaky-test patterns: composer/composer

Seen in this target. Patterns that hold for any target: `PATTERNS.md` at the repository's root (its section 1 gives the
format of a row). `flaky_scan.py candidates` matches the rows of both.

## 1. Classification patterns

| Signature | Cause | Usual fix |
|---|---|---|
| `TransportException: curl error 28 while downloading https://packagist.org/api/security-advisories/: Connection timed out after 10005 milliseconds` in composer `AuditCommandTest` (testAuditPackageWithNoSecurityVulnerabilities, testAbandonedReplacementIsPrintedLiterally), Linux and macOS, 2026-09..12 | the test project has no `repositories`, so `TestCase::initTempComposer()` leaves packagist.org enabled and `audit` calls the live advisory API; a slow connection hits curl's 10 s timeout (cmp-02, `repro/audit-tests-offline/README.md`) | give the test a repository list (`['repositories' => []]`) so packagist.org is disabled |
