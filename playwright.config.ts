import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./tests",
  testMatch: ["chat.spec.ts", "dashboard.spec.ts"],
  outputDir: "node_modules/.cache/voxaide-chat-tests",
  timeout: 100000,
  expect: { timeout: 15000 },
  webServer: {
    command: "npm run dev -- --host 127.0.0.1 --port 15173 --strictPort",
    url: "http://127.0.0.1:15173",
    env: { VITE_API_URL: "http://127.0.0.1:15173" },
  },
  use: {
    baseURL: "http://127.0.0.1:15173",
    permissions: ["microphone"],
    launchOptions: {
      executablePath: process.env.CHAT_TEST_CHROMIUM,
      args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
    },
  },
});
