import { defineConfig, devices } from '@playwright/test';

export default defineConfig({
  testDir: './e2e',
  use: { baseURL: 'http://127.0.0.1:4312' },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: {
    command: 'npm start',
    url: 'http://127.0.0.1:4312',
    reuseExistingServer: false,
    timeout: 180000,
    env: { BISHOP_MONITOR_PORT: '4312', BISHOP_MONITOR_READONLY: '1' },
  },
});
