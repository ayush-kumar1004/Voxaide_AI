import { auth } from "@/firebase";

const local = ["localhost", "127.0.0.1"].includes(location.hostname);
export const apiBaseUrl = (import.meta.env.VITE_API_URL ||
  (local ? "http://localhost:5000" : "https://voxaide-ai.onrender.com")).replace(/\/$/, "");

const pause = (ms: number) => new Promise<void>(resolve => window.setTimeout(resolve, ms));
let startingBackend: Promise<void> | undefined;
let backendReadyAt = -Infinity;

export function startBackend(): Promise<void> {
  if (startingBackend) return startingBackend;
  if (performance.now() - backendReadyAt < 10_000) return Promise.resolve();
  startingBackend = (async () => {
    const deadline = performance.now() + 85_000;
    let delay = 1_000;
    while (performance.now() < deadline) {
      try {
        const response = await fetch(apiBaseUrl + "/ready", {
          credentials: "omit", cache: "no-store", redirect: "error",
          signal: AbortSignal.timeout(Math.min(10_000, Math.ceil(deadline - performance.now()))),
        });
        if (response.ok && (await response.json()).status === "ready") {
          backendReadyAt = performance.now();
          return;
        }
      } catch {
        // A sleeping Render instance can return a loading page or fail CORS until Flask is ready.
      }
      await pause(Math.min(delay, Math.max(0, deadline - performance.now())));
      delay = Math.min(delay * 2, 4_000);
    }
    throw new Error("Voxaide is taking longer than expected to start.");
  })().finally(() => { startingBackend = undefined; });
  return startingBackend;
}

export async function apiFetch(url: string, options: RequestInit = {}) {
  const target = new URL(url);
  if (target.origin !== new URL(apiBaseUrl).origin ||
      (target.protocol !== "https:" && !["localhost", "127.0.0.1"].includes(target.hostname))) {
    throw new Error("Invalid API origin");
  }
  const user = auth.currentUser;
  if (!user) throw new Error("Sign in required");
  const headers = new Headers(options.headers);
  headers.set("Authorization", "Bearer " + await user.getIdToken());
  return fetch(target, { ...options, headers, redirect: "error" });
}

export async function resolveWorkspace(): Promise<string> {
  const user = auth.currentUser;
  if (!user) throw new Error("Sign in required");
  await startBackend();
  if (auth.currentUser !== user) throw new Error("Sign-in changed");
  const url = apiBaseUrl + "/api/companies/workspace";
  let response = await apiFetch(url, { method: "POST" });
  // The server assigns each user a deterministic workspace ID, so startup can be retried.
  for (const delay of [1000, 2500]) {
    if (![502, 503, 504].includes(response.status)) break;
    await new Promise(resolve => window.setTimeout(resolve, delay));
    if (auth.currentUser !== user) throw new Error("Sign-in changed");
    response = await apiFetch(url, { method: "POST" });
  }
  if (!response.ok) throw new Error("Workspace unavailable");
  const { company_id } = await response.json();
  if (typeof company_id !== "string" || !/^[a-zA-Z0-9_-]+$/.test(company_id))
    throw new Error("Invalid workspace");
  return company_id;
}
