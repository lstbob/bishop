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

test('usage bar marks a reset window and shows the reading age', async ({ page }) => {
  const now = Math.floor(Date.now() / 1000);
  await page.route('**/api/local', async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    body.usage = {
      at: new Date(Date.now() - 2 * 3600 * 1000).toISOString(),
      windows: [
        { name: 'five_hour', utilization: 0.1, resets_at: now - 3600 },
        { name: 'seven_day', utilization: 0.42, resets_at: now + 3600 },
      ],
    };
    await route.fulfill({ response, json: body });
  });
  await page.goto('/');
  const reset = page.getByTestId('usage-window-reset');
  await expect(reset).toContainText('5-hour reset at');
  await expect(reset).not.toContainText('%');
  await expect(page.getByTestId('usage')).toContainText('7-day 42%');
  await expect(page.getByTestId('usage-age')).toContainText('read 2 h ago');
});

test('usage bar marks an old reading and offers a refresh button', async ({ page }) => {
  const now = Math.floor(Date.now() / 1000);
  await page.route('**/api/local', async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    body.usage = {
      at: new Date(Date.now() - 2 * 3600 * 1000).toISOString(),
      windows: [{ name: 'five_hour', utilization: 0.07, resets_at: now + 3600 }],
    };
    await route.fulfill({ response, json: body });
  });
  await page.goto('/');
  await expect(page.getByTestId('usage-age')).toContainText('(old)');
  await expect(page.getByTestId('usage-refresh')).toBeVisible();
});

test('refresh usage button posts with the monitor header', async ({ page }) => {
  let header: string | undefined;
  await page.route('**/api/usage/refresh', async (route) => {
    header = route.request().headers()['x-bishop-monitor'];
    await route.fulfill({ json: { ok: true, output: '' } });
  });
  await page.goto('/');
  const request = page.waitForRequest('**/api/usage/refresh');
  await page.getByTestId('usage-refresh').click();
  await request;
  expect(header).toBe('1');
});
