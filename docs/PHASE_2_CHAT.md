# Phase 2 · Voice, text and company knowledge

21 December 2026 · Local implementation and verification

## Using chat

Sign in, upload a policy in Dashboard and open Customer Chat. Type a specific question, then use Speak Query to ask a follow-up. The transcript appears as a user message. Expand Retrieved documents to see the filenames returned by search. These are retrieval results, not a guarantee that every sentence is supported by every file.

The current tab stores only the conversation ID, scoped to the Firebase user and company. Refresh restores up to 100 messages from the backend. The agent receives up to the configured number of recent question/answer pairs (10 by default). Reset closes the thread and starts a new one. It retains the old transcript in company history. Only the original user with active company access can read or continue a browser thread. Company members with dashboard access can still see conversation summaries. Dashboard test chat uses its own thread, separate from Customer Chat.

## Request flow

1. The browser converts recorded audio to 16 kHz mono PCM WAV. Microphone access needs HTTPS or localhost. Recordings stop automatically before the 90-second limit.
2. Send a Firebase-authenticated POST to `/api/agent/companies/{company_id}/agent/chat`. Send either JSON with `message` or multipart form data with an `audio` WAV file. Include the returned `conversation_id` in subsequent requests of either type. Text clients can request audio with `synthesize_audio: true`.
3. Flask checks company membership and thread ownership. Speech recognition receives audio and returns only the transcript and language. Configure `GEMINI_API_KEY` on the backend and optionally `TRANSCRIPTION_MODEL`. Audio is sent to the recognition provider. The app stores the transcript, not the original recording.
4. The same orchestrator handles both modes. Follow-ups can use the previous two user questions to help retrieval. Search filters by company and combines vector and keyword relevance. The prompt includes current excerpts and company context. Uploads no longer rename companies or agents based on document text.
5. The backend writes both messages and the dashboard summary in one Firestore batch. Speech synthesis runs after persistence. If speech output fails, text remains available and the browser can read it aloud. On transcription failure the existing thread is unchanged. If generation fails the backend can quote matching text from the top document or report missing information.
6. GET or DELETE `/api/agent/companies/{company_id}/conversations/{conversation_id}` restores or closes a thread. Legacy `/talk` needs `company_id` and PCM WAV. Legacy `/reset` needs both identifiers. Both require authentication.

## Repeat local checks

~~~powershell
python -m pytest voxaide-backend/tests -q
npm run test:rules
npx playwright install chromium
npm run test:chat
node_modules\.bin\tsc.cmd -p tsconfig.app.json --noEmit
npm run build
~~~

- The backend suite exercises both turn orders, real document ingestion and Chroma search with deterministic embeddings, conflicting company policies, access boundaries, reset, generation fallback, audio failure and silence.
- The Firestore emulator checks persistence across new service instances, mixed history, knowledge rehydration after clearing local vectors and removal after deletion. See the [Phase 1 setup](PHASE_1_SECURITY.md).
- The Chromium test uses a synthetic microphone, actual browser recording and WAV conversion, and stubbed Firebase identity and HTTP responses. Set CHAT_TEST_CHROMIUM to an existing Chromium executable if needed.
- Local tests use provider doubles. They do not establish live recognition quality, speech output quality, provider latency, multilingual accuracy or production configuration. Before release, repeat the same conversation on staging with two accounts, two different policy files and a physical microphone. Check transcription, filenames, answers, playback, refresh, reset and access revocation. Do not use real customer data for this test.
