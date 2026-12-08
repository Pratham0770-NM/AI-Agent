# BearX Security and Performance Test Report

**Date:** 2026-12-06  
**Scope:** Local code and isolated test fixtures only. No production database, Gemini service, or external target was contacted.

## Findings

| # | Severity | File | Lines | Vulnerability | Confidence |
|---|----------|------|-------|---------------|------------|
| 1 | 🟡 MEDIUM | [`.vscode/settings.json`](../.vscode/settings.json), [`.vscode/tasks.json`](../.vscode/tasks.json) | settings: 4; tasks: 8-20, 42-54 | Workspace settings allowed automatic folder-open tasks, which launched repository PowerShell scripts with execution-policy bypass. | 8/10 |
| 2 | 🟡 MEDIUM | [`main.py`](app/main.py), [`rate_limit.py`](app/middleware/rate_limit.py) | 28; 10-13, 65-91 | API requests had no application-level throttling, allowing repeated login attempts and unbounded per-client chat/upload requests. | 8/10 |

### Fixes and retests

1. **Workspace task execution:** Disabled automatic tasks and removed both `folderOpen` triggers. Tasks remain manually available in VS Code. Automated configuration retest passed: `test_editor_tasks_require_manual_start`. A live VS Code workspace reopen was not performed.
2. **API throttling:** Added bounded, process-local per-client limits: login 10/minute, registration 10/minute, chat 30/minute, PDF upload 10/minute, and 120/minute for other routes. Over-limit responses return HTTP 429 and `Retry-After`. Retest passed: ten login attempts were accepted by the limiter and the eleventh returned 429. This is not a distributed limiter; production deployments with multiple workers or reverse proxies need a shared gateway limit.

## Requested test areas

| Area | Result and evidence | Fix / retest |
|---|---|---|
| 1. SQL injection | A SQL-like login email was rejected with HTTP 422 before account lookup. No production database was queried. | Passed in `test_sql_injection_payload_and_unauthorized_routes_are_rejected`. |
| 2. XSS | A test HTML payload returned as JSON string data from the mocked chat response. The frontend renderer uses DOM construction and text nodes, but an actual browser execution test was not run; client-side XSS is therefore only partially tested. | API transport retest passed in `test_chat_html_payload_is_returned_as_json_data`; do not treat this as a browser-level XSS guarantee. |
| 3. Authentication and sessions | Registration issued an HttpOnly, SameSite=Lax cookie; logout revoked it and subsequent `/auth/me` returned 401. The `Secure` cookie flag depends on `AUTH_COOKIE_SECURE`; production must set it to `true`. | Passed in `test_authentication_cookie_password_hash_and_revocation`; existing auth/session integration test also passed. |
| 4. Password hashing and validation | Stored registration password was not plaintext, matched the PBKDF2-SHA256 verification path, and rejected an incorrect password. Short and letter-only passwords returned HTTP 422. | Passed in the authentication and password-validation tests. |
| 5. API rate limiting | After the change, ten login requests passed the limiter and the next request returned HTTP 429 with `Retry-After`. | Passed in `test_login_rate_limit_returns_429_and_retry_after`. Process-local only. |
| 6. Unauthorized API access | Unauthenticated profile, conversation-list, and chat requests returned HTTP 401. Existing tests also verify cross-user conversation isolation. | Passed in the new security tests and existing persistence tests. |
| 7. CORS | An unlisted origin received no `Access-Control-Allow-Origin`; existing tests confirmed the configured local frontend origins and credentialed preflight behavior. | Passed in `test_cors_denies_unlisted_origin_and_health_does_not_expose_secrets` and `test_local_frontend_cors_allows_required_origins_methods_and_headers`. |
| 8. Sensitive information exposure | `/health` exposed a configuration boolean but not a test Gemini key. No credentials or database URLs were printed by the test run. | Passed for the tested health response. Production logs and deployment environment were not inspected. |
| 9. File upload security | Existing isolated tests covered unauthenticated upload rejection, size limit (413), malformed/empty/encrypted/textless PDFs, and valid multi-page extraction. | Passed in the PDF reader API tests. |
| 10. Gemini API key protection | The key is read from backend environment configuration; the health response did not echo a test key. No Gemini request was sent. | No key exposure observed in the tested response. Actual deployed secret handling was out of scope. |
| 11. Database connection performance | On temporary local SQLite, `SELECT 1` latency was median 0.14 ms, p95 0.21 ms. This does not represent PostgreSQL/Supabase latency. | Passed the local measurement in `test_health_response_time_with_isolated_sqlite_database`. |
| 12. Multiple simultaneous users | Eight simultaneous registrations completed successfully in 1.87 seconds using temporary SQLite. | Passed in `test_concurrent_users_and_heavy_unauthorized_requests`; this is a small local concurrency check, not a capacity limit. |
| 13. Frontend loading performance | Ten loopback static fetches of `index.html` (138,238 bytes) had median 4.52 ms and p95 286.32 ms. No browser rendering, CDN, or real network timing was measured. | Static transfer check passed in `test_frontend_static_transfer_performance_on_loopback`. |
| 14. API response times | On temporary SQLite and TestClient, `/health` latency was median 12.44 ms, p95 17.31 ms, max 20.46 ms. Gemini-backed chat latency was not measured. | Passed in `test_health_response_time_with_isolated_sqlite_database`. |
| 15. Error handling under heavy requests | Thirty-two simultaneous unauthenticated conversation requests all returned the expected 401; no 5xx occurred. This did not stress Gemini, PostgreSQL, or sustained high throughput. | Passed in `test_concurrent_users_and_heavy_unauthorized_requests`. |

## Validation summary

- Baseline before changes: 14 existing tests passed.
- After changes: `python -m compileall -q app tests` passed; all 24 tests passed.
- `git diff --check` reported no whitespace errors.
- Tests used temporary or in-memory SQLite databases. The repository's local SQLite data, configured PostgreSQL database, and Gemini API were not used.

## Limitations

These are local functional and smoke-performance results, not a production penetration test or capacity certification. Browser-executed XSS, real PostgreSQL performance, Gemini response timing, distributed rate limiting, and large sustained-load behavior remain unverified.
