import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  retries: 0,
  use: {
    baseURL: process.env.WEB_URL || "http://127.0.0.1:3000",
    channel: process.env.PW_CHANNEL || "chrome",
    viewport: { width: 390, height: 844 },
    headless: true,
  },
});
