# Phase 3 · Calendar, telephony and PostgreSQL

21 December 2026 · Working tree · Local validation

This guide supersedes the PostgreSQL endpoint setting and phone-action restrictions in the [Phase 1 handoff](PHASE_1_SECURITY.md). Keep provider credentials on the backend. Use a staging project and synthetic records before handling customer requests.

## Action permissions

| Channel | Available actions | Confirmation |
|---|---|---|
| Signed-in company owner, admin or agent | Availability, booking, moving or cancelling appointments, support escalation | Review the server-generated details and click Confirm or Decline |
| Owner or company admin | Exact PostgreSQL lookup from approved views in the dashboard or authenticated chat | Supply the identifier in the current question |
| Signed Twilio call | Availability, escalation and new bookings for a caller with a usable callback number | Press 1 to book or 2 to decline |
| Platform admin with company owner or admin membership | Outbound call from a mapped number to a preapproved destination | Choose the destination and explicitly accept the charge warning |
| Public widget | Knowledge answers with no model-callable business tools | Automatic safety escalation is separate |

Caller ID is contact information. It grants no access to existing appointments or database records. The simulator cannot place calls or create phone bookings. An authenticated API client with calendar write access can also manage the calendar directly. The approval flow applies to model-proposed calendar changes.

## Calendar and confirmations

- Flask stores appointments at `companies/{company_id}/appointments/{appointment_id}`. The original location and IDs remain valid. Check any legacy records missing company, ID, status or timezone fields before launch.
- A Firestore transaction reads a shared company calendar revision and checks scheduled intervals again before a write. Booking, moving and cancelling update the revision together with the appointment. The test-only memory store uses a lock. Database unavailability blocks production bookings.
- Current capacity is one simultaneous appointment per company. Availability scans scheduled records. Larger calendars need a date-partitioned index and load tests before increasing volume.
- The model proposes details. The server fixes relative dates to the company timezone and binds the proposal to the current conversation. A new turn supersedes the previous proposal. Decisions expire after five minutes. A transactional claim prevents duplicate execution. Changed records require fresh approval.
- If the process fails after claiming an action, check the calendar before requesting another change. A claim and the later calendar write are separate transactions. Booking confirmation does not send email or SMS.

## Twilio setup

1. Configure `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` and `TWILIO_PUBLIC_URL` with the exact external HTTPS origin. Enable WebSocket upgrades on the proxy for Media Streams. Install the updated backend requirements and use the threaded Procfile.
2. In Dashboard → Phone & Voice, a platform admin assigns an E.164 voice number. VoxAide checks the Twilio account for the number. Each number belongs to one company. Existing mappings should be checked against the account before staging.
3. Configure incoming voice as POST to `/api/telephony/voice/inbound`. Configure the call status callback as POST to `/api/telephony/voice/status`. The default mode uses Twilio speech gathering and spoken replies. The server validates [Twilio request signatures](https://www.twilio.com/docs/usage/security) and associates each turn with the original call SID and phone numbers.
4. For the optional streaming bridge append `?stream=true` to the inbound HTTP URL. The server returns a [Stream URL without query parameters](https://www.twilio.com/docs/voice/twiml/stream) at `/api/telephony/media-stream`. The bridge uses [Twilio media and mark messages](https://www.twilio.com/docs/voice/media-streams/websocket-messages), 8 kHz μ-law audio, silence detection, transcription, company retrieval and synthesized speech. It waits for playback to finish before listening again. It does not support interrupting the bot mid-sentence. Streaming requires Gemini access and a working speech synthesizer.
5. Leave `TWILIO_OUTBOUND_ALLOWLIST={}` until a test recipient has agreed to receive a call. Example server value with a fictitious destination is `{"cmp_example":["+15550100001"]}`. The dashboard sends a distinct request ID with explicit confirmation. Retries of that same ID are refused. A new click generates a new ID, so check call history after any uncertain response. Calls have a 15-minute cap. The model cannot originate one.

Call routes, status, duration and transcripts persist in Firestore. Restrict access and establish retention before launch. Validate provider webhook timing, phone audio quality, signed production URLs and failover with a staging number. No live call was placed during development.

## PostgreSQL setup

Use a dedicated read-only login per company. Grant access only to curated views in the public schema. The view or underlying database policy must isolate the company's rows. Do not expose a shared unfiltered table. Exclude confidential columns from each view.

Set `POSTGRES_ACCESS_JSON` in the backend secret configuration. The previous host-only allowlist is superseded. Example configuration follows.

~~~json
{
  "cmp_example": {
    "host": "database.example.com",
    "port": 5432,
    "dbname": "support",
    "user": "company_support_reader",
    "views": { "order_status": ["reference", "status"] }
  }
}
~~~

Set `POSTGRES_ENCRYPTION_KEY` to a Fernet key stored separately from Firestore. Generate it in your trusted secret-management environment. Configure `POSTGRES_SSLROOTCERT` with a trusted CA file path if the normal libpq trust store does not include the issuer. Keep the encryption key stable across instances. Changing it requires re-enrolling credentials.

In Dashboard → Database, enter the matching connection fields and password. Test the connection, select approved views and save. The backend stores an encrypted connector document. Existing plaintext or incompatible connectors must be re-saved and the old password rotated. Use Disconnect to remove a saved configuration. Test an exact reference in the lookup form before asking chat for that reference.

The API accepts only `view`, `column` and `value` at `/api/companies/{company_id}/connectors/postgres/query`. It rejects SQL, unapproved fields and overly broad results. It uses verified TLS, parameterized values, quoted identifiers, read-only transactions, a three-second statement timeout and a five-row result limit. Returned records can appear in conversation history and subsequent model context. Approve only data suitable for those destinations.

## Reproduce verification

Install dependencies with the backend's pinned Python environment, pytest and npm ci. Install the Firebase CLI, Java and a Chromium browser for Playwright. Run emulator commands one at a time on the local demo project. On Windows, set PG_BIN to the directory containing initdb and pg_ctl. The PostgreSQL test creates an isolated temporary cluster on a random loopback port with a temporary TLS certificate. It does not use your application database.

~~~powershell
python -m pytest voxaide-backend/tests -q
npm run test:rules
$env:PG_BIN = 'C:/Program Files/PostgreSQL/17/bin'
npm run test:postgres
npm run test:chat
node_modules\.bin\tsc.cmd -p tsconfig.app.json --noEmit
npm run build
~~~

The automated checks use synthetic identities, model responses and phone events. They exercise real Firestore emulator transactions and a local PostgreSQL server. They do not verify a live carrier, production credentials, real model selection accuracy or deployed capacity.
