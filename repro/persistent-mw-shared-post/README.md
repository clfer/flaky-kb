# lw-01: Livewire\Mechanisms\PersistentMiddleware\BrowserTest::test_that_authorization_middleware_is_re_applied

- Board record: `lw-01` · cause `livewire-persistent-mw-shared-post` (members `test_that_authorization_middleware_is_re_applied#d5def3fb`, `test_that_authorization_middleware_is_re_applied_on_page_components#d5def3fb`) · repository: `livewire/livewire` · base branch: `4.x`
- CI failures: 150 over 57 runs, 2026-09-05..12-09, every Browser shard and branch (main included, run 48340628052 job 148434116719), always both tests together: `Facebook\WebDriver\Exception\TimeoutException: Waited 5 seconds for text [Protected Content].` at `BrowserTest.php:189` and `:266` (4.x 502483cd).

## Intent
The `can:update,post` authorization middleware must be re-applied on later Livewire update requests: user 1 (owner of
post 1) sees the protected content, and replaying that update request as user 2 must not return it; the
`_on_page_components` variant checks the same for a full-page component with implicit route binding (test bodies, the
`/with-authorization/{post}/...` routes and `PostPolicy` in the same file).

**Pre-existing gap (found by the mutation check, 2026-12-10):** the final `assertDontSee('Protected Content')` cannot
fail. The replayed request is the `toggleProtected` call, whose successful response renders "Still Secure Content",
never "Protected Content". With `mutation-skip-authorize.patch` (persistent `Authorize` middleware no longer
re-applied) user 2's replay gets a normal component response instead of the 403 page, and both tests still pass
(response bodies dumped: 403 "Forbidden" page vs `{"components":[...]}`). Adding `->assertSee('Forbidden')` after it
passes as is and fails under the mutation (2/2 `Did not see expected text [Forbidden]`). User decision (2026-12-11): add `->assertSee('Forbidden')` to both tests in the same fix.

## Mechanism
`Post` (`BrowserTest.php`, `use Sushi`, `$rows` = 2 posts) keeps its rows in a SQLite cache file,
`vendor/orchestra/testbench-dusk/laravel/storage/framework/cache/sushi-livewire-mechanisms-persistent-middleware-post.sqlite`,
which Sushi reuses while it is newer than the model file, so it outlives the PHPUnit process.
`test_child_component_does_not_404_after_parent_deletes_route_bound_model` and its modelable twin re-seed posts 1 and 2
themselves, then delete post 1 through the browser (`PageComponentWith*Child::delete`). Any later process (or a test
run after them) gets a 404 on `/with-authorization/1/...`, so "Protected Content" never shows.

CI: the Browser shard step is `phpunit <files> || phpunit <files> --order-by=defects --stop-on-failure`
(`.github/workflows/test-prs.yml:207`). In file order the two tests run before the deleting ones, so they pass in
pass 1; they fail only in the retry pass, after another flaky test failed pass 1. Fingerprint, 8/8 readable logs (5
expired): pass 1 has no PersistentMiddleware failure, pass 2 has both (e.g. job 148434116719: pass 1 failed
`SupportWireLoading\BrowserTest::test_an_island_can_show_targeted_loading`; pass 2 passed it, then errored on both).
So the 2026-12-04 repo note ("retry-order artefact, not a candidate") and the shared-state reading are the same fact:
these failures turn every recovered flake of a shard holding this file into a red job.

## Deterministic repro
Local Dusk (2026-12-10): PHP 8.4 in the `sf-php84` image (`php84.sh` options; `composer.phar` from the `composer:2`
image since the host composer is a Debian script; `--ignore-platform-req=ext-zip`), `dist/` built in `node:22`
(`npm ci && npm run build`), Chrome 159 and chromedriver 159.0.8154.59 on the host on port 9515 (the container's
`--network host` reaches it; a copy at `vendor/laravel/dusk/bin/chromedriver-linux` keeps Dusk's start-up quiet).

    vendor/bin/phpunit src/Mechanisms/PersistentMiddleware/BrowserTest.php            # 8/8 pass, cache left with post 2 only
    vendor/bin/phpunit src/Mechanisms/PersistentMiddleware/BrowserTest.php --filter test_that_authorization_middleware_is_re_applied

Before the fix: the second command, 2/2 errors with the CI message; `--order-by=reverse` on the class also fails both
with it. After `fix.patch`: full class twice then the filter, 8/8 + 2/2 twice; the posts table emptied by hand
(injected leftover state) then the filter, 2/2; `--order-by=reverse`, 8/8.

## Fix and verification
`fix.patch` (fork branch `fix-persistent-mw-shared-post`, f7bfcb14, on 4.x 502483cd): `setUp()` truncates and
re-inserts posts 1 and 2 (the seeding the two deleting tests did themselves, moved there; same approach as upstream
#10824, which its author closed on 2026-12-08 with 20 other PRs of theirs, no review), and both authorization tests
gain `->assertSee('Forbidden')` on the replayed request (user decision, see Intent). Test-only; no assertion removed
or weakened.

Verification 2026-12-11 (local Dusk as above): leftover state (posts table emptied by hand) then the filter, 2/2; full
class then the filter, 8/8 + 2/2; full class twice more and `--order-by=reverse`, 8/8 each. Mutation
(`mutation-skip-authorize.patch`): 2/2 fail with `Did not see expected text [Forbidden] within element [body]`. One
earlier full run errored in its first two tests only while chromedriver was still starting (log not kept).

## Links
- Upstream: #10824 (same fix, closed by its author), #10330 (earlier flaky fix of this test, merged)
- PR: not opened
