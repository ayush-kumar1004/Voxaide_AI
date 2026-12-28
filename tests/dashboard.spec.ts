import { expect, test } from "@playwright/test";

test("dashboard navigation fits phone, tablet and desktop", async ({page}) => {
  const errors: string[] = [];
  const cancellations: unknown[] = [];
  const companyId = "cmp_1234567890abcdef1234567890abcdef";
  let workspaceAttempts = 0;
  let readinessAttempts = 0;
  const version = "2026-12-20T00:00:00+00:00";
  page.on("pageerror", err => errors.push(err.message));
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.origin !== "http://127.0.0.1:15173") return route.abort();
    if (url.pathname === "/src/firebase.ts") return route.fulfill({
      contentType:"application/javascript", body:`
        const user = {uid:'fixture', displayName:'Test Owner', email:'test@example.com', getIdToken:async ()=>'fixture'};
        const observe = cb => { cb(user); return () => {}; };
        export const auth = {currentUser:user, onIdTokenChanged:observe, onAuthStateChanged:observe};
        export const app = {}, db = {}, googleProvider = {}, githubProvider = {};
      `
    });
    if (url.pathname === "/ready") {
      expect(route.request().headers().authorization).toBeUndefined();
      readinessAttempts++;
      return readinessAttempts === 1
        ? route.fulfill({contentType: "text/html", body: "<h1>Starting service</h1>"})
        : route.fulfill({json:{status:"ready"}});
    }
    if (!url.pathname.startsWith("/api/")) return route.continue();
    if (url.pathname.endsWith("/workspace")) {
      expect(readinessAttempts).toBeGreaterThan(1);
      workspaceAttempts++;
      return workspaceAttempts === 1
        ? route.fulfill({status: 502})
        : route.fulfill({json: {company_id: companyId}});
    }
    if (url.pathname.endsWith("/quota")) {
      return route.fulfill({json: {plan_name: "Starter", quotas: {agents_used: 1, max_agents: 1}}});
    }
    if (url.pathname.endsWith("/appointments/apt_demo/cancel")) {
      cancellations.push(route.request().postDataJSON().expected_version);
      return route.fulfill({json:{}});
    }
    if (url.pathname.endsWith("/appointments")) return route.fulfill({json:{appointments:[{
      id:"apt_demo", customer_name:"Demo Patient", customer_phone:"+15550123456",
      start_time:"2099-01-05T06:30:00Z", timezone:"Asia/Kolkata", updated_at:version,
      service:"Dental exam", status:cancellations.length ? "cancelled" : "scheduled",
    }]}});
    return route.fulfill({json: {company_id:companyId, plan_name:"Starter", agents:[],
      appointments:[], conversations:[], documents:[], phone_numbers:[], call_logs:[]}});
  });
  await page.goto("/dashboard");
  const tabs = page.getByRole("tab");
  await expect(tabs).toHaveCount(8);
  expect(workspaceAttempts).toBe(2);
  await page.getByRole("tab", {name:"Agents", exact:true}).click();
  await page.getByPlaceholder("e.g. Maya - Inbound Sales").fill("Extra agent");
  await expect(page.getByText("Your Starter plan allows 1 agent. You’ve reached that limit.")).toBeVisible();
  await expect(page.getByRole("button", {name:"Deploy Agent to Workspace"})).toBeDisabled();
  const issues: string[] = [];
  for (const width of [320, 390, 768, 1024, 1440]) {
    await page.setViewportSize({width, height:844});
    for (const tab of await tabs.all()) {
      await tab.click();
      await expect(tab).toHaveAttribute("aria-selected", "true");
      if ((await tab.innerText()).trim() === "Appointments") {
        await expect(page.getByText(/12:00.*Asia\/Kolkata/i)).toBeVisible();
        if (width === 320) {
          page.once("dialog", dialog => dialog.dismiss());
          await page.getByRole("button",{name:"Cancel", exact:true}).click();
          expect(cancellations).toEqual([]);
        }
      }
      const result = await page.evaluate(() => {
        const over = document.documentElement.scrollWidth - innerWidth;
        const clipped = Array.from(document.querySelectorAll('[role="tab"]'))
          .filter(t => t.scrollWidth > t.clientWidth + 1 || t.clientHeight < 40).map(t => t.textContent);
        const wide = Array.from(document.querySelectorAll('main *, [role="tabpanel"] *, h1, button'))
          .filter(t => t.getBoundingClientRect().right > innerWidth + 2 && !t.closest('.overflow-x-auto'))
          .slice(0,3).map(t=>t.tagName+"."+String(t.className).slice(0,36));
        return {over, clipped, wide};
      });
      if (result.over > 1 || result.clipped.length) issues.push(width+" "+await tab.innerText()+" "+JSON.stringify(result));
    }
  }
  await page.getByRole("tab", {name:"Appointments"}).click();
  page.once("dialog", dialog => dialog.accept());
  await page.getByRole("button",{name:"Cancel", exact:true}).click();
  await expect(page.getByText("cancelled", {exact:true})).toBeVisible();
  expect(cancellations).toEqual([version]);
  expect(errors).toEqual([]);
  expect(issues).toEqual([]);
});
