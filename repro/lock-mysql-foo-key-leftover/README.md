# fix-44: MysqlStoreTest + DoctrineDbalMysqlStoreTest::testResourcesDifferingOnlyByCase (and 8 more "foo" tests)

- Board record: `fix-44` · cause: `lock-mysql-foo-key-leftover` (12 entries, `#18d60d28`, in `flaky-scan/symfony` and
  `flaky-scan/pr`) · repository: `symfony/symfony` · base branch: `8.2` (the two classes exist on 8.2+ only)
- Also: `MysqlStoreTest` / `DoctrineDbalMysqlStoreTest` `testExistsOnKeyClone`, `testDeleteKeyWhileNotOwned`,
  `testStoresAreStateless`, `testDsnConstructor`, `testStringifiedFetches`, `testNativePreparedStatements`,
  `testPutOffExpirationWhenLockIsLost`, `testDeleteReleasesTheResourceWhenLockIsLost`.
- CI failures (14, job "Integration (8.4)"), all `LockConflictedException: Lock already acquired by other connection.`
  on the test's first `save()`:
  - push 8.2 job 100148566688 (81fb59ecb, 2026-09-02): the 5 DoctrineDbal tests after `testOtherConnConflictException`;
  - push 8.2 job 145610079750 (f89666a5d, 2026-12-05): DoctrineDbal `testResourcesDifferingOnlyByCase` alone;
  - PR job 145404534009 (2026-12-04): MysqlStoreTest `testDeleteKeyWhileNotOwned`, then (after `testStoresAreStateless`
    and `testDsnConstructor` passed) the 5 tests from `testStringifiedFetches` to `testResourcesDifferingOnlyByCase`;
  - PR jobs 114742022338 (10-12), 142347177709 (12-01): MysqlStoreTest `testResourcesDifferingOnlyByCase` alone.

## Intent
Each test checks one behaviour of the MySQL advisory-lock stores (`MysqlStore` 003f20e5be9, `DoctrineDbalMysqlStore`
1ada1bacf0e) on a lock it takes itself. The resource name `foo` is not part of it; only
`testResourcesDifferingOnlyByCase` needs two names that differ only by case (MariaDB compares lock names
case-insensitively, the stores hash them).

## Mechanism
- 9 tests per class lock the literal resource `foo`: lock name `sha256('foo')`, global to the server. Both classes
  use the CI's one MySQL (`MYSQL_DSN=mysql:host=localhost`, `MYSQL_HOST=127.0.0.1`, integration-tests.yml).
- Several tests end still holding it: `testOtherConnConflictException`, `testExistsOnKeyClone`,
  `testDeleteKeyWhileNotOwned`, `testDsnConstructor`, `testDeleteReleasesTheResourceWhenLockIsLost`,
  `testResourcesDifferingOnlyByCase`.
- The store and its connection go with the test's locals, so the client closes the connection (COM_QUIT) at the end
  of the test. MySQL releases a `GET_LOCK()` only when its session thread ends after that, which the client does not
  wait for. The next test's `GET_LOCK(name, 0)` on a new connection can run first: `save()` gets 0 and throws.
- CI fingerprint: every failing test follows a test that ends with `foo` held, or another failing test of the same
  series (series end when the server finishes the session). `testResourcesDifferingOnlyByCase` failed alone 3 times,
  each time after `testDeleteReleasesTheResourceWhenLockIsLost`, which ends holding `foo`.
- Probe (`probe-release-race.php`: connect + `GET_LOCK`, drop the connection, reconnect + `GET_LOCK(…, 0)`): 0/2000
  conflicts with an idle MySQL 8.4 container, 2/500 with the container at `--cpus 0.1`. Natural loop of
  `MysqlStoreTest` at `--cpus 0.1`: 0/10 (proves nothing).

## Deterministic repro
`inject-late-session-end.patch` adds a `__destruct()` to both stores that keeps the dropped store's connection open
(the server ending the session late); `INJECT_KEEP=N` keeps only the last N.

    git apply <kb>/repro/lock-mysql-foo-key-leftover/inject-late-session-end.patch
    ./phpunit src/Symfony/Component/Lock/Tests/Store/MysqlStoreTest.php   # and DoctrineDbalMysqlStoreTest.php

Needs `pdo_mysql` (the `sf-php84` image lacks it: a local image `FROM sf-php84` + `docker-php-ext-install pdo_mysql
pcntl posix`), a `mysql:8.4` container, and `MYSQL_DSN`, `MYSQL_HOST`, `MYSQL_USERNAME`, `MYSQL_PASSWORD`.

Expected:
- base, all sessions kept: the 9 `foo` tests after `testOtherConnConflictException` fail with the CI message, in each
  class; `INJECT_KEEP=1`: exactly `testDeleteKeyWhileNotOwned`, `testStringifiedFetches`,
  `testResourcesDifferingOnlyByCase` fail (the tests that follow a test ending with `foo` held);
- fixed: both classes green in both variants, and both classes in one process (`--filter MysqlStoreTest` on the
  `Tests/Store` dir, 46 tests).

## Fix and verification
- Each test locks a resource named after itself (`new Key(__METHOD__)`, which includes the class, so the two classes
  differ too); `testResourcesDifferingOnlyByCase` uses the lower- and upper-cased `'<short class>::'.__FUNCTION__`
  (48 and 60 chars). Test-only, no assertion changed. `DoctrineDbalMysqlStoreTest::testInvalidDriver` keeps `foo`
  (sqlite, no MySQL lock).
- Review round 1 (CHANGES-NEEDED): the first version used `strtolower/strtoupper(__METHOD__)`, 77-94 chars, over
  MySQL's 64-char lock-name limit, so the case test only covered hashed names; a store hashing only names over 64
  chars (shorter ones raw, which MySQL 8.4 compares case-insensitively) failed the base test but passed the fixed
  one. Lesson: a per-test resource name that replaces a short literal must keep the literal's properties (length,
  charset) when the test is about the name.
- Mutations (fixed tests, both classes): lock name hashed from the lowercased resource fails
  `testResourcesDifferingOnlyByCase` (and `testPutOffExpirationWhenLockIsLost`, which hashes the key itself and now has
  upper-case letters); `GET_LOCK` 0 taken as acquired fails `testOtherConnConflictException`; `delete()` without the
  `exists()` guard fails `testDeleteKeyWhileNotOwned`; `delete()` keeping the key in the internal store fails
  `testDeleteReleasesTheResourceWhenLockIsLost`; `putOffExpiration()` without its check fails
  `testPutOffExpirationWhenLockIsLost` (the last four on `MysqlStore`); names of at most 64 chars used raw (the
  reviewer's mutation) fails `testResourcesDifferingOnlyByCase` in both classes.
- Lock component suite (MySQL env only): 713 tests OK, 290 skipped (other backends).

## Links
- KNOWLEDGE.md section 6 row: `LockConflictedException: Lock already acquired by other connection.`
- Review: round 1 CHANGES-NEEDED (case test names over 64 chars), round 2 GREEN (2026-12-12).
- PR: none yet (fix branch `fix-lock-mysql-foo-key-leftover`, 00d566a421d, not pushed; PR text in the board record)
