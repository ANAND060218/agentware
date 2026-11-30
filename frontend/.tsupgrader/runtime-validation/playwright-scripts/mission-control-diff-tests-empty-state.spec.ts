import { test, expect } from '@playwright/test';

test.use({ channel: 'msedge' });

test('mission-control-diff-tests-empty-state', async ({ page }) => {
  await page.route("**/*", async route => {
    const requestUrl = new URL(route.request().url());
    if (requestUrl.origin === "http://127.0.0.1:5173") {
      await route.continue();
    } else {
      await route.abort("blockedbyclient");
    }
  });
  await page.goto('http://127.0.0.1:5173');
  await page.getByRole('button', { name: 'Diff & Tests' }).click();
  await expect(page.getByText('No code patch recorded for this run.')).toBeVisible();
});
