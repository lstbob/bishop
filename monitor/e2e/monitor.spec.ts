import { expect, test } from '@playwright/test';

test('page shows Cloud, Local and GitHub sections and the watcher bar', async ({ page }) => {
  await page.goto('/');
  await expect(page).toHaveTitle('bishop-monitor');
  await expect(page.getByRole('heading', { name: 'Local', exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Cloud', exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'GitHub', exact: true })).toBeVisible();
  await expect(page.getByTestId('watcher-bar')).toBeVisible();
});

test('usage area and a gate button are visible', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByTestId('usage')).toBeVisible();
  const button = page.getByRole('button', { name: /^(Pause bishop|Approve and continue)$/ });
  await expect(button).toBeVisible();
});

test('a POST to /api/pause is rejected in read-only mode', async ({ page }) => {
  await page.goto('/');
  const status = await page.evaluate(async () => {
    const r = await fetch('/api/pause', { method: 'POST', headers: { 'X-Bishop-Monitor': '1' } });
    return r.status;
  });
  expect(status).toBe(403);
});

test('a POST to /api/cloud/start is rejected in read-only mode', async ({ page }) => {
  await page.goto('/');
  const status = await page.evaluate(async () => {
    const r = await fetch('/api/cloud/start', { method: 'POST', headers: { 'X-Bishop-Monitor': '1' } });
    return r.status;
  });
  expect(status).toBe(403);
});

test('a POST to /api/runs/resume is rejected in read-only mode', async ({ page }) => {
  await page.goto('/');
  const status = await page.evaluate(async () => {
    const r = await fetch('/api/runs/resume', {
      method: 'POST',
      headers: { 'X-Bishop-Monitor': '1', 'Content-Type': 'application/json' },
      body: JSON.stringify({ ref: 'o/r#1' }),
    });
    return r.status;
  });
  expect(status).toBe(403);
});

test('page shows the open pull requests heading', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('heading', { name: /^Open pull requests/ })).toBeVisible({ timeout: 30_000 });
});
