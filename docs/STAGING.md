# Staging deployment

Use the same isolated Firebase project for Auth, Firestore, and Hosting. Keep the staging secrets in Render. Only public Firebase web settings belong in the frontend.

## 1. Access

Sign in locally with `firebase login --reauth` and verify `firebase projects:list`. Use `gcloud auth login` if provisioning Google resources via gcloud. Choose a new or empty staging project with a default Hosting site, Firestore default database, and registered Firebase web app. Enable the required sign-in providers and authorize the staging web.app origin. Configure a separate GitHub OAuth app for GitHub sign-in using the callback shown in Firebase. Keep OAuth secrets in Firebase.

## 2. API

Use an isolated Render web service or review [the blueprint](../render.staging.yaml) on a staging-only branch. The template requests a billable Starter instance and persistent disk. Confirm costs before provisioning. Configure the following values through Render's Environment settings.

| Key | Staging value |
| --- | --- |
| STAGING_PROJECT_ID | Firebase project ID |
| GOOGLE_APPLICATION_CREDENTIALS_JSON | Dedicated staging service account JSON with Firestore and required Auth access |
| FRONTEND_ORIGINS | https://PROJECT_ID.web.app only |
| GEMINI_API_KEY | Staging-restricted Gemini key |

The blueprint generates independent audio and widget secrets. Do not set GOOGLE_APPLICATION_CREDENTIALS alongside the JSON. For an existing service mirror all blueprint settings, including DEPLOYMENT_STAGE=staging and APP_ENV=production. Check /health for the staging project and /ready for HTTP 200.

## 3. Browser and rules

Create a git-ignored root `.env.staging` with STAGING_PROJECT_ID, VITE_API_URL (HTTPS API origin without trailing slash), and VITE_FIREBASE_CONFIG (one-line public Firebase web app JSON). Never put a service account or private key in a VITE variable. Run `npm ci` and `npx playwright install chromium` on a clean runner.

Run `npm run stage:prepare` to build into .staging/site, run browser smoke checks, and generate firebase.staging.generated.json. Verify the project and site before proceeding. Run `npm run stage:deploy` to additionally check backend identity, CORS, readiness and unauthorized access, rebuild, deploy rules, indexes and Hosting to that project, and compare the hosted index with the build. This replaces the staging project's rules and hosting content. Never use an unrelated project.

## 4. Integration verification

| Provider | Settings and exercise |
| --- | --- |
| Twilio | Set TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_PUBLIC_URL and a dedicated Voice number. Register the number in the dashboard. Route incoming calls to /api/telephony/voice/inbound and status to /api/telephony/voice/status. Set TWILIO_OUTBOUND_ALLOWLIST by staging company ID only for an approved test destination. Obtain approval for any paid call. |
| Razorpay | Set RAZORPAY_KEY_ID (rzp_test_ prefix), RAZORPAY_KEY_SECRET, RAZORPAY_WEBHOOK_SECRET. Register /api/billing/webhook/razorpay in test mode. Check one sandbox payment and replay the callback, verifying only one quota change. |
| PostgreSQL | See [approved view setup](PHASE_3_ACTIONS.md). Configure POSTGRES_ACCESS_JSON, POSTGRES_ENCRYPTION_KEY (independent Fernet key), and POSTGRES_SSLROOTCERT when needed. Enter the restricted role password in the authenticated connector form. Verify a synthetic reference and denied columns. |
| ElevenLabs | Set ELEVENLABS_API_KEY and ELEVENLABS_VOICE_ID. Verify provider-specific synthesis with synthetic text because successful playback can also come from fallback voices. |

Use synthetic staging users for OAuth, conversations, cross-company isolation, and appointment approval. Record the release revision, test results and any remaining blockers. Stop on a project mismatch. See the [release checklist](PHASE_4_RELEASE.md) for rollback and launch gates.
