# Module 5 — Authentication and RBAC

## 1. Purpose

Identify every user, decide what each may see and do, and make those decisions consistent across the UI, the API,
ResolveIQ and the MCP server.

## 2. Problem it solves

Operations data mixes internal and partner-confidential information. Partners must see only their own data;
viewers must not change anything; AI must never hold more rights than the person using it.

## 3. How it works

- **Sign-in** (`POST /api/v1/auth/login`, OAuth2 password form): the account is looked up; unknown, disabled and
  service accounts get the same generic error (and a dummy hash check, so timing does not reveal existence). After
  `FORGEOPS_MAX_FAILED_LOGINS` (5) failures the account is locked for `FORGEOPS_LOCKOUT_MINUTES` (15). Success
  returns a JWT (HS256; `iss=forgeops`, `aud=forgeops-api`, `exp`, unique `jti`) valid for
  `FORGEOPS_JWT_EXPIRE_MINUTES` (60). Passwords are hashed with Argon2id and re-hashed when parameters change.
- **Every request** decodes the token, rejects revoked `jti`s (logout denylist) and builds a `Principal`
  (user id, role, partner scope, source UI/API).
- **Authorisation**: endpoints declare `require(Permission.X)`; the dependency audits every denial
  (`authz.denied`) and returns `403` with the required permission. Services apply finer rules (partner scope,
  human-only actions, ownership of partner queries).
- **Logout** stores the token's `jti` until it expires; expired denylist rows are purged.
- **Service account** `svc.resolveiq-mcp` (TECHNICAL_ANALYST, cannot sign in) is the identity of MCP tool calls.

## 4. Internal components

`security/passwords.py` (Argon2id, policy), `security/tokens.py` (JWT), `security/rbac.py` (permissions, role
matrix, `Principal`), `security/auth_service.py` (login, token authentication, logout, user management),
`api/deps.py` (dependencies), `api/routers/auth.py`, `api/routers/admin.py`, `ui/views/login.py`,
`ui/views/settings.py`.

## 5. Input and output

Input: credentials, bearer tokens, admin user-management requests. Output: tokens, `/auth/me` (user, role,
partner, permissions), 401/403 responses, audit entries.

## 6. Database dependencies

`users` (CHECK: a partner viewer must have a partner), `revoked_tokens`, `audit_logs`. The read-only role cannot
read `users.password_hash`, `users.email` or `revoked_tokens`.

## 7. API dependencies

`/api/v1/auth/login`, `/auth/logout`, `/auth/me`, `/api/v1/admin/users` (GET, POST, PATCH), `/admin/roles`.

## 8. Interaction with other modules

Every router depends on it; every service receives the `Principal`; the UI builds its navigation from
`/auth/me` permissions; the audit framework records the actor and source of everything.

## 9. Important business rules — the role matrix

| Permission | Admin | Technical analyst | Operations viewer | Partner viewer |
|---|:-:|:-:|:-:|:-:|
| `dashboard:read` | ✔ | ✔ | ✔ | ✔ (own partner) |
| `manufacturing:read` | ✔ | ✔ | ✔ | ✔ (own partner) |
| `incidents:read` | ✔ | ✔ | ✔ | ✔ (own partner, no internal notes) |
| `incidents:write` | ✔ | ✔ | – | – (may raise PARTNER_QUERY only) |
| `rca:read` | ✔ | ✔ | ✔ | – |
| `rca:write` | ✔ | ✔ | – | – |
| `rca:approve` | ✔ | – | – | – |
| `dq:read` | ✔ | ✔ | ✔ | ✔ (own partner) |
| `dq:run` | ✔ | ✔ | – | – |
| `dq:manage` | ✔ | ✔ | – | – |
| `partnersync:read` | ✔ | ✔ | ✔ | ✔ (own partner) |
| `partnersync:ingest` | ✔ | ✔ | – | – |
| `partnersync:reprocess` | ✔ | ✔ | – | – |
| `partnersync:schema_manage` | ✔ | – | – | – |
| `reconciliation:read` | ✔ | ✔ | ✔ | ✔ (own partner) |
| `reconciliation:run` | ✔ | ✔ | – | – |
| `sqllab:catalog` | ✔ | ✔ | ✔ | – |
| `sqllab:adhoc` | ✔ | ✔ | – | – |
| `resolveiq:use` | ✔ | ✔ | – | – |
| `kb:read` | ✔ | ✔ | ✔ | ✔ |
| `audit:read` | ✔ | – | – | – |
| `settings:manage` | ✔ | – | – | – |
| `users:manage` | ✔ | – | – | – |

Additional rules: RESOLVED/CLOSED transitions only by humans; RCA approval only by administrators (separation of
duties: the author cannot approve); password policy 12+ characters with three of lower/upper/digit/symbol.

## 10. How to use it

Sign in on the start page; sign out from the sidebar. Administrators manage users (create, change role, disable,
reset password, unlock) and SLA policies in **System Settings**. API clients use the *Authorize* button in Swagger
or `Authorization: Bearer <token>`.

## 11. Example workflows

- Lockout: five wrong passwords → `account_locked` even with the right password → admin unlocks → sign-in works.
- Partner scoping: `partner.acw` lists tickets → only ACW; opens an NDS ticket number → 404 (existence not revealed).
- Revocation: logout → the same token gets 401 immediately.

## 12. Relevant implementation files

`forgeops/security/**`, `forgeops/api/deps.py`, `forgeops/api/routers/{auth,admin}.py`. Tests:
`tests/unit/test_security_primitives.py`, `tests/integration/test_auth_rbac_audit.py`.
