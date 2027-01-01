import { defineConfig } from "@playwright/test";

// tests/mac/fresh-install.sh runs this against the server a fresh install started, so there is no webServer: the
// installed Google Chrome with a new profile and the Mac's own GPU, in a window. No video: it needs Playwright's ffmpeg.
export default defineConfig({
  testDir: "fresh",
  outputDir: "test-results/fresh",
  timeout: 45 * 60_000, // the installs, a person signing in, and a real run
  workers: 1,
  reporter: "list",
  use: {
    channel: "chrome",
    headless: false,
    viewport: { width: 1280, height: 800 },
    trace: "retain-on-failure",
  },
});
