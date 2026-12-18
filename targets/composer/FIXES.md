# Finished fixes: composer/composer

One line per fix in a final state (merged, closed, rejected, dropped, already fixed), newest id first. Open fixes are on the board only. Cause and usual fix: `PATTERNS.md`; repro notes: `repro/<slug>/` at the repository's root.

| Id | Test | Branch | Outcome | Notes |
|---|---|---|---|---|
| cmp-02 | `AuditCommandTest::testAuditPackageWithNoSecurityVulnerabilities`, `testAbandonedReplacementIsPrintedLiterally` | main | merged 2026-12-04, [composer/composer#13343](https://github.com/composer/composer/pull/13343) | The tests reached packagist.org. `repro/audit-tests-offline` |
| cmp-01 | `ZipTest::testThrowsExceptionIfZipExtensionIsNotLoaded` | main | rejected | Not flaky: the discovery check read the skip reason as a failure |
