# Phase 1 security handoff

21 December 2026 · Local changes only. This supersedes the security findings in the [original audit](PROJECT_PROGRESS_REPORT.md) for the working tree. Production remains unverified.

## What changed

- The browser now waits for Firebase Auth, signs out through Firebase and sends refreshed ID tokens to the configured API. Dashboard, chat and profile require a signed-in user. The sample super-admin screen additionally requires a boolean Firebase admin custom claim. Its tenant list remains sample data.
- Flask verifies Firebase tokens with revocation checks. Development tokens and test headers have no application privileges. Test identities exist only in pytest. Admin credentials are read in memory. Test startup skips dotenv, Admin initialization and persistent Chroma data. Tests stub speech and model providers.
- The workspace endpoint selects the first active membership or creates a private workspace with an atomic company, owner and initial agent write. The company profile name is display data. Changing it cannot join another workspace. The dashboard displays the resolved ID. Multi-workspace switching is deferred.
- Browser Firestore access is restricted to a user's own profile with allowlisted changes. Contacts and all other collections require server access. The Admin SDK operates independently of client rules, so server membership checks are essential.
- Checkout uses server prices in minor units, an authenticated owner, a stored order, verified signatures and provider-confirmed captured payment. Transactions bind amount, currency and workspace, and suppress duplicate activation. Quota display and agent creation use the same subscription lookup. Recurring lifecycle, refunds after activation and full usage metering still need integration work.
- Twilio uses signed requests and server-side number assignments. Only a platform administrator who belongs to the company can assign a number. The operator must confirm ownership before assignment. Unmapped numbers are rejected. Public widget and phone prompts do not receive model-callable business tools. Safety escalation remains available. Browser microphone requests require Firebase authentication. Legacy voice order lookup and cancellation are disabled pending customer verification. Voice still uses a different model path from text.
- Audio links expire after 15 minutes. Treat the complete URL as sensitive and redact query strings in access logs. Files still need a storage retention policy.

## Before rollout

1. Use a staging Firebase project. Review existing company membership, roles, subscriptions, phone routes and privileged user claims against a trusted source. The previous client rules allowed broad writes. Review the earlier billing test attempt at companies/test_co in the configured project. No production audit logs or customer data were inspected here.
2. For existing workspaces, validate the binding in company_members using a document ID of COMPANYID_UID with company_id, user_id, role and optional status active. Do not assign membership by matching a profile name. Reconcile old demo workspaces and re-register validated numbers in the new phone_routes mapping. Review any old service-account files and rotate credentials if exposure is suspected.
3. Use Python 3.11.9 and install voxaide-backend/requirements.txt plus pytest for tests. Set backend Firebase credentials using GOOGLE_APPLICATION_CREDENTIALS_JSON or GOOGLE_APPLICATION_CREDENTIALS. Configure the same project for the frontend and set VITE_API_URL to the HTTPS backend. Keep secrets out of Vite variables. Never run the server with APP_ENV=testing.
4. Deploy the restricted rules and matching backend and frontend as a coordinated release after staging validation. Old clients using development identities will stop working. Keep the rules restrictive if the web rollout is paused. Verify login, refresh, logout, uploads, profile edits, chat and cross-account denials with two staging users.
5. Keep optional providers disabled until their configuration and staging acceptance checks pass. Confirm a real sandbox checkout, payment callback, provider audio playback and signed staging phone call before enabling customers. Add rate limits for public contact and widget traffic at the ingress.

## Optional backend settings

| Setting | Purpose |
|---|---|
| RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET, RAZORPAY_WEBHOOK_SECRET | Matching checkout and callback credentials. Use sandbox values for staging. |
| TWILIO_AUTH_TOKEN, TWILIO_PUBLIC_URL | Twilio auth token and exact external HTTPS base origin, without a path. Configure the inbound route under /api/telephony/voice/inbound. |
| PUBLIC_WIDGET_COMPANIES, WIDGET_SESSION_SECRET | Comma-separated IDs of tenants approved for public knowledge access and an independent high-entropy signing secret. Review every document before enabling. Signed sessions expire after 30 minutes. |
| AUDIO_LINK_SECRET | Separate signing secret shared by workers. If omitted, links are local to one process and expire on restart. Multi-worker audio also needs shared storage. |
| POSTGRES_ALLOWED_ENDPOINTS | Comma-separated host:port entries. Use structured connection fields, trusted TLS roots and a dedicated database role limited to approved views. Raw connection strings are rejected. Application query filters do not substitute for database grants. |

## Repeat verification

From the repository root run the following commands. The emulator command requires the Firebase CLI, Java, Node and the Python backend dependencies. It targets a local demo project on 127.0.0.1 port 18086. The Python integration test refuses remote hosts and uses anonymous emulator credentials. Its Firebase token verifier and Razorpay provider are test doubles.

~~~powershell
python -m pytest voxaide-backend/tests -q
npm run test:rules
node_modules\.bin\tsc.cmd -p tsconfig.app.json --noEmit
npm run build
node_modules\.bin\eslint.cmd src
~~~

The emulator covers profile field restrictions, direct access denial, workspace provisioning, membership revocation, cross-company denial, price tampering and duplicate payment processing. Local checks do not establish the active production rules, customer balances or live provider availability.
