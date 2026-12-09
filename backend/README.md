# BearX Personal AI Assistant Backend

FastAPI exposes BearX's authenticated chat, goal/task, scheduling, analytics, and notification APIs. LangGraph runs the chat workflow and Google Gemini generates responses through `ChatGoogleGenerativeAI`; the goal agent requests JSON output and validates each mode against Pydantic response schemas. SQLAlchemy/psycopg persist BearX authentication and general conversations through `DATABASE_URL`; Goal Studio uses the Supabase Python client when `SUPABASE_URL` and `SUPABASE_KEY` are configured.

## Folder guide

- `app/main.py` creates the FastAPI application and CORS middleware.
- `app/config.py` loads environment variables and validates required configuration.
- `app/schemas.py` validates API requests.
- `app/api/routes.py` exposes health, chat, conversation, and reset endpoints. Legacy strategy routes return HTTP 501 because the database has no strategies table.
- `app/api/goal_routes.py` exposes authenticated goal analysis, approval, correction chat, task verification, board movement, and task creation.
- `app/goal_schemas.py` validates goal-agent requests and every agent/mode response shape.
- `app/services/goal_agent.py` routes Pathfinder and Momentum modes through Gemini's JSON response mode and validates generated JSON before it reaches dashboard state.
- `app/services/supabase_goal_store.py` persists user-scoped goals, tasks, milestones, schedules, schedule items, verifications, goal chat, activity, analytics reports, reschedule decisions, and notifications through Supabase REST.
- `app/services/supabase_client.py` creates the server-side Supabase client from environment variables and checks connectivity.
- `app/services/local_demo_goal_store.py` keeps Goal Studio data in process memory for local demonstrations when both Supabase settings are absent.
- The static Goal Studio UI lives in `../index.html`, `../assets/scripts/goal-dashboard.js`, and `../assets/css/goal-dashboard.css`; TypeScript response contracts live under `../components/`.
- `app/api/auth_routes.py` exposes registration, login, logout, and profile endpoints.
- `app/api/dependencies.py` resolves authenticated users from the session cookie.
- `app/agent/state.py` defines the LangGraph message state.
- `app/agent/prompts.py` contains the assistant system instructions.
- `app/agent/nodes.py` implements input, Gemini, and response-processing nodes.
- `app/agent/graph.py` builds and compiles the LangGraph `StateGraph`.
- `app/services/gemini.py` creates the Gemini chat model.
- `app/services/conversation.py` runs, restores, and resets conversation threads.
- `app/services/pdf_reader.py` extracts selectable PDF text and keeps short-lived, user-scoped document context in memory.
- `app/middleware/pdf_upload_limit.py` limits PDF upload request bodies before multipart parsing.
- `app/database.py` configures the SQLAlchemy engine, sessions, and declarative base.
- `app/models.py` defines PostgreSQL persistence models.
- `app/services/postgres.py` performs user-scoped persistence and activity auditing.
- `app/services/migrate_sqlite.py` imports legacy SQLite rows without modifying the source file.
- `alembic/` contains the versioned schema migration.
- `app/services/database.py` is retained as legacy SQLite code; application routes no longer write to it.
- `app/services/security.py` hashes passwords and session tokens.
- `data/bearx.sqlite3` is the default local database and is excluded from version control.
- `.env` contains local secrets and is not committed.
- `.env.example` documents required environment variables.

## Windows setup

Open PowerShell in the project root.

```powershell
cd backend
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if (-not (Test-Path .env)) {
  Copy-Item .env.example .env
}
```

If `backend\.env` does not already exist, copy `.env.example` to `.env`. Configure `DATABASE_URL` for the existing BearX authentication/general-chat database, `SUPABASE_URL` and the server-only service-role `SUPABASE_KEY` for dashboard storage, and `GOOGLE_API_KEY` for Gemini. Never place the service-role key in the frontend, print it, or commit it. Do not overwrite an existing `.env`. When both Supabase settings are absent, `start_bearx.ps1` enables process-local demo storage for Goal Studio; demo data disappears when the backend restarts and is not written to Supabase. If only one Supabase setting is present, startup reports a configuration error. The model defaults to `gemini-3.5-flash-lite`; set `GEMINI_MODEL` to a model available to your Google account if needed.

Apply `migrations/0006_supabase_goal_dashboard.sql` in the Supabase SQL editor before starting the updated backend. It adds the metadata columns needed to preserve Pathfinder/Momentum plans, task acceptance criteria, verification feedback, schedule preferences, analytics links, reschedule task links, and the notifications table. The application does not run DDL at startup. Do not run the historical Alembic revision against Supabase. The SQLite import utility remains read-only and applies only to the separate `DATABASE_URL` database.

Do not run the SQLite import unless you have separately reviewed the source data and approved importing the supported users, conversations, and messages. The importer never deletes or changes the SQLite file.

### VS Code startup

The frontend is plain HTML, CSS, and JavaScript served from the repository root; there is no `package.json` or npm build/install step. Do not run `npm install` for this project.

After you trust the workspace, VS Code starts **BearX: Start frontend** and **BearX: Start backend** automatically when the folder opens. The frontend is served from the repository root at `http://127.0.0.1:5500`; the backend uses `http://127.0.0.1:8001`, which is also the frontend's local API default. The startup tasks check these ports first, reuse a responding BearX server, and stop with an explicit error if another process owns a port. If automatic tasks are blocked by a trust or confirmation prompt, approve them or select the tasks through **Terminal > Run Task**. Set `DATABASE_URL` in `backend\.env` to the PostgreSQL URL itself; do not repeat `DATABASE_URL=` inside its value.

Port 8000 is not used by this project because it is already occupied on this machine by another Windows service. Live Server is installed, but the workspace uses its guarded Python HTTP-server task; do not start Live Server at the same time because it would compete for port 5500.

To start both services manually from the project root:

```powershell
.\start_bearx.ps1
```

The launcher uses `backend\.venv\Scripts\python.exe`, starts only missing services, verifies the frontend resources, required Goal Studio API routes, FastAPI docs, database health, Gemini configuration, authentication guard, and local CORS, and prints no credentials. It keeps launched servers running after the launcher exits. To stop only the service processes launched and recorded by this project:

```powershell
.\STOP_BEARX.ps1
```

Processes that were already running and reused are not claimed or stopped by `STOP_BEARX.ps1`. The local frontend is at http://127.0.0.1:5500/index.html, Swagger at http://127.0.0.1:8001/docs, and health at http://127.0.0.1:8001/health.

## API examples

Interactive API documentation is available at http://127.0.0.1:8001/docs. Except for `/`, `/health`, and `/docs`, endpoints require the `bearx_session` HttpOnly cookie issued by registration or login.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/` | Service status |
| GET | `/health` | Backend, database connection, and Gemini configuration status |
| POST | `/auth/register` | Create an account and sign in |
| POST | `/auth/login` | Sign in |
| POST | `/auth/logout` | Revoke the current session |
| GET, PATCH | `/auth/me` | Read or update the signed-in profile |
| POST | `/conversations` | Create a conversation |
| GET | `/conversations` | List the signed-in user's conversations |
| GET, PATCH, DELETE | `/conversations/{conversation_id}` | Read, rename, or delete an owned conversation |
| POST | `/chat` | Send a message to LangGraph/Gemini and wait for the complete answer; optional `request_id` makes retries idempotent |
| POST | `/chat/stream` | Stream Gemini text as Server-Sent Events; uses the same authentication, persistence, PDF context, and idempotency rules as `/chat` |
| POST | `/pdf/upload` | Authenticated multipart PDF upload and text extraction |
| DELETE | `/pdf/{document_id}` | Remove the current user's in-memory PDF context |
| POST | `/reset` | Clear messages in an owned conversation |
| POST | `/api/goal/analyze` | Generate and persist a Pathfinder plan or Momentum sprint |
| POST | `/api/goal/approve` | Decompose an owned draft into database-backed tasks |
| POST | `/api/goal/not-approve` | Start a goal-scoped correction chat |
| POST | `/api/goal/chat` | Correct a draft plan from feedback and persist the conversation |
| DELETE | `/api/goals/{id}` | Delete an owned goal and cascade its tasks, schedule, chat, verifications, and notifications |
| DELETE | `/api/goals/{id}/schedule` | Clear due dates/preferences while keeping the goal and tasks |
| POST | `/api/schedule/plan` | Apply daily capacity, working weekdays, and unavailable dates to pending tasks |
| POST | `/api/schedule/reschedule` | Legacy-compatible schedule rescope endpoint |
| POST | `/api/reschedule` | Ask Gemini to assign validated due dates to pending tasks, and persist decisions |
| GET | `/api/schedule?goalId=...` | Read one goal's schedule; without `goalId`, list the user's tasks by due date |
| GET | `/api/schedules?goalId=...` | Read schedules and their timeline items from Supabase |
| GET | `/api/analytics?goalId=...` | Read counts, completion rate, streak, reports, and recent activity |
| GET | `/api/notifications?goalId=...` | Read deadline, overdue, due-today/tomorrow, and recent rescheduling notices; `goalId` is optional |
| POST | `/api/notifications/read` | Mark all active notifications for a goal, or selected `notificationIds`, as read |
| POST | `/api/notifications/{id}/remind-later` | Snooze an owned goal notification |
| POST | `/api/notifications/{id}/dismiss` | Dismiss an owned notification |
| GET | `/api/tasks?goalId=...` | List tasks for an owned goal |
| GET | `/api/goals/current?agent=...` | Load the latest goal, tasks, and correction chat |
| POST | `/api/tasks/{id}/complete` | Generate agent-specific verification questions |
| POST | `/api/tasks/{id}/verify` | Grade answers and mark passing tasks completed |
| PATCH | `/api/tasks/{id}/move` | Persist Momentum board movement without bypassing verification |
| PATCH | `/api/tasks/{id}/schedule` | Update a task's due date, priority, or effort across dashboards |
| DELETE | `/api/tasks/{id}` | Delete an owned task and its verification history |
| POST | `/api/goals/{id}/tasks` | Add a task to an approved goal |

Goal Studio and Task Management are separate views. Deleting a goal removes its related dashboard data; deleting a schedule only clears due dates and resets scheduling preferences; deleting one task removes that task and its verification history. Dismissed notifications are retained in the database but excluded from the active notification list.

Approval assigns ordered due dates across available workdays, spacing tasks one per day when no deadline is set and distributing them toward the target deadline when provided. Scheduling estimates effort against configured daily capacity, skips non-working weekdays and unavailable dates, and reports deadline conflicts through dashboard notifications. AI rescheduling accepts only a complete, validated mapping of pending task IDs to non-past, available dates; completed-task dates are preserved. Dashboard queries are filtered by the authenticated BearX user's ID; the server-side service-role key is never returned to the browser.
| GET, POST | `/strategies` | Legacy endpoints return HTTP 501; no strategies table exists |
| GET, PATCH, DELETE | `/strategies/{strategy_id}` | Legacy endpoints return HTTP 501; no strategies table exists |

Forgot-password and email-based account recovery are not implemented.
Profile photos are not uploaded because this project has no configured object-storage service or profile-photo column. The Settings theme preference is stored locally in the browser.

## Persistence and security

`DATABASE_URL` is required for authentication and general chat. `SUPABASE_URL` and `SUPABASE_KEY` are required for Goal Studio and dashboard persistence. All three are loaded from `backend/.env` with `python-dotenv`. Keep the service-role key private and server-side. The URL in `DATABASE_URL` is normalized to use the psycopg 3 driver. `DATABASE_PATH` only selects the legacy SQLite import source; relative paths resolve under `backend/`.

Passwords are stored as PBKDF2-HMAC-SHA256 hashes, never as plain text. The browser receives a random token in an HttpOnly, SameSite=Lax cookie; its hash and revocation event are stored in the TEXT `user_activity.details` column because there is no sessions table. The existing `user_activity.user_id` FK points to `user_activity.id`, so the application creates a self-referencing account anchor before writing that user's activity. `login_history.id` is also constrained to reference `users.id`; accordingly, it can hold only the latest login attempt per existing account, and attempts for unknown emails cannot be stored there. These are code-only compatibility workarounds, not schema corrections. Successful logins update `users.last_login`; failed attempts for known users, registration, logout, profile changes, and chat activity receive UTC timestamps. `role` determines administrator access and must never be accepted from user profile input. Set `AUTH_COOKIE_SECURE=true` when serving over HTTPS. CORS allows credentials only from the origins listed in `CORS_ORIGINS`.

For state-changing requests, a supplied `Origin` header must exactly match the CORS allowlist. This also blocks simple cross-origin form submissions that CORS alone would not prevent. Requests without an `Origin` header remain accepted for non-browser clients.

Each conversation ID is a UUID and ownership is checked for history, chat, reset, and deletion operations. User messages are persisted before the model call; failed request state and retry metadata are stored in `user_activity.details` because `messages` has no request ID or status columns. Reusing the same request ID with the same content can reuse the saved response; requests without a client-supplied request ID cannot be deduplicated. LangGraph uses the conversation ID as its `thread_id`; when an in-memory checkpoint is absent, persisted messages seed the next request.

The API applies per-client-IP limits: 10 login attempts per minute, 10 registrations per minute, 30 chat requests per minute, 10 PDF uploads per minute, and 120 requests per minute for other routes. Exceeded limits return HTTP 429 with `Retry-After`. Counters are process-local and use the direct ASGI peer address; they are not shared across workers or replicas and do not trust forwarded-IP headers. Production deployments with multiple workers or a reverse proxy should also enforce coordinated limits at a trusted gateway.

Gemini requests have a 120-second client timeout and at most one retry. The configured `gemini-3.5-flash-lite` model was checked against the account's currently available models; `GEMINI_MODEL` remains configurable. The API client is reused for connection pooling. Chat requests send at most the latest 40 messages and 32,000 characters to Gemini; all messages remain persisted, while active LangGraph history is reused instead of rereading the database on every turn. A chat request whose response could not be persisted is marked failed when possible; pending requests older than ten minutes can be retried after a database outage. These defaults bound provider wait/retry behavior and avoid permanently locking an idempotency key after a transient persistence failure.

The browser uses `POST /chat/stream` with credentialed `fetch` and reads the SSE response body so the JSON request and session cookie remain compatible with the existing API. It displays each text chunk immediately, then applies the existing safe Markdown renderer once the answer completes. If a browser connection closes, the server continues the already-started idempotent request and persists the answer; retrying with the same request ID reuses the completed response instead of invoking Gemini again.

## PDF reader

The chat's **PDF** button uploads one authenticated PDF at a time. The backend uses the free PyMuPDF library to extract selectable text from up to 300 pages, with a 10 MB file limit and a 100,000-character extracted-text limit. Extracted text is held only in process memory, scoped to the uploading user, capped at three active documents per user, and expires after 30 minutes. PDF bytes and extracted text are not added to Supabase or the existing SQLite database. Restarting the backend clears PDF context; upload the document again to continue asking questions about it. Chat questions and Gemini answers continue to use the existing messages table.

Encrypted, malformed, empty, oversized, and textless PDFs receive explicit errors. Textless PDFs may be scanned/image-only; OCR is not configured, so those documents must be OCR-processed before upload. Page labels are supplied to Gemini so it can cite `[Page N]` references. The UI offers full-summary, chapter-wise summary, simple English, simple Kannada, and study-question prompts.

PDF prompts and extracted text are sent to the configured Gemini model. Google AI free-tier availability, rate limits, and quotas depend on the selected model, account, and region and can change; quota or model errors are returned through the normal chat error handling. Larger documents consume more input tokens. This reader does not use a paid PDF service and does not guarantee OCR or answers unsupported by the document.

Login history and user activity are persisted, but no admin dashboard or statistics endpoint exists in this project. No fake statistics are added or exposed. Admin-only route handlers should use `require_admin_user`; regular profile responses never include the admin flag.

## CORS

Set `CORS_ORIGINS` in `backend/.env` as a comma-separated allowlist. The example includes `http://127.0.0.1:5500` and `http://localhost:5500` for the local frontend:

```text
CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000,http://localhost:5500,http://127.0.0.1:5500
```

Do not use `*` with credentials in production. Add only trusted frontend origins.

## Production deployment

The existing frontend is a static HTML/CSS/JavaScript site and has no JavaScript bundling step. Deploy the project root to Netlify; the root `netlify.toml` runs `deploy/build_static.py`, which stages `index.html`, `manifest.webmanifest`, `sw.js`, `offline.html`, and the `assets/` directory into `dist/` so backend configuration and data cannot be published with the site. Set the Netlify build environment variable `BEARX_API_BASE_URL` to the public HTTPS API origin, for example `https://api.example.com`; the build script injects it into the staged HTML and refuses to build without a valid HTTPS URL. Do not put credentials in the frontend.

The static site includes an installable PWA manifest, generated BearX icons, a static-shell-only service worker, and an offline fallback page. Navigation is network-first; only a rejected network fetch can use the cached offline page. HTTP 401/404/500 responses are returned unchanged, and API routes bypass the service worker. Localhost always attempts the server first, so an available local page is not replaced by the offline screen. The worker does not cache navigation or application HTML/JavaScript, updates static shell assets only after successful responses, and deletes prior `bearx-shell-*` caches when the new worker activates. For local testing, serve the project root on `http://127.0.0.1:5500` (loopback is treated as a secure context by modern browsers). For deployment, use HTTPS for the frontend and backend, set `BEARX_API_BASE_URL` to the deployed API origin, and set backend `CORS_ORIGINS` to the exact deployed frontend origin. The production frontend hostname must be supplied by the deployment owner; do not guess it.

The service worker cache is versioned and checks for updates after page load without forcing a reload. If a browser still shows an old offline screen, reconnect and open the frontend once, then reload the tab. If it persists, use the browser's site settings to unregister the BearX service worker and remove only the `bearx-shell-*` entries under Cache Storage, then reopen the site. Do not clear cookies or local storage unless you also intend to sign out and remove local preferences. On Android, close the installed BearX app and reopen it while online to receive the updated worker.

Deploy the backend as a Docker web service using `backend/Dockerfile` and `backend` as its build context. The image intentionally excludes `.env`, the local SQLite database, tests, and historical Alembic files. Configure these environment variables in the backend hosting provider's secret/environment settings:

- `DATABASE_URL`: the existing authentication/general-chat PostgreSQL connection URL.
- `SUPABASE_URL`: the Supabase project URL.
- `SUPABASE_KEY`: the server-only Supabase service-role key.
- `GOOGLE_API_KEY`: the Gemini API key.
- `GEMINI_MODEL`: optional; defaults to `gemini-3.5-flash-lite`.
- `CORS_ORIGINS`: the exact HTTPS frontend origin, such as `https://app.example.com`.
- `AUTH_COOKIE_SECURE`: `true`.

Use HTTPS for both services and preferably assign them subdomains of the same registrable domain (for example, `app.example.com` and `api.example.com`) so the existing `SameSite=Lax` session cookie works reliably in browsers. Keep `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_KEY`, and `GOOGLE_API_KEY` only in the backend environment. Apply the Supabase SQL migration before deployment; the application itself performs no schema DDL.

To run the backend tests locally from `backend/`:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
