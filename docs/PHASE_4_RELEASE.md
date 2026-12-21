# Voxaide release checklist

**Decision on 21 December 2026 — staging candidate.** The working tree has not been deployed. Use separate staging identities and a dedicated Firebase project. The public Render endpoint answered after a cold-start timeout and returned 404 for /ready. The release candidate passed /ready locally.

## Evidence and gaps

| Surface | Result |
| --- | --- |
| Live Google services | Firebase Auth configuration and Firestore database metadata returned 200. The local production app completed a Firestore readiness read and rejected an unauthenticated appointments request with 401. No customer documents were inspected. |
| Live Gemini | Synthetic generation, document and query embeddings (3,072 values), selection of check_availability from six tools, speech synthesis and transcription passed. No tool was executed by the live probe. |
| Public endpoints | Firebase Hosting responded with 200. This does not identify the deployed frontend revision. |
| Isolated verification | 96 Python tests, two browser flows, built-page navigation, type check, build, Firestore rules and concurrency, simulated phone callbacks, and temporary PostgreSQL over TLS. ESLint has seven component export warnings. Python 3.11 warns about audioop. |
| Still required | Staging sign-in including OAuth redirects, Firestore rules deployment, signed callbacks over the public network, payment sandbox, company database, optional ElevenLabs, and a controlled carrier call. No live payments, calls, customer messages or production writes were made. |

## Prepare a release

For the isolated staging deployment use [the staging runbook](STAGING.md). That process uses a separate output folder and Firebase config. Never deploy the root firebase.json to staging.

1. Run [release checks](../.github/workflows/release-checks.yml) on the exact revision. Use Node 22, Python 3.11, Java 21 and PostgreSQL server binaries. The workflow includes the commands for local use. CI should hold no live credentials. Record the commit, last working frontend build, backend release, Firebase rules and indexes, and a restorable database snapshot.
2. Set the backend root to `voxaide-backend`. Install with `python -m pip install -r requirements.lock` into an empty environment. Start with the [Procfile](../voxaide-backend/Procfile) command after the web label. Set `APP_ENV=production` explicitly on the host. Use one instance with one threaded worker and a persistent disk for Chroma. Local playback files and the vector index are instance-specific.
3. Populate the [backend settings](../voxaide-backend/.env.example) in a secret store. Supply a service account for the correct project, Gemini key, independent random audio and widget secrets, absolute persistent CHROMA_DIRECTORY and comma-separated HTTPS FRONTEND_ORIGINS. Remove emulator variables. Use a fresh Chroma directory when moving from older versions. Keep the old disk snapshot and reindex from authoritative documents. Compare document counts and known answers per company before traffic. Never mix mock and Gemini embeddings.
4. Configure the browser with `VITE_API_URL` and `VITE_FIREBASE_CONFIG` (Firebase **web** configuration JSON only). Run `npm ci`, `npm run build -- --mode staging` and `npm run test:build`. The staging build rejects missing settings and the current production project or API. The default production build retains the original Voxaide defaults. Use a separate staging hosting site, as firebase.json names the production site explicitly. Configure authorized authentication domains. Never put server credentials in Vite variables.
5. Apply reviewed Firestore rules and indexes to the selected staging project. Wait for indexes. Configure HTTPS and WebSocket forwarding, request limits for public forms and widgets, and logs that exclude credentials, signed URLs, transcripts, and request bodies. Monitor /health for process liveness and /ready for database availability. The latter caches successful probes for 30 seconds and failures for five. It does not test model quota or telephony.
6. Use two staging users and companies. Test login, upload, text and voice follow-up, isolation, restart, deletion, booking approval, replay and cancellation. Disconnect the model and confirm no action occurs. Check audio expiry after 15 minutes. Playback cleanup runs on synthesis for files older than 30 minutes. Schedule additional cleanup for idle instances if strict retention is required.
7. Follow the [integration guide](PHASE_3_ACTIONS.md). Verify the approved PostgreSQL view with a synthetic identifier. Check Twilio routing, keypad approval, replay, hangup, and an approved outbound destination. Use Razorpay test keys for checkout, webhook and duplicate delivery. Verify quota changes once. Confirm optional voice selection. Keep unavailable features disabled or inaccessible until verified.

## Go or hold

Require passing Linux CI, successful staging evidence, acceptable latency and error rates under expected concurrent calls, reviewed privacy and terms pages, and a tested rollback before inviting customers. The current privacy and terms routes still point to About. Review quota and rate limits with the operator before enabling paid services.

Roll out the backend first, verify the revision from /health and check /ready, then promote the matching frontend. On tenant leakage, incorrect billing or duplicate actions, suspend affected traffic and integrations immediately. Restore the matching previous backend, frontend, rules and compatible vector disk. Reconcile external action IDs against provider records before retrying anything. Preserve new appointment and payment records during rollback.
