import { expect, test } from "@playwright/test";

test("type, record real browser audio, restore, follow up and reset", async ({ page }) => {
  const id = "conv_1234567890";
  const turns: Record<string, unknown>[] = [];
  const requests: (string | null)[] = [];
  let closed = false;
  let wave = false;
  await page.routeWebSocket("**/voice/stream", ws => ws.close());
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
    if (url.pathname === "/ready") return route.fulfill({json:{status:"ready"}});
    if (!url.pathname.startsWith("/api/")) return route.continue();
    expect(req.headers().authorization).toBe("Bearer fixture");
    if (url.pathname.endsWith("/workspace")) return route.fulfill({json:{company_id:"demo_company"}});
    if (url.pathname.endsWith("/profile")) return route.fulfill({json:{greeting:"Welcome to Orbit support.", speech_rate:1.25}});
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
  await expect(page.getByText("Welcome to Orbit support.")).toBeVisible();
  const input = page.getByPlaceholder("Type a question", {exact:false});
  await input.fill("Orbit headphones");
  await input.press("Enter");
  await expect(page.getByText("Answer 1")).toBeVisible();
  await page.getByText("Retrieved documents (1)").click();
  await expect(page.getByText("handbook.txt")).toBeVisible();
  await page.getByRole("button", {name:"Use microphone"}).click();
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
  await expect(page.getByText("Welcome to Orbit support.")).toBeVisible();
  await expect(page.getByText("Answer 1")).toHaveCount(0);
  expect(closed).toBe(true);
  await input.fill("New conversation");
  await input.press("Enter");
  await expect(page.getByText("Answer 4")).toBeVisible();
  expect(requests).toEqual([null, id, id, null]);
});

test("dashboard exact lookup with intercepted requests", async ({page}) => {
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
    if (path === "/ready") return route.fulfill({json:{status:"ready"}});
    if (!path.startsWith("/api/")) return route.continue();
    if (path.endsWith("/workspace")) return route.fulfill({json:{company_id:"demo_company"}});
    if (path.endsWith("/connectors/postgres")) return route.fulfill({json:{
      connected:true, connector:{allowed_tables:["orders"], schemas:{orders:["reference","status"]}},
    }});
    if (path.endsWith("/postgres/query")) {
      lookup.push(request.postDataJSON());
      return route.fulfill({json:{data:[{reference:"REF123",status:"shipped"}]}});
    }
    return route.fulfill({status:404,json:{}});
  });
  await page.goto("/dashboard");
  await page.getByRole("tab",{name:"Database"}).click();
  await page.getByLabel("Exact value").fill("REF123");
  await page.getByRole("button",{name:"Look up record"}).click();
  await expect(page.getByText("shipped",{exact:true})).toBeVisible();
  expect(lookup).toEqual([{view:"orders", column:"reference", value:"REF123"}]);
});

test("streams microphone frames before stop and displays transcript before audio", async ({page}) => {
  let frames = 0;
  let postedAudio = false;
  await page.addInitScript(() => {
    Object.defineProperty(window.speechSynthesis, "speak", {
      value: (utterance: SpeechSynthesisUtterance) => {
        document.documentElement.dataset.spokenRate = String(utterance.rate);
      },
    });
  });
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.origin !== "http://127.0.0.1:15173") return route.abort();
    if (url.pathname === "/src/firebase.ts") return route.fulfill({
      contentType: "application/javascript",
      body: `
        const currentUser = {uid:"fixture", getIdToken:async()=>"fixture"};
        const listen = cb => { cb(currentUser); return () => {}; };
        export const auth = {currentUser, onIdTokenChanged:listen, onAuthStateChanged:listen};
        export const app={},db={},googleProvider={},githubProvider={};
      `,
    });
    if (url.pathname === "/ready") return route.fulfill({json:{status:"ready"}});
    if (url.pathname.endsWith("/workspace")) return route.fulfill({json:{company_id:"demo_company"}});
    if (url.pathname.endsWith("/profile")) {
      expect(url.searchParams.get("agent_id")).toBe("agent_voice");
      return route.fulfill({json:{agent_name:"Voice support", greeting:"Welcome to voice support.", speech_rate:0.85}});
    }
    if (url.pathname.endsWith("/agent/chat")) {
      postedAudio = true;
      return route.fulfill({status:500,json:{}});
    }
    return route.continue();
  });
  await page.routeWebSocket("**/voice/stream", ws => {
    ws.onMessage(data => {
      if (typeof data !== "string") {
        expect(data.length % 2).toBe(0);
        frames++;
        if (frames === 1) ws.send(JSON.stringify({type:"partial_transcript",text:"What is the X1"}));
      } else if (data === "end") {
        ws.send(JSON.stringify({type:"transcript",text:"What is the X1 warranty?"}));
        ws.send(JSON.stringify({type:"reply",response:"Six months.",user_message:"What is the X1 warranty?",
          conversation_id:"conv_1234567890",sources:[{document_name:"warranty.txt"}]}));
        ws.send(JSON.stringify({type:"audio",url:null}));
      } else {
        expect(JSON.parse(data)).toMatchObject({token:"fixture",rate:16000,agent_id:"agent_voice"});
        ws.send(JSON.stringify({type:"ready"}));
      }
    });
  });
  await page.goto("/customer-chat?agent=agent_voice");
  await expect(page.getByText("Welcome to voice support.")).toBeVisible();
  await page.getByRole("button",{name:"Use microphone",exact:true}).first().click();
  await expect.poll(() => frames).toBeGreaterThan(0);
  await expect(page.getByTestId("live-transcript")).toHaveText("What is the X1");
  await page.getByRole("button",{name:"Stop Recording"}).click();
  await expect(page.getByTestId("live-transcript")).toHaveCount(0);
  await expect(page.getByText("What is the X1 warranty?",{exact:true})).toBeVisible();
  await expect(page.getByText("Six months.",{exact:true})).toBeVisible();
  await expect.poll(async () => Number(await page.locator("html").getAttribute("data-spoken-rate"))).toBeCloseTo(0.85);
  expect(postedAudio).toBe(false);
});
