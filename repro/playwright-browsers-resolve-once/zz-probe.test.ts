// Copy as src/Dropzone/assets/test/browser/zz-probe-a.test.ts and zz-probe-b.test.ts (two files: two workers).
// Without `page`, no browser is launched: the test fails only if the worker cannot load the config.
import { expect, test } from '@playwright/test';

test('probe', async () => {
    expect(1).toBe(1);
});
