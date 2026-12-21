import { readFile, writeFile } from "node:fs/promises";
import { execFileSync } from "node:child_process";
import { build, loadEnv } from "vite";

const env = loadEnv("staging", process.cwd(), ["VITE_", "STAGING_"]);
const project = env.STAGING_PROJECT_ID;
if (!/^[a-z][a-z0-9-]{4,28}[a-z0-9]$/.test(project || "") || project === "voxaide") {
  throw new Error("Set STAGING_PROJECT_ID to a separate Firebase project");
}
const config = JSON.parse(env.VITE_FIREBASE_CONFIG || "{}");
if (config.projectId !== project || config.authDomain !== project + ".firebaseapp.com"
    || !config.apiKey || !config.appId || config.private_key) {
  throw new Error("Expected the staging Firebase web app configuration");
}
const api = new URL(env.VITE_API_URL);
if (api.origin !== env.VITE_API_URL || api.protocol !== "https:" || api.hostname === "voxaide-ai.onrender.com") {
  throw new Error("Expected a separate HTTPS staging API origin");
}
const origin = "https://" + project + ".web.app";
const deploy = process.argv.includes("--deploy");
async function probe(path, expected) {
  const response = await fetch(api.origin + path, {
    headers: { Origin: origin }, redirect: "error", signal: AbortSignal.timeout(90000),
  });
  if (response.status !== expected || response.headers.get("access-control-allow-origin") !== origin) {
    throw new Error("Unexpected status or CORS policy for " + path);
  }
  return response.json();
}
if (deploy) {
  const health = await probe("/health", 200);
  if (health.staging_project !== project) throw new Error("Backend project mismatch");
  if ((await probe("/ready", 200)).status !== "ready") throw new Error("Backend unavailable");
  await probe("/api/companies/fixture/appointments", 401);
}

const directory = ".staging/site";
await build({ mode: "staging", build: { outDir: directory, emptyOutDir: true } });
execFileSync(process.execPath, ["tests/build.mjs"], {
  stdio: "inherit", env: { ...process.env, BUILD_SMOKE_DIR: directory },
});
const firebase = JSON.parse(await readFile("firebase.json", "utf8"));
firebase.hosting.site = project;
firebase.hosting.public = directory;
const file = "firebase.staging.generated.json";
await writeFile(file, JSON.stringify(firebase, null, 2));
if (deploy) {
  const args = ["deploy", "--non-interactive", "--project", project, "--config", file,
    "--only", "firestore:rules,firestore:indexes,hosting"];
  const childEnv = { ...process.env };
  for (const name of ["GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_APPLICATION_CREDENTIALS_JSON",
    "FIREBASE_TOKEN", "FIRESTORE_EMULATOR_HOST"]) delete childEnv[name];
  execFileSync("firebase", args, { stdio: "inherit", env: childEnv, shell: process.platform === "win32" });
  const remote = await fetch(origin, { redirect: "error", cache: "no-store" });
  const local = await readFile(directory + "/index.html", "utf8");
  if (!remote.ok || (await remote.text()).trim() !== local.trim()) {
    throw new Error("Hosted index does not match the build. Check the rollout.");
  }
  console.log("Verified staging deployment", origin);
} else {
  console.log("Prepared staging files locally only for", project);
}
