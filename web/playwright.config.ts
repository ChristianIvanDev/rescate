import { defineConfig, devices } from '@playwright/test';

const sitio = process.env.RESCATE_SITIO;
const puerto = process.env.RESCATE_PUERTO ?? '4386';
export default defineConfig({
  testDir: 'pruebas',
  testMatch: '*.spec.ts',
  timeout: 60_000,
  expect: { timeout: 15_000 },
  fullyParallel: true,
  workers: 3,
  reporter: 'list',
  use: { baseURL: sitio ?? `http://127.0.0.1:${puerto}/` },
  webServer: sitio ? undefined : { command: `npx http-server dist -a 127.0.0.1 -p ${puerto} -c-1 -s`, url: `http://127.0.0.1:${puerto}/` },
  projects: [
    { name: 'chrome', use: { ...devices['Desktop Chrome'], channel: process.env.CI ? undefined : 'chrome' } },
    { name: 'firefox', use: devices['Desktop Firefox'] },
    { name: 'safari', use: devices['Desktop Safari'] },
    { name: 'iphone', use: devices['iPhone 15'] },
  ],
});
