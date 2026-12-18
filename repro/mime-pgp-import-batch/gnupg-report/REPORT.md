> Status 2026-12-18: draft, parked, not filed: dev.gnupg.org is unavailable. Before filing, search its tracker for an existing report.

**Title:** agent: key file unreadable ("Corrupted protection") when the S2K salt or nonce is written as a quoted string containing a space

**Versions:** GnuPG 2.4.4 / libgcrypt 1.10.3 (Ubuntu 24.04), 2.4.7 / libgcrypt 1.11.0 (Debian trixie); also seen with Git for Windows' gpg. The code involved is unchanged in 2.4.8, 2.5.5 and master.

**Summary**

After a secret key is imported, gpg-agent occasionally writes a `private-keys-v1.d/<grip>.key` file that it can't read back. The first use of the key then fails with `signing failed: Corrupted protection` (or `public key decryption failed: Corrupted protection`), and the key stays unusable until it is imported again. The failure is random. We see it in CI about once in tens of thousands of imports: a fresh GNUPGHOME, `gpg --pinentry-mode loopback --passphrase-file F --import key.asc` without `--batch`, then `--detach-sign` or `--decrypt`.

**Cause**

1. When the agent re-protects an imported key, `agent_protect()` takes a random 12-byte nonce and 8-byte S2K salt from `gcry_create_nonce()` (`agent/protect.c`).
2. `nvc_set_private_key()` (`common/name-value.c`) prints the key with `gcry_sexp_sprint (GCRYSEXP_FMT_ADVANCED)`. A binary value whose bytes happen to be printable comes out as a quoted string, e.g. `(sha1 "ab( cdef" "65536")`.
3. The function then collapses whitespace, dropping any space that follows a space, `(` or `)`, without regard to quoted strings:
   ```c
   /* Collapse contiguous and superfluous spaces.  */
   if (ascii_isspace (c) && i > 0
       && (ascii_isspace (raw[i-1]) || raw[i-1] == '(' || raw[i-1] == ')'))
     continue;
   ```
   The salt becomes `"ab(cdef"`: 7 bytes.
4. On use, `agent_unprotect()` finds a salt length other than 8 (or a nonce length other than 12) and returns `GPG_ERR_CORRUPTED_PROTECTION`.

Only a raw space can be lost: libgcrypt escapes `\b \t \v \n \f \r` inside quoted strings (`convert_to_string()` in `src/sexp.c`), so the newline replacement in the same loop never touches a value.

**Reproduction**

Forcing the salt makes it deterministic. `shim.c` is an LD_PRELOAD override of `gcry_create_nonce()` that is active only inside gpg-agent; `repro.sh` generates a protected test key, imports it into a fresh home without `--batch` while the salt is forced, then signs. Results with 2.4.4:

| forced salt | stored in the key file | sign |
|---|---|---|
| `abXYcdef` | `(sha1 abXYcdef "218240000")` | OK |
| `ab( cdef` | `(sha1 "ab(cdef" "180967424")` | `signing failed: Corrupted protection`, exit 2 |
| `ab  cdef` | `(sha1 "ab cdef" "208089088")` | `signing failed: Corrupted protection`, exit 2 |

```sh
./repro.sh 'ab(_cdef'    # '_' stands for a space
```

The natural rate is rare: by our estimate, around 1 in 10,000 to 1 in 100,000 protected keys. That depends on how often libgcrypt chooses the quoted-string form for random bytes.

**Earlier reports**

The same symptom was reported before, both times as a rare failure in CI or a test suite, and closed without a cause being found:

- T5309 (2021, gpg 2.2.25 from Git for Windows, plus one macOS run): "key generation failed: Corrupted protection" and "public key decryption failed: Corrupted protection". It was closed as Resolved because MSYS builds are not supported; no code change.
- Gentoo bug 641450 (2017, gnupg 2.2.3 test suite): "make_keysig_packet failed for backsig: Corrupted protection" during `--quick-add-key`. Left unexplained.

These may share this cause only if those versions wrote keys in the extended (name-value) format; we have not checked that for 2.2.x.

**Suggested fix**

In `nvc_set_private_key()`, leave the contents of quoted strings untouched while collapsing whitespace. Another option is to print binary atoms as hex (`#..#`) in key files. Already-damaged key files can't be recovered: the dropped byte is lost.

**Workaround**

Import with `--batch`. The agent then keeps the key in `openpgp-native` form and converts it in memory on first use. It still writes the converted file, so a second use of the same key can hit the bug.
