# guzzle/guzzle

Fork, ids and scan directory: `KNOWLEDGE.md` "This analysis". Upstream PR rules: `CHECKLIST.md`.

## Setup (2026-12-04)
- Target `8.6` (latest); `7.17` maintenance gets a separate counterpart PR only with the user's go.
- The maintainer fixes flaky tests himself (#3994, #3815): search upstream for a fix of the same test before starting a fixer.
- The environment `guzzle-fork` seeds Composer's cache for the dist-only `guzzle/client-integration-tests`, then runs `composer install --prefer-source` (next section).
- The scan reads the push and pull_request runs of `ci.yml`.

## Test runs in a cloud session
- **Dist-only Composer package on GitHub (guzzle, 2026-12-04):** a `"type": "package"` repository with only a codeload zip (no git source, so `--prefer-source` can't help) gets the proxy's repo gate 403. The user approved seeding Composer's cache: anonymous `git fetch --depth 1` of the pinned commit, `git archive --format=zip --prefix=<name>-<ref>/`, saved as `<cache-files-dir>/<vendor>/<name>/<sha1 of the dist URL>.zip` (key from Composer `FileDownloader`; checked on 2.8.12: install says "Extracting archive", no download). Read the dist URL from `composer.json` `repositories` (`composer.lock` is gitignored upstream, so a fresh clone has none: the first script failed on it). Allowlisting `codeload.github.com` doesn't help: the 403 is GitHub's per-session repo gate ("GitHub access to this repository is not enabled for this session"), after the proxy CONNECT succeeds. Used in the `guzzle-fork` environment's setup script (`guzzle-fork.sh`).
- **Proxy variables break HTTP-client proxy tests (guzzle, 2026-12-04):** with the session's `HTTP(S)_PROXY`/`NO_PROXY` set, guzzle `CurlFactoryTest::testFirstProxyTunnelOwnerReusesPooledHandleWithoutPurging` and `testPersistentRequireAllowsExplicitReuseOptionsSetToFalse` fail every run; both pass with those variables unset (`env -u HTTPS_PROXY -u HTTP_PROXY -u https_proxy -u http_proxy -u NO_PROXY -u no_proxy -u ALL_PROXY -u all_proxy`). Local failures, not flakes.
