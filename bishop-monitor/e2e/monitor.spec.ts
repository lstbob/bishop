import { expect, test } from '@playwright/test';

test('page shows Local and GitHub sections and the watcher bar', async ({ page }) => {
  await page.goto('/');
  await expect(page).toHaveTitle('bishop-monitor');
  await expect(page.getByRole('heading', { name: 'Local', exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'GitHub', exact: true })).toBeVisible();
  await expect(page.getByTestId('watcher-bar')).toBeVisible();
});
