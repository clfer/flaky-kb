# fix-51: AsyncDecoratorTraitTest::testConnectionClosedBeforeTheEndOfTheHeadersIsATransportError

- Board record: `fix-51` · cause `httpclient-respond-close-url-warning` · repository: `symfony/symfony` · base branch: `7.4`
- Entry ids: `…AsyncDecoratorTraitTest::testConnectionClosedBeforeTheEndOfTheHeadersIsATransportError#b1dc896a` and
  `…::testConnectionClosedAfterTheEndOfTheHeadersIsNotAnError#b1dc896a`
- CI failures, all Windows `x86 / minimal-exts / lowest-php`: push jobs 148127680222 (8.3), 148145635228 (8.2),
  151734598181 (8.3); PR jobs 148047402594, 148323702397. Message: `Malformed URL "http://127.0.0.1:51087` + newline +
  `Warning: stream_socket_accept(): Accept failed: …/": backslashes are not allowed.`

## Intent
- The HttpClient tests (8eb9b2f7211): with `NativeHttpClient`, a connection closed before the end of the response
  headers is a `TransportException`; one closed after them is a normal response.
- `Process::waitUntil()` (#27742, #66620): its callback sees the output of the process, so it returns as soon as the
  awaited output is there.

## Mechanism
Product bug in `Process`, not a 10 s stall of the runner as the triage supposed.
- `Process::start()` ends with `updateStatus(false)`: it writes STDIN, closes it, then reads the output.
- `respond-and-close.php` prints its address as soon as its STDIN is closed. When it gets the CPU between that write
  and that read, `start()` reads the address, before `waitUntil()` has installed its callback.
- `waitUntil()` never sees the address. It wakes up on the next output, the `stream_socket_accept()` warning 10 s
  later. `getOutput()` is then the address plus the warning: malformed URL.
- #66620 (e727b09c758, 2026-10-05) fixed the same loss for the reads made inside `waitUntil()`, not for this one. All
  the failing SHAs contain it.
- Cleaning the address in the test (triage fix idea) would not help: the server has exited when the warning is printed.
- Not proven from the CI logs: a real 10 s stall of the parent gives the same message. Hence "likely" in the PR.

## Deterministic repro
Linux, PHP 8.4 (`sf-php84`). 0.3 s before the last `updateStatus()` of `start()`, and 0.3 s between its write and its
read.

    git apply <kb>/repro/process-wait-until-start-output/inject.patch          # on 7.4
    git apply <kb>/repro/process-wait-until-start-output/inject-on-fix.patch   # on the fix branch
    ./phpunit src/Symfony/Component/HttpClient/Tests/AsyncDecoratorTraitTest.php --filter 'testConnectionClosed|testIdleTimeoutBefore'

Before the fix 12/12 fail with the CI message (same on `NativeHttpClientTest`); after it 12/12 pass on both classes.

## Fix and verification
`start()` keeps the output its own status update reads, and `waitUntil()` passes it to its callback first. The HttpClient
tests are unchanged; no assertion is removed or weakened.
- Regression test `ProcessTest::testWaitUntilSeesOutputReadByStart`, no timing: the process input is a generator that
  `start()` resumes between the launch and the read, and that waits there until the child has written. Without the fix
  3/3 fail, with it 3/3 pass.
- Mutations of `NativeResponse` (early close ignored; every response seen as closed early): the HttpClient tests fail on
  both.
- Process suite: 231 tests on 7.4, 1 failure, `testWaitStoppedDeadProcess`, the same on unmodified 7.4: the image has no
  `pcntl`, so `SIGSTOP` is undefined.
- On 8.2 (the fix applies as is): the same results, Process 246 tests with only that failure, the 12 HttpClient cases pass.
  No `Process` conflict when merging into 8.1, 8.2 and 8.3.
- Independent review GREEN (2026-12-17), all 7 checks; HttpClient suite 1460 tests pass (without IPv6, Amp, `testUnixSocket`).
- Windows (fork, `windows-2022`, PHP 8.4.1 x86, same setup as the failing job; branches `ci-repro-fix51`
  [before](https://github.com/clfer/symfony-fork/actions/runs/49994524376), `ci-repro-fix51-after`
  [after](https://github.com/clfer/symfony-fork/actions/runs/49994524343), 2026-12-17). The injection is switched on by
  `FIX51_INJECT`, in `start()` and `WindowsPipes::readAndWrite()`, 0.5 s each; the "before" branch keeps the new test:
  - forced race, `--filter testConnectionClosed`: before 3/3 runs fail on both classes, all 8 tests with the CI message
    `Malformed URL "http://127.0.0.1:…`; after 0/3 on both;
  - regression test: before 3/3 fail, after 0/3;
  - nothing injected, 20 runs of the two classes (160 tests): 0 failures before and after, so no evidence from the
    natural race either way;
  - Process suite (226 tests, 24 skipped): before 1 failure, the new test; after OK.

## Links
- KNOWLEDGE.md section 6 row: `Malformed URL "http://127.0.0.1:…`
