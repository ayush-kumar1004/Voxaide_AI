import { expect, test } from "@playwright/test";

test("type, record real browser audio, restore, follow up and reset", async ({ page }) => {
  const id = "conv_1234567890";
  const turns: Record<string, unknown>[] = [];
  const requests: (string | null)[] = [];
  let closed = false;
  let wave = false;
  await page.route("**/*", async route => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.origin !== "http://127.0.0.1:15173") return route.abort();
    if (url.pathname === "/src/firebase.ts") {
      return route.fulfill({ contentType: "application/javascript", body: `
        const user = {uid:'fixture', email:'test@example.com', getIdToken: async () => 'fixture'};
        const observe = cb => { cb(user); return () => {}; };
        export const auth = {currentUser:user, onIdTokenChanged:observe, onAuthStateChanged:observe};
        export const app = {}, db = {}, googleProvider = {}, githubProvider = {};
      ` });
    }
    if (!url.pathname.startsWith("/api/")) return route.continue();
    expect(req.headers().authorization).toBe("Bearer fixture");
    if (url.pathname.endsWith("/workspace")) return route.fulfill({json:{company_id:"demo_company"}});
    if (url.pathname.endsWith("/conversations/" + id)) {
      if (req.method() === "DELETE") closed = true;
      return route.fulfill({json:{messages:turns}});
    }
    expect(url.pathname).toBe("/api/agent/companies/demo_company/agent/chat");
    const voice = req.headers()["content-type"].includes("multipart");
    let message: string;
    if (voice) {
      const raw = req.postDataBuffer()!;
      const offset = raw.indexOf("RIFF");
      wave = offset >= 0 && raw.toString("ascii", offset + 8, offset + 12) === "WAVE"
        && raw.readUInt32LE(offset + 24) === 16000 && raw.readUInt32LE(offset + 40) > 0;
      requests.push(raw.includes(id) ? id : null);
      message = "What about its warranty?";
    } else {
      const data = req.postDataJSON();
      if (data.decision) {
        expect(data.action_id).toBe("fixture-proposal");
        expect(data.decision).toBe("confirm");
        expect(data.conversation_id).toBe(id);
        return route.fulfill({json:{conversation_id:id, user_message:"Confirm", response:"Booking confirmed."}});
      }
      requests.push(data.conversation_id);
      message = data.message;
    }
    const channel = voice ? "web_voice" : "web_text";
    const answer = "Answer " + requests.length;
    const sources = [{document_name:"handbook.txt"}];
    const timestamp = new Date().toISOString();
    turns.push({id:"u"+requests.length, timestamp, role:"user", channel, content:message},
               {id:"a"+requests.length, timestamp, role:"assistant", channel, content:answer, sources});
    return route.fulfill({json:{action_id:requests.length===3 ? "fixture-proposal" : null, conversation_id:id, user_message:message, response:answer, sources}});
  });

  await page.goto("/customer-chat");
  const input = page.getByPlaceholder("Type a question", {exact:false});
  await input.fill("Orbit headphones");
  await input.press("Enter");
  await expect(page.getByText("Answer 1")).toBeVisible();
  await page.getByText("Retrieved documents (1)").click();
  await expect(page.getByText("handbook.txt")).toBeVisible();
  await page.getByRole("button", {name:"Speak Query"}).click();
  const stop = page.getByRole("button", {name:"Stop Recording"});
  await expect(stop).toBeVisible();
  await expect(input).toBeDisabled();
  await page.waitForTimeout(900); // capture enough Opus frames to decode
  await stop.click();
  await expect(page.getByText("What about its warranty?")).toBeVisible();
  expect(wave).toBe(true);
  await page.reload();
  await expect(page.getByText("Voice transcript")).toBeVisible();
  await expect(page.getByText("Answer 2")).toBeVisible();
  await input.fill("Does that include parts?");
  await input.press("Enter");
  await expect(page.getByText("Answer 3")).toBeVisible();
  await page.getByRole("button", {name:"Confirm appointment change"}).click();
  await expect(page.getByText("Booking confirmed.")).toBeVisible();
  await expect(page.getByRole("button", {name:"Decline"})).toHaveCount(0);
  await page.getByTitle("Reset Conversation").click();
  await expect(page.getByText("Answer 1")).toHaveCount(0);
  expect(closed).toBe(true);
  await input.fill("New conversation");
  await input.press("Enter");
  await expect(page.getByText("Answer 4")).toBeVisible();
  expect(requests).toEqual([null, id, id, null]);
});

test("dashboard exact lookup and explicit outbound approval with intercepted requests", async ({page}) => {
  const calls: Record<string, unknown>[] = [];
  const lookup: Record<string, string>[] = [];
  await page.route("**/*", async route => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin !== "http://127.0.0.1:15173") return route.abort();
    const path = url.pathname;
    if (path === "/src/firebase.ts") return route.fulfill({contentType:"application/javascript", body: `
      const currentUser = {uid:'fixture', email:'test@example.com', getIdToken:async ()=>'fixture'};
      const observe = cb => { cb(currentUser); return () => {}; };
      export const auth = {currentUser, onIdTokenChanged:observe, onAuthStateChanged:observe};
      export const app = {}, db = {}, googleProvider = {}, githubProvider = {};
    `});
    if (!path.startsWith("/api/")) return route.continue();
    if (path.endsWith("/workspace")) return route.fulfill({json:{company_id:"demo_company"}});
    if (path.endsWith("/phone-numbers")) return route.fulfill({json:{
      phone_numbers:[{id:"line", phone_number:"+15550000001", label:"Support", provider:"twilio"}],
      outbound_destinations:["+15550000002"],
    }});
    if (path.endsWith("/connectors/postgres")) return route.fulfill({json:{
      connected:true, connector:{allowed_tables:["orders"], schemas:{orders:["reference","status"]}},
    }});
    if (path.endsWith("/postgres/query")) {
      lookup.push(request.postDataJSON());
      return route.fulfill({json:{data:[{reference:"REF123",status:"shipped"}]}});
    }
    if (path.endsWith("/telephony/outbound")) {
      calls.push(request.postDataJSON());
      return route.fulfill({status:201,json:{call_sid:"CAfixture"}});
    }
    return route.fulfill({status:404,json:{}});
  });
  await page.goto("/dashboard");
  await page.getByRole("tab",{name:"Database"}).click();
  await page.getByLabel("Exact value").fill("REF123");
  await page.getByRole("button",{name:"Look up record"}).click();
  await expect(page.getByText("shipped",{exact:true})).toBeVisible();
  expect(lookup).toEqual([{view:"orders", column:"reference", value:"REF123"}]);
  await page.getByRole("tab",{name:"Phone & Voice"}).click();
  await page.getByLabel("Approved destination").selectOption("+15550000002");
  page.once("dialog", dialog => dialog.dismiss());
  await page.getByRole("button",{name:"Place call",exact:true}).click();
  expect(calls).toHaveLength(0);
  page.once("dialog", dialog => dialog.accept());
  await page.getByRole("button",{name:"Place call",exact:true}).click();
  await expect(page.getByText("Call submitted to Twilio.")).toBeVisible();
  expect(calls).toEqual([{from:"+15550000001",to:"+15550000002",confirmed:true,request_id:expect.stringMatching(/^[a-f0-9]{32}$/)}]);
});
