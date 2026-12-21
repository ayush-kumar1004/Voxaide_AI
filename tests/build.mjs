import assert from "node:assert/strict";
import { chromium } from "playwright";
import { preview } from "vite";

const server = await preview({
  build: { outDir: process.env.BUILD_SMOKE_DIR || "dist" },
  preview: { host: "127.0.0.1", port: 15174, strictPort: true },
});
const origin = "http://127.0.0.1:15174";
try {
  const browser = await chromium.launch({ executablePath: process.env.CHAT_TEST_CHROMIUM });
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    await page.route("**/*", route => new URL(route.request().url()).origin === origin
      ? route.continue() : route.abort());
    for (const path of ["/", "/login", "/signup", "/dashboard"]) {
      await page.goto(origin + path);
      await page.locator("h1, h2").first().waitFor({ timeout: 10000 });
      if (path === "/dashboard") await page.waitForURL("**/login*", { timeout: 10000 });
      assert.deepEqual(errors, []);
    }
    console.log("Production routes and anonymous dashboard redirect passed");
  } finally {
    await browser.close();
  }
} finally {
  server.httpServer.close();
}
