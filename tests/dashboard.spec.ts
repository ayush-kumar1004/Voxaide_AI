import { expect, test } from "@playwright/test";

test("signup opens the dashboard and sign-in returns to the requested agent", async ({page}) => {
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.origin !== "http://127.0.0.1:15173") return route.abort();
    const javascript = (body: string) => route.fulfill({contentType:"application/javascript", body});
    if (url.pathname === "/src/firebase.ts") return javascript(`
      const user = {uid:"fixture", email:"owner@example.com", getIdToken:async () => "fixture"};
      export const auth = {
        currentUser:null,
        onIdTokenChanged(cb) { cb(this.currentUser); return () => {}; },
        onAuthStateChanged(cb) { cb(this.currentUser); return () => {}; },
        complete() { this.currentUser = user; return {user}; }
      };
      export const app = {auth}, db = {}, googleProvider = {}, githubProvider = {};
    `);
    if (url.pathname.endsWith("/firebase_auth.js")) return javascript(`
      import { auth } from "/src/firebase.ts";
      export const getAuth = () => auth;
      export const createUserWithEmailAndPassword = client => client.complete();
      export const signInWithEmailAndPassword = client => client.complete();
      export const signInWithPopup = client => client.complete();
      export const sendPasswordResetEmail = async () => {};
    `);
    if (url.pathname.endsWith("/firebase_firestore.js")) return javascript(`
      export const getFirestore = () => ({});
      export const doc = () => ({});
      export const setDoc = async () => {};
    `);
    if (url.pathname === "/ready") return route.fulfill({json:{status:"ready"}});
    if (url.pathname.endsWith("/workspace")) return route.fulfill({json:{company_id:"demo_company"}});
    if (url.pathname.endsWith("/profile")) return route.fulfill({json:{agent_name:"Sales desk", greeting:"Welcome to sales."}});
    if (url.pathname.startsWith("/api/")) return route.fulfill({json:{}});
    return route.continue();
  });

  await page.setViewportSize({width:390,height:844});
  await page.goto("/");
  await page.getByRole("link", {name:"Create your workspace",exact:true}).click();
  for (const [field, value] of Object.entries({
    firstName:"Demo", lastName:"Owner", company:"Demo Clinic", email:"owner@example.com",
    password:"Example!123", confirmPassword:"Example!123",
  })) await page.locator("#" + field).fill(value);
  await page.locator("#acceptTerms").check();
  await page.locator("button[type=submit]").click();
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(page.getByRole("heading", {name:"Get your agent ready"})).toBeVisible();

  await page.goto("/customer-chat?agent=agent_sales");
  await expect(page).toHaveURL(/\/login$/);
  await page.locator("#email").fill("owner@example.com");
  await page.locator("#password").fill("Example!123");
  await page.locator("button[type=submit]").click();
  await expect(page).toHaveURL(/\/customer-chat\?agent=agent_sales$/);
  await expect(page.getByRole("heading", {name:"Test Sales desk"})).toBeVisible();
});

test("dashboard navigation fits phone, tablet and desktop", async ({page}) => {
  const errors: string[] = [];
  const cancellations: unknown[] = [];
  const companyId = "cmp_1234567890abcdef1234567890abcdef";
  let workspaceAttempts = 0;
  let readinessAttempts = 0;
  let agent = {agent_id: "default_agent", agent_name: "Demo support", greeting: "Hello from Demo.", speech_rate: 1};
  let uploaded = false;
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
    if (url.pathname.endsWith("/agents/default_agent") && route.request().method() === "PUT") {
      const settings = route.request().postDataJSON();
      expect(settings).toMatchObject({greeting: "Welcome to Demo support.", speech_rate: 1.25, personality: "Friendly"});
      agent = {...agent, ...settings};
      return route.fulfill({json: {success:true, agent}});
    }
    if (url.pathname.endsWith("/agents")) return route.fulfill({json: {agents:[agent]}});
    if (url.pathname.endsWith("/knowledge/upload")) {
      expect(route.request().postDataBuffer()?.includes("clinic-hours.txt")).toBe(true);
      uploaded = true;
      return route.fulfill({status:201,json:{}});
    }
    if (url.pathname.endsWith("/knowledge/documents")) return route.fulfill({json:{documents: uploaded ? [{
      id:"doc_hours", filename:"clinic-hours.txt", file_type:"txt", chunk_count:1, status:"indexed", uploaded_at:version,
    }] : []}});
    if (url.pathname.endsWith("/profile")) {
      expect(url.searchParams.get("agent_id")).toBe(agent.agent_id);
      return route.fulfill({json: agent});
    }
    if (url.pathname.endsWith("/agent/chat")) {
      expect(route.request().postDataJSON()).toMatchObject({agent_id: agent.agent_id, message:"What are your opening hours?"});
      return route.fulfill({json:{conversation_id:"conv_1234567890", response:"We open at 10 AM.", user_message:"What are your opening hours?"}});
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
  await expect(page.getByRole("heading", {name:"Get your agent ready"})).toBeVisible();
  await page.getByRole("button", {name:"Add documents"}).click();
  await expect(page.getByRole("tab", {name:"Knowledge"})).toHaveAttribute("aria-selected", "true");
  const chooser = page.waitForEvent("filechooser");
  await page.getByRole("button", {name:"Upload document"}).click();
  await (await chooser).setFiles({name:"clinic-hours.txt", mimeType:"text/plain", buffer:Buffer.from("We open at 10 AM.")});
  await expect(page.getByText("clinic-hours.txt", {exact:true})).toBeVisible();
  await expect(page.getByRole("link", {name:"Ask your agent about these documents"})).toHaveAttribute("href", "/customer-chat?agent=default_agent");
  await page.goBack();
  await expect(page.getByRole("tab", {name:"Overview"})).toHaveAttribute("aria-selected", "true");
  await page.getByRole("tab", {name:"Agents", exact:true}).click();
  await page.getByPlaceholder("e.g. Maya - Inbound Sales").fill("Extra agent");
  await expect(page.getByText("Your Starter plan allows 1 agent. You’ve reached that limit.")).toBeVisible();
  await expect(page.getByRole("button", {name:"Deploy Agent to Workspace"})).toBeDisabled();
  await page.getByRole("button", {name:"Customize"}).click();
  await expect(page.getByLabel("Opening greeting")).toHaveValue("Hello from Demo.");
  await page.getByLabel("Opening greeting").fill("Welcome to Demo support.");
  await page.getByLabel("Tone", {exact:true}).fill("Friendly");
  await page.getByRole("slider", {name:/Speaking speed/}).fill("1.25");
  await page.getByRole("button", {name:"Save agent settings"}).click();
  await expect(page.getByText('"Welcome to Demo support."')).toBeVisible();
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
  await page.setViewportSize({width:320,height:750});
  await page.getByRole("tab", {name:"Agents",exact:true}).click();
  await page.getByRole("link", {name:"Test agent Demo support"}).click();
  await expect(page).toHaveURL(/\/customer-chat\?agent=default_agent$/);
  await expect(page.getByRole("heading", {name:"Test Demo support"})).toBeVisible();
  await page.getByRole("button", {name:"What are your opening hours?"}).click();
  await expect(page.getByRole("textbox", {name:"Your question"})).toHaveValue("What are your opening hours?");
  await page.getByRole("button", {name:"Send",exact:true}).click();
  await expect(page.getByText("We open at 10 AM.")).toBeVisible();
  await expect(page.getByRole("link", {name:"Back to dashboard"})).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
  expect(cancellations).toEqual([version]);
  expect(errors).toEqual([]);
  expect(issues).toEqual([]);
});
