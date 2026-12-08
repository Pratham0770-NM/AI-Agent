# BearX Production-Readiness Review

**Review date:** 2026-12-06  
**Scope:** Repository source, local browser execution, and isolated tests only. No configured database or Gemini API was contacted. The report at [`SECURITY_PERFORMANCE_REPORT.md`](SECURITY_PERFORMANCE_REPORT.md) was read in full and its source claims were rechecked.

## Assessment

**Not ready for production as currently configured.** The Markdown renderer passed the browser XSS probes, and local backend tests passed. However, the page executes mutable third-party JavaScript on the authenticated application origin; rate limiting is not coordinated across workers and may not identify clients correctly behind a proxy; and production database/provider capacity and security settings remain unverified.

## Findings

### Critical

None found in the repository-only review.

### High

1. **Third-party runtime scripts execute in the BearX origin.** [`index.html`](../index.html:17) loads Tailwind from `cdn.tailwindcss.com` and Highlight.js from cdnjs; the Highlight.js stylesheet and Google Fonts are also external ([`index.html`](../index.html:18)). The Tailwind script is not a pinned build artifact, and executable scripts have no Subresource Integrity attribute. The static headers in [`netlify.toml`](../netlify.toml:7) do not set a Content-Security-Policy. A compromised or changed script could run with the page's origin privileges and interact with authenticated UI/API data. During the local browser run, the browser's resource list confirmed requests to these configured CDN/font origins.
   - **Recommended action:** Bundle/self-host the runtime assets, pin exact versions, and add an appropriate CSP (including handling the page's inline scripts). Do not rely on SRI/CSP until compatible hashes/nonces and the production response headers are verified.
   - **Status:** Not fixed. A bundling/CSP change would be a larger frontend change and was not made during this audit.

### Medium

1. **Rate limiting is process-local and proxy identity is deployment-dependent.** [`rate_limit.py`](app/middleware/rate_limit.py:20) stores counters in a Python object; separate limiter instances each accept the same client's first request in a local test. There is no shared store. The middleware keys requests from the ASGI peer address ([`rate_limit.py`](app/middleware/rate_limit.py:77)), while the Docker command enables Uvicorn proxy headers without setting a deployment-specific trusted proxy list ([`Dockerfile`](Dockerfile:18)). A multi-worker/replica deployment multiplies limits; a proxy not configured as trusted can cause all proxied users to share one bucket.
   - **Recommended action:** Enforce coordinated per-IP and per-account limits at a trusted gateway or shared limiter; set and verify proxy trust boundaries at deployment. Do not trust arbitrary forwarded headers.
   - **Status:** Unresolved; deployment ingress configuration is outside this repository.

2. **Worker-local state affects conversations and uploaded PDFs.** LangGraph uses [`MemorySaver`](app/agent/graph.py:12), and PDF context is stored in module memory ([`pdf_reader.py`](app/services/pdf_reader.py:31)). State is not shared across worker processes and disappears on restart. The README documents restart loss, but a multi-worker deployment can route a follow-up to a worker that does not own the active checkpoint/document.
   - **Recommended action:** Before scaling horizontally, use a shared/persistent checkpointer and shared document storage, or constrain the service to one worker and document the availability trade-off.
   - **Status:** Unresolved; not tested with multiple Uvicorn workers.

3. **Database pool sizing and PostgreSQL performance are not validated for deployment.** [`database.py`](app/database.py:30) enables `pool_pre_ping` and a 10-second PostgreSQL connect timeout but leaves `pool_size`, `max_overflow`, and pool wait timeout at SQLAlchemy defaults. Offline inspection of the constructed PostgreSQL engine showed `QueuePool` size 5, max overflow 10, and a 30-second wait per process (up to 15 connections/process). No PostgreSQL URL was used and no PostgreSQL latency or query plan was measured. In addition, [`get_conversation_context`](app/services/postgres.py:396) loads all messages and all matching request-activity rows for a user; [`_request_activity`](app/services/postgres.py:349) loads matching activity rows and scans them in Python. These costs grow with conversation/account history.
   - **Recommended action:** Validate connection budgets against the actual database/pooler and worker count; measure query plans and large-history latency before production load. Bound or paginate model history and avoid loading all request activity on every chat as volume grows.
   - **Status:** No database URL change was made. PostgreSQL-specific behavior remains unverified.

4. **Provider quota and output-cost controls are not demonstrated.** The Gemini client now has a timeout and retry bound ([`gemini.py`](app/services/gemini.py:6)), but no explicit `max_output_tokens`, per-user usage budget, or provider quota enforcement is configured. Chat input is bounded and PDF text is capped, but a per-IP request limit is not a provider-cost budget. No Gemini request was sent.
   - **Recommended action:** Set provider-side quotas/alerts and an application output-token/user budget appropriate to the product. Confirm limits in the deployment account.
   - **Status:** Unresolved; provider account settings were not inspected.

### Low

1. **Security headers are incomplete for the API and static frontend.** A local API response had no CSP, HSTS, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, or `Permissions-Policy`. [`netlify.toml`](../netlify.toml:7) adds four of these to static pages, but not CSP or HSTS. A hosting proxy may add headers, but that was not verified.
   - **Recommended action:** Configure headers at the deployed edge/API ingress. HSTS should only be enabled for an HTTPS-only deployment; create a CSP compatible with the self-hosted/bundled frontend assets.
   - **Status:** Not changed in this audit.

2. **Secure cookies require an explicit production setting.** [`auth_cookie_secure`](app/config.py:62) defaults to `false`; [`auth_routes.py`](app/api/auth_routes.py:33) uses that value for the session cookie. The README says to set `AUTH_COOKIE_SECURE=true`, but deployed environment settings were not inspected.
   - **Recommended action:** Verify `AUTH_COOKIE_SECURE=true` and HTTPS at both edge and API for production.
   - **Status:** Deployment configuration unknown.

3. **FastAPI interactive docs remain enabled by default.** [`main.py`](app/main.py:16) does not disable `/docs`, `/redoc`, or `/openapi.json`. This exposes API metadata, not credentials, but can increase production endpoint discoverability.
   - **Recommended action:** Decide whether API docs should be disabled or access-controlled in production.
   - **Status:** Not changed.

4. **PDF parsing is bounded but not isolated.** [`pdf_reader.py`](app/services/pdf_reader.py:12) caps size, page count, and extracted text, and validates with PyMuPDF. Parsing still occurs in the application process, with no malware scanning or process-level CPU/memory isolation. Existing malformed/encrypted/oversized cases pass, but this is not a hostile-PDF fuzz or resource-exhaustion certification.
   - **Recommended action:** For public uploads, consider isolated parsing and request CPU/memory limits; keep the existing byte/page/text caps.
   - **Status:** No malicious corpus or long-duration parser stress test was run.

## Production-readiness checklist

| Area | Status | Evidence / remaining work |
|---|---|---|
| Browser XSS | **Passed for tested renderer cases** | Real local page renderer kept HTML, SVG, fenced HTML, and `javascript:` Markdown payloads inert. This is not a full browser/fuzzer audit. |
| Authentication/session | **Mostly passed; deployment check required** | PBKDF2-HMAC-SHA256 at 600,000 iterations; random session token hash stored server-side; HttpOnly and SameSite=Lax cookie; revoke-on-logout. Verify Secure cookie setting and HTTPS in deployment. |
| Authorization | **Passed in local tests** | Unauthenticated APIs reject requests; conversation ownership is checked; public profile omits role/admin fields. |
| CSRF / Origin | **Fixed and retested** | State-changing requests with an unlisted `Origin` now return 403; the session remains valid. Missing-Origin non-browser requests are still accepted. |
| SQL injection | **No issue observed** | ORM/bound parameters are used; the raw advisory-lock query binds the email. The local SQL-like email probe was rejected before lookup. PostgreSQL was not contacted. |
| Rate limiting | **Single-process behavior passed; production gap** | 10 login/min, 10 register/min, 30 chat/min, 10 upload/min, 120 other/min. Not shared across workers or replicas; proxy identity requires deployment verification. |
| PostgreSQL / transactions | **Code reviewed; not integration-tested** | QueuePool defaults and commit/rollback scope were inspected. No production URL changes or database connection attempts were made. Pool capacity/query plans need a staging PostgreSQL test. |
| Gemini key/errors/timeouts | **Partially passed** | Key is read from server environment and is not included in health output. Timeout now 120 seconds, max retries 1; provider call, quotas, output costs, and deployment secrets were not tested. |
| File upload | **Local checks passed, parser isolation unverified** | Auth, size, malformed/encrypted/textless PDFs, and extraction covered in the isolated unit suite. PyMuPDF runs in-process. |
| CORS / headers | **CORS passed; headers incomplete** | Allowed local origins and denied unlisted CORS origin tested. API security headers were absent in local response; deployed edge behavior unknown. |
| Sensitive data / logs | **No exposure observed locally** | Database exception logs contain exception type only; health does not reveal the API key. Static build staging contained only the allowlisted frontend files. Deployment logs/secrets were not inspected. |
| Concurrency / sustained load | **Smoke test only** | Eight simultaneous registrations succeeded; 32 concurrent unauthenticated requests returned 401. No sustained authenticated workload, multi-worker run, or production capacity test. |
| Frontend/backend errors | **Improved; partial validation** | Database failures return generic 503; Gemini errors map to generic 502 categories. A persistence failure previously produced 503 then a permanently pending 409; this was fixed and retested. Real provider/network failure modes were not exercised. |
| Dependency reproducibility | **Needs production validation** | [`requirements.txt`](requirements.txt:1) uses version ranges and no lockfile was found in the inspected backend tree. Resolve and scan a reproducible deployment lock before release. |

## Fixes made and retest evidence

1. **Cross-origin state changes:** Added an Origin allowlist check for POST/PUT/PATCH/DELETE. Before the fix, a local cookie-authenticated logout with an untrusted Origin returned 200 and revoked the session. After the fix, the same request returns 403 and `/auth/me` remains authenticated. The PDF upload path is also rejected before parsing. Retest: `test_untrusted_origin_cannot_change_cookie_authenticated_state`.
2. **Chat persistence recovery:** Reproduced an assistant-message persistence exception returning 503 followed by a same-ID retry returning 409 (“already being processed”). The route now marks the request failed when possible, and pending requests older than ten minutes can be reclaimed after an outage. Retests: `test_chat_can_retry_after_assistant_response_persistence_failure` and `test_expired_pending_chat_can_be_reclaimed`.
3. **Gemini request bounds:** Local package inspection showed `timeout=None` and `max_retries=6` defaults. The client now specifies a 120-second timeout and one retry. Retest verifies constructor arguments only; no provider call was made.
4. **Previously reported workspace task issue:** Automatic tasks remain disabled; `test_editor_tasks_require_manual_start` verifies settings and task definitions.

## Validation results

- `python -m compileall -q app tests`: passed.
- `python -m unittest discover -s tests -v`: **28 tests passed** using isolated/in-memory or temporary SQLite.
- `git diff --check`: passed.
- Local smoke measurements from the test run: SQLite `SELECT 1` median 0.15 ms / p95 0.22 ms; `/health` median 26.39 ms / p95 49.79 ms / max 131.28 ms; eight concurrent registrations 2.30 seconds; 32 concurrent unauthorized requests returned 401. These are local-only measurements, not production SLO or capacity evidence.
- Static build staging test copied only the allowlisted frontend files; no backend, `.env`, or SQLite paths were published.
- Browser test ran on `127.0.0.1`. **The page automatically requested its configured Tailwind, Highlight.js, and Google Fonts resources from their external CDNs. No test payload, credentials, or production data were sent to those hosts.** This observed dependency is recorded as the High finding above.

## Explicitly not verified

No live PostgreSQL, reverse proxy, multi-worker/replica, Gemini API, hosting environment, or production secrets were used or inspected. Sustained authenticated load, quota behavior, hostile-PDF fuzzing, and production HTTPS/header configuration remain to be tested in an isolated staging deployment.
