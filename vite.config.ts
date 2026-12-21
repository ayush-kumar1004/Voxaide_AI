import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react-swc";
import path from "path";
import { componentTagger } from "lovable-tagger";

// https://vitejs.dev/config/
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "VITE_");
  if (mode === "staging" && (!env.VITE_FIREBASE_CONFIG || !env.VITE_API_URL)) {
    throw new Error("Provide a staging Firebase web config and API origin");
  }
  if (env.VITE_FIREBASE_CONFIG) {
    const config = JSON.parse(env.VITE_FIREBASE_CONFIG);
    if (!config.projectId || !config.authDomain || !config.apiKey || !config.appId ||
        config.private_key || (mode === "staging" && config.projectId === "voxaide")) {
      throw new Error("Invalid Firebase web configuration for this environment");
    }
  }
  if (env.VITE_API_URL && mode !== "development") {
    const api = new URL(env.VITE_API_URL);
    if (api.protocol !== "https:" || api.origin !== env.VITE_API_URL.replace(/\/$/, "") ||
        (mode === "staging" && api.hostname === "voxaide-ai.onrender.com")) {
      throw new Error("Expected an HTTPS API origin for this environment");
    }
  }
  return {
    server: {
      host: "::",
      port: 8080,
    },
    plugins: [
      react(),
      mode === 'development' &&
      componentTagger(),
    ].filter(Boolean),
    build: {
      rollupOptions: {
        output: {
          manualChunks(id) {
            if (id.includes("/node_modules/@firebase/auth/")) return "firebase-auth";
          },
        },
      },
    },
    resolve: {
      alias: {
        "@": path.resolve(__dirname, "./src"),
      },
    },
  };
});
