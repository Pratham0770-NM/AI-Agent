# BearX Personal AI Assistant Backend

FastAPI exposes BearX's authenticated chat, conversation, and profile APIs. LangGraph runs the AI workflow and Google Gemini generates responses through `ChatGoogleGenerativeAI`. SQLAlchemy and psycopg persist accounts, conversations, messages, login information, and user activity in the five existing Supabase tables. There are no `sessions` or `strategies` tables. LangGraph's in-memory checkpointer handles active threads; persisted messages restore context after a backend restart.

## Folder guide

- `app/main.py` creates the FastAPI application and CORS middleware.
- `app/config.py` loads environment variables and validates required configuration.
- `app/schemas.py` validates API requests.
- `app/api/routes.py` exposes health, chat, conversation, and reset endpoints. Legacy strategy routes return HTTP 501 because the database has no strategies table.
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

If `backend\.env` does not already exist, copy `.env.example` to `.env`. Set `DATABASE_URL` to the Supabase PostgreSQL connection URL and keep it only in `backend\.env`. Add your Gemini API key to `GOOGLE_API_KEY` in that file. Do not overwrite an existing `.env`, print secrets, or commit them. The model defaults to `gemini-3.5-flash-lite`; set `GEMINI_MODEL` to a model available to your Google account if needed.

The Supabase schema already exists. **Do not run Alembic migrations** against it: the checked-in historical migration describes a different schema and may alter or drop objects. The SQLite import utility reads the source in read-only mode; it refuses to import if it finds legacy session or strategy rows that have no corresponding Supabase tables.

Do not run the SQLite import unless you have separately reviewed the source data and approved importing the supported users, conversations, and messages. The importer never deletes or changes the SQLite file.

### Manual startup in VS Code

The workspace does not start repository tasks automatically when it opens. To start either service, select **Terminal > Run Task** and choose **BearX: Start frontend** or **BearX: Start backend**. The frontend is served at `http://127.0.0.1:5500`; the backend uses `http://127.0.0.1:8001`, which is also the frontend's local API default. The startup tasks check these ports first, reuse a responding BearX server, and stop with an explicit error if another process owns a port. Set `DATABASE_URL` in `backend\.env` to the PostgreSQL URL itself; do not repeat `DATABASE_URL=` inside its value.

Port 8000 is not used by this project because it is already occupied on this machine by another Windows service. Live Server is installed, but the workspace uses its guarded Python HTTP-server task; do not start Live Server at the same time because it would compete for port 5500.

Start the server:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8001
```

In a separate PowerShell window, start the existing BearX frontend:

```powershell
cd C:\Users\balu\OneDrive\Desktop\mini_project
py -m http.server 5500 --bind 127.0.0.1
```

Open http://127.0.0.1:5500/index.html.

Open:

- API: http://127.0.0.1:8001
- Swagger: http://127.0.0.1:8001/docs
- Health: http://127.0.0.1:8001/health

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
| POST | `/chat` | Send a message to LangGraph/Gemini; optional `request_id` makes retries idempotent |
| POST | `/pdf/upload` | Authenticated multipart PDF upload and text extraction |
| DELETE | `/pdf/{document_id}` | Remove the current user's in-memory PDF context |
| POST | `/reset` | Clear messages in an owned conversation |
| GET, POST | `/strategies` | Legacy endpoints return HTTP 501; no strategies table exists |
| GET, PATCH, DELETE | `/strategies/{strategy_id}` | Legacy endpoints return HTTP 501; no strategies table exists |

Forgot-password and email-based account recovery are not implemented.
Profile photos are not uploaded because this project has no configured object-storage service or profile-photo column. The Settings theme preference is stored locally in the browser.

## Persistence and security

`DATABASE_URL` is required for runtime persistence and is loaded from `backend/.env` with `python-dotenv`. The URL is normalized to use the psycopg 3 driver. Supabase direct and pooler URLs default to `sslmode=require` when no SSL mode is specified; an explicit SSL mode is preserved. The app does not create or alter tables at startup. Keep the existing SQLite database unchanged. `DATABASE_PATH` selects that source file; relative paths resolve under `backend/`.

Passwords are stored as PBKDF2-HMAC-SHA256 hashes, never as plain text. The browser receives a random token in an HttpOnly, SameSite=Lax cookie; its hash and revocation event are stored in the TEXT `user_activity.details` column because there is no sessions table. The existing `user_activity.user_id` FK points to `user_activity.id`, so the application creates a self-referencing account anchor before writing that user's activity. `login_history.id` is also constrained to reference `users.id`; accordingly, it can hold only the latest login attempt per existing account, and attempts for unknown emails cannot be stored there. These are code-only compatibility workarounds, not schema corrections. Successful logins update `users.last_login`; failed attempts for known users, registration, logout, profile changes, and chat activity receive UTC timestamps. `role` determines administrator access and must never be accepted from user profile input. Set `AUTH_COOKIE_SECURE=true` when serving over HTTPS. CORS allows credentials only from the origins listed in `CORS_ORIGINS`.

For state-changing requests, a supplied `Origin` header must exactly match the CORS allowlist. This also blocks simple cross-origin form submissions that CORS alone would not prevent. Requests without an `Origin` header remain accepted for non-browser clients.

Each conversation ID is a UUID and ownership is checked for history, chat, reset, and deletion operations. User messages are persisted before the model call; failed request state and retry metadata are stored in `user_activity.details` because `messages` has no request ID or status columns. Reusing the same request ID with the same content can reuse the saved response; requests without a client-supplied request ID cannot be deduplicated. LangGraph uses the conversation ID as its `thread_id`; when an in-memory checkpoint is absent, persisted messages seed the next request.

The API applies per-client-IP limits: 10 login attempts per minute, 10 registrations per minute, 30 chat requests per minute, 10 PDF uploads per minute, and 120 requests per minute for other routes. Exceeded limits return HTTP 429 with `Retry-After`. Counters are process-local and use the direct ASGI peer address; they are not shared across workers or replicas and do not trust forwarded-IP headers. Production deployments with multiple workers or a reverse proxy should also enforce coordinated limits at a trusted gateway.

Gemini requests have a 120-second client timeout and at most one retry. A chat request whose response could not be persisted is marked failed when possible; pending requests older than ten minutes can be retried after a database outage. These defaults bound provider wait/retry behavior and avoid permanently locking an idempotency key after a transient persistence failure.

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

The static site includes an installable PWA manifest, generated BearX icons, a static-shell-only service worker, and an offline fallback page. Navigation is network-first and serves the cached offline page only when the service worker reports that the browser is offline; a backend/API outage is reported separately and never takes the site offline. The service worker never caches cross-origin requests, API routes, authorization requests, or private/no-store responses, and it bypasses the browser HTTP cache when refreshing the app shell. For local testing, serve the project root on `http://127.0.0.1:5500` (loopback is treated as a secure context by modern browsers). For deployment, use HTTPS for the frontend and backend, set `BEARX_API_BASE_URL` to the deployed API origin, and set backend `CORS_ORIGINS` to the exact deployed frontend origin. The production frontend hostname must be supplied by the deployment owner; do not guess it.

Deploy the backend as a Docker web service using `backend/Dockerfile` and `backend` as its build context. The image intentionally excludes `.env`, the local SQLite database, tests, and historical Alembic files. Configure these environment variables in the backend hosting provider's secret/environment settings:

- `DATABASE_URL`: the existing Supabase PostgreSQL connection URL.
- `GOOGLE_API_KEY`: the Gemini API key.
- `GEMINI_MODEL`: optional; defaults to `gemini-3.5-flash-lite`.
- `CORS_ORIGINS`: the exact HTTPS frontend origin, such as `https://app.example.com`.
- `AUTH_COOKIE_SECURE`: `true`.

Use HTTPS for both services and preferably assign them subdomains of the same registrable domain (for example, `app.example.com` and `api.example.com`) so the existing `SameSite=Lax` session cookie works reliably in browsers. Keep `DATABASE_URL` and `GOOGLE_API_KEY` only in the backend environment. Do not run Alembic or any DDL as part of deployment; the app connects to the five existing Supabase tables without creating or changing schema.

To run the backend tests locally from `backend/`:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
