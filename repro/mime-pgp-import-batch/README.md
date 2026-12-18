# fix-34: PgpSignerTest::testSignatureVerifiesAgainstTransmittedBytes

- Board record: `fix-34` · entry ids: `Symfony\Component\Mime\Tests\Crypto\PgpSignerTest::*`, `PgpEncrypterTest::*`, Mailer `PgpMime*ListenerTest` (cause `mime-pgp-gpg-corrupted-protection`) · repository: `symfony/symfony` · base branch: `8.2` (lowest branch with `PgpProcess`)
- CI failures: 18 jobs 2026-09-08..12-15, Linux ubuntu-24.04 (gpg 2.4.4) and Windows (Git for Windows `gpg.EXE`). Sign path: `gpg: signing failed: Corrupted protection`; decrypt path (test helper): `gpg: public key decryption failed: Corrupted protection`. December jobs: 146034815380 (Windows), 149895804656 (8.4 low-deps), 152625235908 (8.7), 152547428014 (8.6).

## Intent
PgpSigner signs with the passphrase-protected secret key; the result has the PGP/MIME structure and a detached
signature that verifies against the signer's public key over the exact transmitted bytes. The encrypter tests decrypt
with the matching key through `PgpTestingProcess`. Read from the test bodies and `PgpProcess` (added in 654bc2070d9).

## Mechanism
A GnuPG bug, still present in 2.4.8, 2.5.5 and master:
1. `PgpProcess::storeKey()` (and the test helper's `storeKeys()`) import the secret key without `--batch` and with a
   loopback passphrase, so gpg-agent converts it at import and re-protects it (`openpgp-s2k3-ocb-aes`) with a random
   8-byte salt and 12-byte nonce (`agent/protect.c:437`, `gcry_create_nonce(iv, 20)`).
2. The key file is written by `nvc_set_private_key()` (`common/name-value.c:716-750`): it prints the S-expression in
   libgcrypt's advanced format, where binary that looks printable is written as a `"quoted string"`, then collapses
   whitespace without regard to quotes: a space after a space, `(` or `)` is dropped.
3. On first use, `agent_unprotect()` reads a 7-byte salt (or 11-byte nonce) and returns
   `GPG_ERR_CORRUPTED_PROTECTION` (`protect.c:1191`, `:1213`, `:1217`).

Probability: ~5.6e-5 per protected key (Monte Carlo of libgcrypt's string encoding + the collapse rule), which is why
natural loops never reproduce it (0/1140 on 2026-12-04, 0/2400 CI-shaped on 2026-12-18). Same agent code on Windows.
Fingerprint in the logs: the exact `Corrupted protection` stderr on the first use of a key imported seconds before;
the salt itself is never logged. The earlier search read `agent_unprotect()` against valid files; the damage is done
at write time.

## Deterministic repro
`shim.c` (LD_PRELOAD on gpg-agent) forces the salt; `run.sh` builds an image with gpg (`gpg.Dockerfile`) and runs the
Mime Pgp tests through `php84.sh`'s options:

    <kb>/repro/mime-pgp-import-batch/run.sh            # salt "ab( cdef"
    <kb>/repro/mime-pgp-import-batch/run.sh abXYcdef   # control

Results (gpg 2.4.7 in the image; also the host's gpg 2.4.4 with the CI command lines):
- base `upstream/8.2` 053e6318a3e, salt `ab( cdef`: `Tests: 22, Errors: 13` (32 `signing failed`, 5 `public key
  decryption failed: Corrupted protection`); control salt: OK.
- fix branch: OK (22 tests, 64 assertions) with the corrupting salt.
- The stored key reads `(sha1 "ab(cdef" "65536")`: the space is gone.

## Fix and verification
`fix-mime-pgp-import-batch` (8.2): `--batch` on the import in `PgpProcess::storeKey()` and `PgpTestingProcess::storeKeys()`.
In batch mode gpg-agent keeps the key in its OpenPGP protection and converts it in memory on first use; the sign never
reads the key file back (a second use of the same home would, but `PgpProcess` uses a fresh home per call). No
assertion changed. Mutation: signing `$data."mutated"` in `PgpProcess::sign()` makes all 6 `PgpSignerTest` tests fail
("Signature is not valid"). Suites: Mime 731 tests OK, Mailer 1596 tests OK (`--exclude-group tty,benchmark,intl-data,integration,network`).
Upstream GnuPG report of the name-value.c bug: not filed (user's call).

## Links
- Cause: `flaky-scan/symfony/causes.json` `mime-pgp-gpg-corrupted-protection`
- PR: <upstream PR, once opened>
