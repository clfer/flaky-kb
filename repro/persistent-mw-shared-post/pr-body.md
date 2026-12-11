`test_that_authorization_middleware_is_re_applied` and `test_that_authorization_middleware_is_re_applied_on_page_components` fail together with `Waited 5 seconds for text [Protected Content].` (150 failures over 57 runs since September, on `4.x`, `main` and PR branches).

### Why it fails

`Post` uses Sushi, which keeps its rows in a SQLite cache file (`storage/framework/cache/sushi-…-post.sqlite`) that outlives the PHPUnit process. The two `*_child_component_does_not_404_after_parent_deletes_route_bound_model` tests delete post 1 through the browser. Any later run then gets a 404 on `/with-authorization/1/...`.

In CI this happens on the browser shard's retry: `phpunit <files> || phpunit <files> --order-by=defects --stop-on-failure`. In file order the two tests pass the first run, but when another flaky test fails that run, the retry finds post 1 gone and fails on these two instead. So a retry that would have turned the job green still leaves it red. In every log still available, these tests fail only in the second pass (e.g. job 148434116719 on `main`, 2026-12-09: pass 1 failed `SupportWireLoading\BrowserTest::test_an_island_can_show_targeted_loading`, which passed on the retry).

Locally, running the class, then `--filter test_that_authorization_middleware_is_re_applied` fails both tests with the CI message every time (as does `--order-by=reverse`).

### The fix (test-only)

1. Reset posts 1 and 2 in `setUp()` instead of in the two deleting tests, so no test depends on the order or on an earlier run.
2. Add `->assertSee('Forbidden')` after replaying the request as user 2. The existing `assertDontSee('Protected Content')` could not fail: the replayed request is the `toggleProtected` call, whose response renders "Still Secure Content" even when the authorization middleware is not re-applied. With `Authorize` taken out of the persistent middleware, both tests used to pass; now they fail on `[Forbidden]`.

```php
public function setUp(): void
{
    parent::setUp();

    Post::truncate();
    Post::insert([
        ['id' => 1, 'title' => 'First', 'user_id' => 1],
        ['id' => 2, 'title' => 'Second', 'user_id' => 2],
    ]);
}
```

No assertion is removed or weakened.

1️⃣ Fixes a flaky test that keeps browser shards red after a successful retry. The `setUp()` reset is the approach of #10824, which its author closed without review.
2️⃣ Branch `fix-persistent-mw-shared-post`.
3️⃣ One change: these two tests.
4️⃣ The fix is the tests; the class passes 8/8 in normal and reverse order and after a previous run, and `src/Mechanisms/PersistentMiddleware` passes.
5️⃣ See above.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
