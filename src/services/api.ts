import { auth } from "@/firebase";

const local = ["localhost", "127.0.0.1"].includes(location.hostname);
export const apiBaseUrl = (import.meta.env.VITE_API_URL ||
  (local ? "http://localhost:5000" : "https://voxaide-ai.onrender.com")).replace(/\/$/, "");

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
  const response = await apiFetch(apiBaseUrl + "/api/companies/workspace", { method: "POST" });
  if (!response.ok) throw new Error("Workspace unavailable");
  const { company_id } = await response.json();
  if (typeof company_id !== "string" || !/^[a-zA-Z0-9_-]+$/.test(company_id))
    throw new Error("Invalid workspace");
  return company_id;
}
