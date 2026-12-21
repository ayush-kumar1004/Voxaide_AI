# VoxAide project progress and release plan

21 December 2026 · Local main · b605773 · 31 commits · Latest commit 15 November 2026

## Decision

**Continue development with synthetic data. Hold customer onboarding and paid activation.** The project has enough working parts to demonstrate a company support assistant. The biggest remaining product gap is that browser voice and text use different logic. The biggest release risk is that the app still trusts development identities and simulated payments.

The recommended first pilot is one company uploading a support policy, answering the same question by text and microphone, and reviewing the conversation. Use a second synthetic company to prove isolation. Keep billing, live phone numbers, external databases and order changes disabled for that pilot until each passes its own checks.

This assessment covers the local tree, history and local checks. It does not establish what is deployed, which rules are active in Firebase, actual customer traffic, revenue, provider availability, latency or uptime. No release percentage is assigned because the repository has no weighted acceptance criteria.

## How the product evolved

- The [September audit](CURRENT_PROJECT_AUDIT.md) described an early Firebase and Flask prototype. Its conclusions about missing retrieval, tenant handling and phone support are dated. All three now have implementation code and tests.
- September deployment work pinned Python 3.11. November 14 changes addressed dependency compatibility, account recovery, dashboard navigation and audio playback.
- November 15 added the agent studio, widget, admin UI, connector, call simulator, billing callbacks and quotas. Subsequent changes addressed tenant ownership, model failures, retrieval after restart, section splitting and hybrid search. The latest work concentrated on knowledge quality.
- The [README](../README.md) still describes an earlier stack. Use the Flask package in [app/__init__.py](../voxaide-backend/app/__init__.py) and its seven registered blueprints as the runtime reference. The Procfile starts one Gunicorn worker with a 120-second timeout. Firebase Hosting serves dist and rewrites navigation to index.html. Vercel configuration also exists. Confirm the active deployment before changing either.

## Feature inventory

| Area | Evidence in the current build | Remaining acceptance check |
|---|---|---|
| Website and accounts | React, TypeScript, Vite, Firebase signup and login, profile, pricing, contact and dashboard routes | Run signup, verification, recovery, refresh and logout in a browser. Terms and privacy both route to About, docs to Home in src/App.tsx. Supply the actual pages before launch. |
| Company workspace | Company service, membership middleware, provisioning and dashboard requests for documents, calls, appointments and analytics | Validate onboarding with two real test accounts and a fresh session. Confirm denied requests cannot create a workspace. |
| Administration | SuperAdmin.tsx seeds tenant rows locally. App.tsx sets requireAdmin to false for this route. | Hide the portal until server-side role checks and real tenant data are in place. |
| Knowledge base | TXT, CSV, PDF and DOCX parsing, chunking, embeddings, Chroma storage, hybrid retrieval, source metadata and restoration logic | Declare pypdf and python-docx directly in requirements.txt. Verify clean install, restart, deletion and conflicting policies across tenants. |
| AI support | Agent management, Gemini model selection, extractive fallback, conversation history and tools for bookings, database questions and escalation | Measure grounded answers and refusals on a fixed question set. Verify escalation reaches an operator and survives restart. |
| Browser voice | Audio upload, Gemini transcription and answer, synthesized MP3 and playback. Preview supports provider and voice selection. | Prove voice uses the same company documents, permissions and history as text. A voice preview alone does not establish custom voice training. |
| Telephony and widget | TwiML inbound, speech and status handlers, number mapping, call logs, simulator and widget endpoint | Validate signed provider callbacks, reject unknown numbers, test one staging call and embed on an external origin. |
| Appointments | Hours, availability, booking, rescheduling, cancellation and listing logic | Verify durable reads and concurrent booking protection. A successful write alone does not establish either. |
| PostgreSQL | Dashboard connection settings, test endpoint, connector service and agent tools | Use a restricted staging database. Validate allowed tables, tenant ownership, timeouts, read-only access and secret handling. |
| Billing | Razorpay checkout UI, order and verification handlers, webhook and quota routes | Complete a verified sandbox purchase, duplicate delivery, failed payment and quota enforcement test. |
| Operations | Health endpoint, structured logs and hosting configuration | Health returns a fixed status. Add dependency readiness, alerting, backup restoration and an exercised rollback. No tracked GitHub Actions workflow found. |

## Findings in priority order

### P0 · Before using real data

1. **Fix test isolation first.** The database helper returns no client in testing, but application startup can still initialize Firebase and billing calls Firestore directly. Two initial test runs were stopped after a retry trace showed a write attempt at billing_routes.py line 103. The billing fixture requests an active Growth subscription for companies/test_co. No successful write was confirmed. Check the configured project's audit history and that record before any cleanup. Disable initialization and credential-file writes in tests, inject a fake database or emulator and fail tests on unexpected external calls.
2. **Replace development identity across the stack.** [Dashboard](../src/pages/Dashboard.tsx) and [CustomerChat](../src/pages/CustomerChat.tsx) send development credentials. [Security middleware](../voxaide-backend/app/core/security.py) accepts that form independently of the production environment check. Move signed-in requests to Firebase ID tokens and public chat to limited company-scoped sessions. Change both clients and server together. Require verified membership for management actions.
3. **Restrict direct database access.** The final wildcard in [firestore.rules](../firestore.rules) grants any signed-in account read and write access across documents. Contacts also allow unrestricted writes. Replace broad grants with explicit ownership and role rules. Verify anonymous, owner, other-company and admin cases in the emulator, including updates and deletes.
4. **Separate simulated and paid subscriptions.** [Checkout](../src/services/razorpay.ts) can simulate success when checkout fails. Pricing displays success and redirects. [Billing](../voxaide-backend/app/api/billing_routes.py) contains a simulation branch that accepts incomplete verification and only checks webhook signatures when configured. Disable simulation outside tests, require provider verification, bind server-created orders to company, amount, currency and plan, and record each event once. Only display activation after durable confirmation.
5. **Protect customer actions and phone routing.** The legacy voice handler supplies order lookup and cancellation tools using email context. Require verified customer ownership and explicit confirmation before changes. The telephony handler can fall back to the first company or demo company for unknown numbers. Reject unmapped calls and verify callback origin before selecting a tenant.

### P1 · Make the pilot reliable

- **Unify the conversation.** CustomerChat.tsx sends text to the agent blueprint and recordings to /talk. The latter starts a new Gemini chat with order tools. The dashboard uses a second valid company chat route. Route each through one company-aware service after transcription, then synthesize the answer. Persist a shared conversation ID. The current /reset simply returns success. Verify that starting over clears the intended context.
- **Make bookings durable.** In [appointment_service.py](../voxaide-backend/app/services/appointment_service.py), creation writes to memory and attempts Firestore persistence. Availability, lookup and changes rely on the in-process dictionary. Use transactional persistent reads and writes. Race two bookings for one slot and require exactly one confirmation, then restart and recheck.
- **Test cold starts and provider failure.** Upload a unique policy, verify the source, restart, repeat, delete, restart again and confirm it stays deleted. Repeat with a second company. Test empty retrieval, provider timeout and audio failure with a visible text fallback.
- **Make environments reproducible.** Centralize API configuration. Dashboard honors VITE_API_URL while CustomerChat and Contact switch between localhost and a fixed Render host. Check the API origin before staging. Separate offline tests from provider tests. Set retention and access controls for generated audio, transcripts and uploads.

## Verification log

| Check | Observed result |
|---|---|
| npm run build with fresh temporary output | Passed, 1,715 modules. Main JS 967.23 kB minified and 256.91 kB gzip. Vite warned about chunk size. Lazy-load dashboard and admin routes after correctness work. |
| tsc -p tsconfig.app.json --noEmit | No diagnostics. |
| npm run lint | Failed during filesystem traversal. Running ESLint directly on src reported 31 errors and 9 warnings, including explicit any in the payment service. Scope lint to source and configuration and fix the findings. |
| Backend environment | Local Python 3.13, project target 3.11.9. The existing virtual environment has a Unix bin layout. Repeat from a clean pinned environment before release. |
| Isolated pytest run | With dotenv disabled and provider credentials removed, 46 passed, 2 audio checks failed and 10 retrieval checks had permission errors during fixture setup. These errors did not measure answer quality. |
| Final backend rerun | **58 passed, 1 warning in 69.63 seconds.** Same credential isolation, fresh pytest temporary directory and network access for speech synthesis. This supersedes the restricted run for local functionality. The suite uses test doubles and does not certify live integrations or production access controls. |
| Frontend automation | No test script in package.json or dedicated frontend test suite found. Browser flows, deployed services, real payments and live phone calls remain unverified. |

## Completion sequence

| Milestone | Suggested owner | Exit condition |
|---|---|---|
| 1. Safe test and demo environment | Backend and infrastructure | Fresh install, no production credentials, deterministic tests, Firestore test record reviewed, simulated integrations isolated. |
| 2. Company boundaries | Frontend and backend | Two users can operate only their own company. Anonymous chat cannot access management APIs. Admin, direct database and callback tests pass. |
| 3. First complete support flow | Product and engineering | Upload a returns policy for company A and a different one for B. Ask by text and voice. Each answer cites the correct policy, appears in the correct history, and still works after restart. Unknown questions lead to a useful handoff. |
| 4. Operational pilot | QA and infrastructure | Build, type checks, lint, backend and browser tests pass in CI. Measure answer accuracy, voice response time, failure rate and cost per conversation. Agree thresholds before inviting pilot users. Demonstrate rollback. |
| 5. Paid expansion | Integrations and product | Verify payments and quotas end to end. Enable appointments, phone, widget and database tools individually after their acceptance checks. Publish accurate help, privacy and terms pages. |

**Recommended next change** — isolate Firebase initialization and billing storage in tests. Then replace development authentication and tighten database rules in the same release. That gives the team a reliable way to prove the central product promise across text and voice.

