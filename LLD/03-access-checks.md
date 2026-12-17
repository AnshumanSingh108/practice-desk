# 3. Access checks

All authorisation lives in `backend/app/tenancy/guard.py` (plus `documents/access.py`, which is a thin wrapper). Routes
never decide access themselves; they call the guard first, **before** touching data or the cache.

## Roles

| Role | Scope |
|---|---|
| `owner` | everything in their firm; created by sign-up |
| `admin` | everything in their firm; added by an owner/admin |
| `accountant` | only clients they are **assigned** to |
| `client_user` | only clients they are **assigned** to (e.g. the client's own contact) |

A user can be a member of a firm only through `firm_members`, created by sign-up (new firm) or by an owner/admin adding
them. There is no self-service join, no invite-by-link and no way to name another firm in a request.

## Guard functions

| Function | Rule | Failure |
|---|---|---|
| `require_firm_member(user, firm)` | `firm_members(firm, user)` exists | 404 |
| `require_firm_admin(user, firm)` | member **and** role ∈ {owner, admin} | 404 if not a member, **403** if a member without admin rights |
| `require_client_access(user, client)` | client exists, caller is a member of the client's firm, and (role is admin **or** `client_assignments(client, user)` exists) | 404 |
| `accessible_clients(user, firm)` | admins: all clients in the firm; others: join through assignments | – |
| `load_document(user, document)` | document exists and `require_client_access(document.client_id)` | 404 |

## Decision table (what each caller gets for a client workspace C in firm A)

| Caller | List/open C's documents, extraction, page images | Upload | Search / chat | Add client, add member, assign |
|---|---|---|---|---|
| Owner/admin of A | ✔ | ✔ | ✔ | ✔ |
| Accountant of A **assigned** to C | ✔ | ✔ | ✔ | 403 |
| Accountant of A **not assigned** to C | **404** | **404** | **404** | 403 (404 for C-scoped routes) |
| Client user assigned to C | ✔ | ✔ | ✔ | 403 |
| Member of firm B | **404** | **404** | **404** | **404** |
| Anonymous | 401 | 401 | 401 | 401 |

404 rather than 403 is deliberate: a guessed id behaves exactly like an id that does not exist.

## Where each route applies the guard

| Route family | Guard call |
|---|---|
| `/firms/{id}/…` | `require_firm_member` / `require_firm_admin` |
| `/clients/{id}/…` (documents, search, chat, sessions, assignments) | `require_client_access` |
| `/documents/{id}…` (document, retry, extraction, pages, images) | `load_document` |
| chat with `document_id` | `require_client_access(client)` **then** the document must belong to the same client (else 404) |
| chat session routes | client access **and** `session.user_id == caller` **and** `session.client_id == path client` (else 404) |

## Defence in depth below the routes

* Retrieval SQL always has `chunks.client_id = :cid AND documents.client_id = :cid AND documents.status = 'ready'`; a
  bug in a route could not widen it, because the client id comes from the already-checked path.
* The answer cache key contains `firm_id` and `client_id`, and a hit is re-verified against `row.client_id`.
* Chat history is private to its author even from firm owners.
* File storage paths are `firm/client/sha256` and are only reachable through endpoints that call the guard; there is no
  static file serving of uploads.
* Cookies are `httpOnly`, `SameSite=Lax`, `Secure` when `COOKIE_SECURE=true`. Passwords are bcrypt-hashed.

## Tests that enforce this

`backend/tests/test_access.py`, `test_search.py` (cross-workspace chat/search/session/scope), and the
`tenant_isolation` and `no_cross_client_answers` checks in `eval/` (30+ requests across firms, unassigned members,
client users and anonymous callers, including a chat session id replayed in another workspace).
