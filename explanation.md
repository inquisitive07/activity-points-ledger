# Activity Points Ledger — Technical Implementation Explanation

This document describes what is **actually implemented in the repository today** (branch `database-integration`, updated 2026-12-26). It was written by reading the code, not the plan. Where the code differs from `CLAUDE.md`, that is called out in [Section 13](#13-deviations-gaps-and-stale-documentation).

---

## 1. What exists

| Part | Location | Stack | State |
|---|---|---|---|
| Backend API | `vtu-backend/` | FastAPI, SQLAlchemy 2, Alembic, PostgreSQL 16, PaddleOCR | Implemented through CLAUDE.md phases 1–15, except PDF reports (see §13) |
| Frontend | `vtu-ledger/` | React 18, Vite 5, Tailwind 3, React Router 6, Lucide | All role screens call the real API |
| Spec | `CLAUDE.md`, `activity_points_DBMS.pdf` | — | Authority for schema and rules |
| Backup | `vtu-ledger-git-backup/` | a bare git copy of the early frontend | Not part of the app |

```
Browser (React SPA, :5173)
   │  fetch + Bearer JWT (sessionStorage)
   ▼
FastAPI (uvicorn)  ──►  routers/  ──►  services/  ──►  SQLAlchemy ──►  PostgreSQL 16
   │                      │              │                              (14 tables, 1 view,
   │                      │              │                               trigger, partial index)
   │                      │              ├──► app/storage  (private local files)
   │                      │              └──► app/ocr      (PaddleOCR → rows → validation)
   └── middleware: BodySizeLimit, CORS
```

---

## 2. Backend layout and layering

```
app/
  main.py          app assembly: middleware, routers, /health
  config.py        pydantic-settings (env-driven)
  db.py            engine, session factory, naming convention, write_transaction()
  models.py        14 tables + student_point_summary view mapping
  schemas.py       Pydantic request/response models
  security.py      bcrypt + JWT
  deps.py          get_auth / get_current_user (per-request account reload)
  permissions.py   role guards + object-level SQL scopes
  audit.py         audit() helper, snapshot(), client_ip()
  ratelimit.py     login brute-force guard
  bodylimit.py     streaming body-size ASGI middleware
  routers/         HTTP only: auth, students, events(+clubs), claims(requests), documents, ledger, ocr, audit_log
  services/        business rules: request_workflow, events, students, documents, ocr
  ocr/             base (interface), paddle, table, validation, pipeline
  storage/         base (interface), local
```

The convention is consistent: **routers** parse input and open a `write_transaction`; **services** hold the rules, `flush()` but never `commit()`; the **permission scopes** are SQL conditions reused everywhere. Because services never commit, each business change and its audit rows land in one transaction.

### 2.1 `write_transaction` (`app/db.py`)

A context manager that commits on success and rolls back on any exception. An `IntegrityError` becomes HTTP 409 ("conflicts with data saved in the meantime") so constraint races (for example two concurrent awards for the same student/event) never leak database internals.

### 2.2 Naming convention

`db.py` defines a `NAMING_CONVENTION` (`pk_`, `fk_`, `uq_`, `ck_`, `ix_`). The Alembic migration spells out the same names, and `tests/test_schema_offline.py` checks that the models and the migration produce identical DDL, so they cannot drift.

---

## 3. Database

### 3.1 Schema (migration `alembic/versions_v2/v2_0001_baseline_14_tables.py`)

`alembic.ini` points `version_locations` at `alembic/versions_v2`. The older UUID-schema migrations in `alembic/versions/` (`0001`, `0002`) are kept for history only and are **not** run.

The baseline creates the 14 tables from CLAUDE.md §5 (lowercase singular names): `department`, `student`, `user_account`, `point_requirement`, `club`, `event`, `document`, `ocr_batch`, `ocr_record`, `point_request`, `point_request_document`, `point_ledger`, `point_ledger_document`, `audit_log`. Status domains are `VARCHAR` + `CHECK` (not native enums). The `models.py` `one_of(column, StrEnum)` helper builds those CHECK expressions from Python enums, so the code and the database share one list of allowed values.

Constraints that go beyond plain column checks:

| Constraint | Table | What it enforces |
|---|---|---|
| `role_association` | `user_account` | Exactly the association column for the role is set (STUDENT→`student_usn`, HOD→`department_code`, CLUB_LEAD→`club_id`, DEAN→none) |
| `correction_link` | `point_request` | `request_type = 'CORRECTION'` ⇔ `correction_of_ledger_id IS NOT NULL` |
| `rejection_comment` | `point_request` | A `REJECTED` row has a non-blank comment from the Dean (if decided) or the club reviewer |
| `source_consistency` | `point_ledger` | `BULK_APPROVAL` ⇒ OCR batch set, request NULL; `INDIVIDUAL_CLAIM` ⇒ request set, batch NULL; `MANUAL_CORRECTION` ⇒ `supersedes_ledger_id` set |
| `ux_point_ledger_one_active_award` | `point_ledger` | **Partial unique index** on `(usn, event_id) WHERE status = 'ACTIVE'` |
| `current_semester` | `student` | `BETWEEN 1 AND 8` (owner-approved) |
| FK `student.entry_type → point_requirement.entry_type` | `student` | Required points are looked up, never copied |

Later migrations: `v2_0002` lets a new-activity claim name an unregistered event (`point_request.claimed_event_name`, with `event_id` empty until the Dean links one); `v2_0004` adds the `DISCARDED` batch status; `v2_0003` adds `student.admission_number` (unique, nullable) and makes the four foreign keys to `student.usn` `ON UPDATE CASCADE`.

**Two IDs.** A student may have a VTU USN, a college admission number, or both. `app/student_ids.py` is the single lookup (USN or admission number, exact match) used by login, OCR matching, the Dean's selection, search and import. Until the USN is issued `student.usn` holds the admission number; `services/students.assign_usn` (Dean, audited) replaces it and the cascade carries the account, requests, awards and OCR records along.

### 3.2 View `student_point_summary`

A real SQL view (not a 15th table): `student` JOIN `point_requirement`, LEFT JOIN `point_ledger` filtered to `status = 'ACTIVE'`. `earned_points = COALESCE(SUM(...), 0)` so students with no awards get 0, `remaining_points = GREATEST(required - earned, 0)`, `target_reached = earned >= required`. Earned is not capped. The API reads it through `sps` in `routers/students.py`; no total is stored anywhere.

### 3.3 Append-only audit

A plpgsql function `audit_log_immutable()` and a `BEFORE UPDATE OR DELETE` trigger on `audit_log` raise an exception, so the audit trail cannot be edited even by application bugs.

### 3.4 Environments

`docker-compose.yml` runs:

- `db` — `postgres:16-alpine`, host port **5433** (5432 on the Mac is a separate Homebrew server).
- `api` — built from the `Dockerfile` for the machine's own architecture (PaddlePaddle 3.2.2 has a Linux ARM wheel, so it runs natively on Apple Silicon), used to build the image. Its own port 8001 and database are no longer used.
- Volumes: `pgdata`, `storage` (uploads), `paddle_models` (OCR model cache).

`docker-compose.frontend.yml` adds `api-frontend` on port **8002**, the API the website uses. `./start.sh` starts it on `vtu_ledger_main` (volume `storage_main`, settings `.env.main`), with its own JWT secret and limited database account. `scripts/seed_main.py` fills that database once: the real students and clubs, and limited sample activity made through the application's own services and marked internally. `reset_data.sh` returns it to that state after a backup. The earlier databases `vtu_ledger_real` and `vtu_ledger_frontend` are kept unchanged. `backup.sh` and `restore.sh` cover databases and files.

### 3.5 Seed data

`scripts/seed.py` is idempotent (each row is looked up by natural key and inserted only if missing; one transaction). It loads 9 departments, the 100/75 requirements, students, clubs, events, 13 fictional accounts (bcrypt-hashed with per-account salts, **automated tests only**), requests, awards, documents (real small PDFs written to storage with computed hashes), an OCR batch and audit rows. `scripts/rvce_correction.py` converts older seeded data to RVCE-style USNs (dry-run by default).

---

## 4. Authentication and authorization

### 4.1 Login (`routers/auth.py`, `security.py`)

- Email is lower-cased; a rate-limit key `email|ip` allows 5 failures per 5 minutes (`ratelimit.py`, in-memory, per process).
- `verify_password` runs bcrypt even when the account does not exist (against a precomputed dummy hash), so response time does not reveal which emails exist.
- Outcomes are audited: `LOGIN`, `LOGIN_FAILED` (the typed email is recorded only if it names a real account, so a password typed into the email box never reaches the log), `LOGIN_REJECTED` (disabled account → 403).
- The JWT is HS256 with claims `sub` (email), `role` (informational), `iat`, `exp`, `jti`. Lifetime defaults to 480 minutes. A `pwd` claim (a fingerprint of the password hash) ends older sessions when the password changes. `main.py` refuses to start if `JWT_SECRET` is the default or too short.

### 4.2 Per-request identity (`deps.py`)

The token only says *who*. `get_auth` reloads the `user_account` row on every request, so role and `account_status` always come from the database: disabling an account takes effect immediately (401), and the role in the token is never trusted.

**Logout / revocation:** `POST /auth/logout` writes an `audit_log` row `LOGOUT` carrying the token's `jti`. `get_auth` rejects any token whose `jti` has a LOGOUT row. Revocation is therefore durable across restarts with no separate token table.

### 4.3 Object-level authorization (`permissions.py`)

`require_roles(...)` gives the coarse 403 check. The important part is the **scopes**: SQL conditions (`student_scope`, `event_scope`, `request_scope`, `ledger_scope`, `document_scope`) that every query starts from, so filtering happens inside PostgreSQL. An object outside the caller's scope behaves exactly like one that does not exist (404), so IDs cannot be probed.

| Role | Students | Events | Requests / awards | Documents |
|---|---|---|---|---|
| STUDENT | self | all non-DRAFT | own | uploaded by self, or backing own request/award |
| CLUB_LEAD | none (no directory) | own club, all statuses | those on own club's events | tagged to own club's events, or backing those |
| HOD | own department | all (read-only) | students in own department | uploaded by / backing own-department students |
| DEAN | all | all | all | all, including soft-deleted |

`document_scope` is what makes vaults *logical views of one table*: the student, club, Dean and HOD vaults are the same `document` rows filtered by different conditions. A `storage_key` is never accepted as authorization.

---

## 5. Events and clubs (`services/events.py`, `routers/events.py`)

- Club leads create events for **their own club** (club id comes from the account, not the body); the Dean creates **non-club** events (`club_id` NULL). All events start as `DRAFT`.
- Lifecycle is strictly `DRAFT → PUBLISHED → COMPLETED → CLOSED`, one step at a time. Details are editable only in `DRAFT`/`PUBLISHED`.
- Every event row is locked `FOR UPDATE` before changes; create, update and status changes are audited with old/new values.
- `GET /clubs/accountability` (Dean) computes, per club, with a single `GROUP BY` and `COUNT(...) FILTER`: open club issues (`PENDING_CLUB`), pending-Dean issues (`PENDING_DEAN`) and decided issues (`APPROVED/REJECTED/RESOLVED`). Only `MISSING_FROM_LIST` and `CORRECTION` requests count (owner decision). Nothing is stored; there is no `open_issue_count` column.

---

## 6. Point request workflow (`services/request_workflow.py`)

### 6.1 State machine

```
create: club event → PENDING_CLUB;  non-club event → PENDING_DEAN
PENDING_CLUB → PENDING_DEAN | REJECTED | WITHDRAWN | RESOLVED
PENDING_DEAN → APPROVED     | REJECTED | WITHDRAWN | RESOLVED
APPROVED, REJECTED, RESOLVED, WITHDRAWN are terminal
```

All transitions go through `_move()`, which checks the `TRANSITIONS` table and an optional `stage` pin (the club may only act on `PENDING_CLUB`, the Dean only on `PENDING_DEAN`). Anything else is HTTP 409. `RESOLVED` is reachable only from the OCR commit; `WITHDRAWN` only by the requesting student.

### 6.2 Submission rules (`submit`)

- STUDENT only; the USN comes from the account, never the body.
- Student must be `ACTIVE` (allow-list `MAY_SUBMIT`); otherwise 403.
- Event must be visible (`event_scope`) **and** `PUBLISHED`/`COMPLETED` (`ACCEPTS_REQUESTS`); a `CLOSED` event is visible but returns 409.
- `MISSING_FROM_LIST` requires a club event.
- `CORRECTION` must reference the student's own `ACTIVE` award for the same event and claim a different number of points. Other types are refused if an `ACTIVE` award already exists for that student/event.
- Only one open request per student per event.
- The student row is locked `FOR UPDATE`, which serialises one student's concurrent submissions (and the OCR commit also locks these rows, see §9.4).

### 6.3 Reviews

`club_review` (VERIFY/REJECT) and `dean_review` (APPROVE/REJECT) lock the request row first, so two reviewers are serialised and the loser gets 409. Rejections require a comment (checked in code and by the `rejection_comment` CHECK).

### 6.4 Approval creates the award (`_award`)

Inside the Dean's transaction:

- **New activity:** verify no `ACTIVE` award exists, insert `point_ledger` with `source_type = INDIVIDUAL_CLAIM`, `source_request_id` set.
- **Correction:** lock the original award, check it is still the student's `ACTIVE` award for that event, set it to `SUPERSEDED` (values untouched), `flush()` to free the unique-index slot, then insert the new `ACTIVE` row with `source_type = MANUAL_CORRECTION`, `supersedes_ledger_id` and `source_request_id`.
- Audit rows: `LEDGER_AWARD_CREATED`, plus `LEDGER_AWARD_SUPERSEDED` for corrections, plus `REQUEST_APPROVED` — all committed with the request update or not at all.

---

## 7. Documents and private storage (`services/documents.py`, `app/storage/`)

### 7.1 Upload pipeline

1. **Authorize and pre-check:** role→allowed types (`UPLOADABLE`: student `CERTIFICATE/PHOTO/OTHER`; club lead `ATTENDANCE_SHEET/PHOTO/REPORT`, must tag an own-club event; Dean any; HOD none). The event tag must be inside the caller's `event_scope`.
2. **Validate content:** read with a size cap (10 MB → 413); the declared MIME must be PDF/JPEG/PNG **and** the file's magic bytes must agree (else 415). The stored MIME is the verified one.
3. **Server-side metadata:** SHA-256 and size are computed by the server; the display name is sanitised (no directory parts, control characters stripped, 255 max) and never used as a path; the storage key is `uploads/YYYY/MM/<uuid4hex><ext>`.
4. **Write file, then commit metadata.** If the file write fails, nothing touches the database. If the DB transaction fails, the just-written file is discarded. The only gap (crash between the two) leaves an unreachable, unreferenced file — never metadata without a file.

`BodySizeLimit` (`bodylimit.py`) is a pure ASGI middleware that rejects oversize bodies from `Content-Length` or while streaming chunked bodies, **before** FastAPI spools the multipart body — needed because the 10 MB service check would otherwise run too late. It sits inside CORS so the 413 still carries CORS headers.

### 7.2 Storage abstraction

`Storage` (ABC) has `put/open/exists/discard`. `LocalStorage` validates keys against a strict regex and verifies the resolved path stays under the root (symlink-safe), writes to a `0600` temp file, `fsync`s, then `os.link()`s into place (atomic, never overwrites), and `fsync`s the directory. This is the interface an S3-compatible backend would implement later.

### 7.3 Retrieval

`GET /documents/{id}/content` loads the `Document` through `document_scope` **first**, then streams the file with `Content-Type` = stored MIME, `X-Content-Type-Options: nosniff`, `Cache-Control: private, no-store`, and a safe `Content-Disposition`. `disposition=inline` supports the frontend preview.

### 7.4 Evidence links

- `POST /requests/{id}/documents` — the requesting student attaches their own `ACTIVE` document to their own *open* request.
- `POST /ledger/{id}/documents` — the award's student (own document) or the Dean links evidence to an `ACTIVE` award. These insert into the junction tables only; nothing here writes `point_ledger` or `point_request`, so **evidence can never create an award**. A student's document cannot be linked to another student's award.

### 7.5 Archive / delete

Both are status changes (`ACTIVE→ARCHIVED`, `ACTIVE|ARCHIVED→DELETED`), allowed to the uploader or the Dean. Deletion is blocked if the document backs an award, an open/approved/resolved request, or a non-FAILED OCR batch. The file is never physically removed except by `discard` after a failed upload.

---

## 8. OCR pipeline

### 8.1 Components

| File | Role |
|---|---|
| `ocr/base.py` | `Extractor` interface, `ExtractedRow`, `Extraction`, `ExtractionError` — the engine is replaceable |
| `ocr/paddle.py` | `PaddleExtractor`: PaddleOCR (PP-OCRv5 mobile det/rec models), loaded in the background at startup when `OCR_PRELOAD` is on; one document at a time, up to four of its pages at once, each on its own engine (`OCR_PAGE_WORKERS`); doubtful text is read a second time |
| `ocr/preprocess.py` | Rotation, skew, contrast, noise and size of each page before recognition |
| `ocr/roster.py` | Comparison with a reference roster, and the "possibly misread" suggestions |
| `ocr/usn_policy.py` | The approved ID formats, in one place |
| `ocr/table.py` | `rows_from_lines`: rebuilds table rows from positioned text lines |
| `ocr/validation.py` | USN matching, name/points/confidence/duplicate/event/club checks |
| `ocr/pipeline.py` | `process_batch`: background job and its failure handling |
| `services/ocr.py` | Dean review actions, retry, recovery and the ledger **commit** |

`app/ocr/__init__.py` exposes `get_extractor` / `get_ocr_session_factory` as FastAPI dependencies, so tests substitute a deterministic fake extractor without loading a model.

### 8.2 Table reconstruction (`table.py`)

PaddleOCR returns text lines with boxes. Lines on a page are grouped into visual rows (vertical centres within half the median line height) and sorted left to right. A row naming an ID column (`USN`, `SIN` or `Admission No`), `NAME` and `POINT` is the header; a list may have both ID columns; text above it is title text (kept for event/club detection); after it each row is split into tokens — first token the USN (if it has a digit), last the points (if it has a digit), the rest the name; an optional leading serial-number column is skipped. Later pages without a header continue the table. Rows that do not fit get a `structure_issue`; rows with neither USN nor points (signatures, footers) go to `unparsed_lines` in metadata. **Nothing is corrected** — raw values are kept and the row confidence is the lowest confidence among its cells.

**Second read (`paddle.py`).** Text read below 0.90 confidence, and ID-like text in no valid format, is cut out of a sharper rendering and recognised once more. The same text twice keeps the better confidence; a malformed ID may become a valid one; when two readings disagree on digits the first one and its low confidence stay, so the Dean checks it. Both readings are kept.

### 8.3 Batch life cycle

```
QUEUED → PROCESSING → REVIEW → COMMITTED | DISCARDED
              └────→ FAILED → (retry creates a NEW batch)
```

`POST /ocr/batches` (Dean) creates a `QUEUED` batch, commits, and schedules `process_batch` as a FastAPI background task. `process_batch`:

1. Claims the batch (`FOR UPDATE`, only if still `QUEUED`) and commits `PROCESSING` so the UI can show progress.
2. Reads the file through `Storage` and runs the extractor **outside any transaction** (it is slow).
3. In **one transaction** inserts every `ocr_record`, validates them, stores counts and `extracted_metadata` (JSONB: engine, title text, event check, batch problems), sets `REVIEW`, and audits. A failure rolls back all of it — a batch never has a partial record set.
4. On failure sets `FAILED` with a Dean-readable message (internal details only go to the log).

Rules: only signed point lists, only `ACTIVE` documents; no second batch while one is in flight; retry only from the document's latest `FAILED` batch (a retry is a new row, history is preserved). If a run is lost (e.g. API restart), the Dean can `mark-failed` after `OCR_STALE_MINUTES` (default 30); a late-finishing run then sees the batch is no longer `PROCESSING` and discards its result, so a stalled batch and its retry can never both produce records.

### 8.4 Matching and validation (`validation.py`)

- USN is only trimmed and upper-cased (no "O→0" guessing). Auto-match requires an approved format (`1RV24CS001` or `RVCE24BCS001`), confidence ≥ 0.90, and an exact registered student, by either ID. With two IDs on a row, one registered ID is enough; IDs of two different students are a conflict for the Dean. For unknown or malformed IDs the API suggests registered students that differ only by confusable characters; nothing is matched from a suggestion.
- Problems detected (each becomes a sentence in `validation_message`, mapped to a code by prefix for the UI): unexpected row structure, missing/invalid/unknown USN, USN known but low-confidence, missing name, name mismatch (order/case/accent/punctuation-insensitive), student not `ACTIVE` (warning), missing/invalid points (non-negative, ≤2 decimals, fits `NUMERIC(6,2)`), low confidence, duplicate row in the batch, possible duplicate award (student already has an `ACTIVE` award), and event/club mismatch against the document's tagged event (batch-level, applied to every row). Event/club names are *suggestions only* — nothing is ever created from OCR text.
- A record with no problems is `VALID`, otherwise `EXCEPTION`.

### 8.5 Dean review (`services/ocr.py`)

All actions require the Dean, lock the batch, and work only while it is in `REVIEW`:

- `correct` — the Dean may set `matched_student_usn`, `extracted_name`, `extracted_points`; `extracted_usn` and `raw_extraction` are never touched. Old and new values are audited.
- `confirm` — refuses without a matched student, points or an event tag, or if that student already has an `ACTIVE` award or another confirmed row in the batch. Warnings (name mismatch, low confidence…) may be confirmed over; the messages stay as review history.
- `accept` — one click beside the scanned row: selects the suggested student and confirms in one transaction. It stands in for a typed reason only for low confidence or a misread ID.
- The scanned row (`ocr/evidence.py`) is cut from the stored file, redrawn exactly as OCR saw it. If the saved positions do not land on text, the whole page is shown unmarked rather than a wrong row.
- Suggestions (`ocr/suggest.py`) allow swapped, missing or extra characters, ranked by how well the name agrees. They never match anyone by themselves.
- `services/ocr_review.py` holds reject with a reason (single and bulk), bulk reopen, re-check, adding a missed row, attaching an event, discarding, the points check, and late awards.
- `dismiss` (a reason is required), `reopen` (back through validation), and `confirm-valid` (confirm every currently `VALID` row in one step; it re-validates first and aborts if confirming would change other rows).
- After every action the batch's open records are **re-validated**, because one change can create or resolve a duplicate on another row; status changes this causes are listed in the audit entry.

### 8.6 The commit (`commit_batch`) — the only place OCR can touch the ledger

Everything runs in a single `write_transaction`. Lock order (the same prefix as the review actions, so they serialise instead of deadlocking): batch → document (share) → event (share) → records → students (share) → open `MISSING_FROM_LIST` requests → award inserts (guarded by the unique index).

Re-checked at commit time (nothing from earlier steps is trusted): batch is `REVIEW`; document is an `ACTIVE` signed list tagged to a non-`DRAFT` event; no earlier batch of the same document was `COMMITTED`; **no record is still `VALID`/`EXCEPTION`**; at least one is `CONFIRMED`; no confirmed student already has an `ACTIVE` award. Then for each confirmed record it inserts a `BULK_APPROVAL` `point_ledger` row (`source_ocr_batch_id` set), a `point_ledger_document` link to the signed list, an audit row, and marks the student's open `MISSING_FROM_LIST` requests for that event `RESOLVED` (with the batch/ledger ids recorded in the audit entry, since a bulk award has no `source_request_id`). Finally the batch becomes `COMMITTED` with a summary audit entry. Any failure rolls back the whole thing.

---

## 9. Auditing

`audit(db, user_email, action, entity_type, entity_id, old_values, new_values, request)` adds an `AuditLog` row to the caller's session, so it commits or rolls back with the change it describes. `snapshot()` produces JSON-safe dicts (points rendered as `"10.00"`). `entity_id` is `BIGINT NOT NULL` with no FK per the spec; entities without a numeric key (user accounts, student status changes) use sentinel `0` and carry identifiers in the JSON. IP addresses are stored only if the peer is a valid IP. Storage keys and file contents are never logged. `GET /audit` (Dean) filters by action, entity type/id and user, paginated.

Audited actions include login/logout, event create/update/status, request submit/withdraw/club-review/dean-review/resolve, ledger create/supersede, document upload/attach/link/archive/delete, student status change, and every OCR batch/record action.

---

## 10. API surface

| Area | Endpoints |
|---|---|
| Auth | `POST /auth/login`, `GET /auth/me`, `POST /auth/logout` |
| Students | `GET /students` (search, filters), `GET /students/{usn}` (summary + ledger), `POST /students/{usn}/status`, `…/assign-usn` (Dean), `/students/import/*` (Dean) |
| Reports | `GET /reports/students`, `/reports/requests` (Dean, HOD), `/reports/clubs` (Dean); CSV or Excel |
| Events / clubs | `GET/POST /events`, `GET/PATCH /events/{id}`, `POST /events/{id}/status`, `GET /clubs`, `GET /clubs/accountability` |
| Requests | `POST/GET /requests`, `GET /requests/{id}`, `POST …/withdraw`, `…/club-review`, `…/dean-review`, `…/documents` |
| Documents | `POST/GET /documents`, `GET /documents/{id}`, `GET …/content`, `POST …/archive`, `…/delete` |
| Ledger | `POST /ledger/{id}/documents` |
| OCR (Dean) | `POST/GET /ocr/batches`, `GET …/{id}`, `GET …/{id}/records`, `POST …/retry`, `…/mark-failed`, `…/confirm-valid`, `…/commit`, `PATCH /ocr/records/{id}`, `POST /ocr/records/{id}/accept|confirm|dismiss|reopen`, `GET …/{id}/image`, and the review actions listed in `API_INTEGRATION.md`; `POST /ledger/{id}/revoke` |
| Audit | `GET /audit` (Dean) |
| Health | `GET /health` |

CORS allows only the configured exact origins (a wildcard is refused at startup), methods GET/POST/PATCH/OPTIONS, headers `Authorization`/`Content-Type`, **no credentials** (the JWT is a header, not a cookie), and exposes `Content-Disposition`. `API_INTEGRATION.md` is the frontend-facing reference.

---

## 11. Frontend (`vtu-ledger/`)

### 11.1 Foundation

- **`api/client.js`** — one `fetch` wrapper: Bearer token from `sessionStorage`, JSON or `FormData` bodies, every non-2xx becomes an `ApiError` carrying the backend's `detail` (422 lists are flattened to readable text and per-field errors), a network failure is status 0, and a 401 on an authenticated call clears the token and notifies listeners. `api.blob` / `downloadDocument` fetch protected files with the header (an `<a href>` cannot send it) and save them via an object URL.
- **`context/AuthContext.jsx`** — session state. The user object always comes from `/auth/login` or `/auth/me`, never decoded from the token. On load it restores the session via `/auth/me`; `ready` gates routing. Logout revokes server-side before clearing locally.
- **`hooks/useApi.js`** — data loading with loading/error/`reload` and `AbortController` cancellation (late responses never overwrite newer state).
- **`hooks/usePoll.js`** — polls one request at a time with growing delay (2 s → 5 s for OCR), stops when the job ends or the component unmounts; used for OCR batches. `useNow` drives elapsed-time displays.
- **`App.jsx` / `nav.js`** — role-based routes behind a `Guard`; the guard is only UX, the backend is the real boundary. `ToastContext` surfaces errors/success.
- **`api/documents.js`** — upload helpers mirroring backend limits for usability, and `uploadAndAttach`, which uploads then attaches each file and records per-file outcomes so one failure does not hide others.

### 11.2 Screens by role

| Role | Pages |
|---|---|
| Student (`Student.jsx`) | Dashboard (required/earned/remaining, ledger history), Events (published, claim entry), Claims & Evidence (submit/withdraw requests, attach files), Vault (filtered documents with preview/download) |
| Club lead (`Club.jsx`, `Events.jsx`) | Dashboard, event create/edit/publish/complete/close, verification queue for `MISSING_FROM_LIST`/`CORRECTION` requests (verify/reject with comment via `Review.jsx`) |
| Dean | `DeanAccounts.jsx` (logins, first passwords), `DeanOcr.jsx` (upload signed list → polled batch → record review/correct/confirm/dismiss → commit), `DeanClaims.jsx` (approve/reject), `DeanStudents.jsx` (directory, status changes), `DeanEvents.jsx`, `DeanClubs.jsx` (accountability), `DeanAudit.jsx` (filterable, paginated) |
| HOD (`Hod.jsx`) | Read-only department directory with per-student points, ledger, requests and documents |

The OCR review is the largest screen; `DeanOcr.jsx` only puts together the parts in `components/ocr/`. It displays the backend's issue codes, marks which issues block confirmation versus warn (display only; the backend decides), and never decides what may be awarded.

In the presentation environment the login page has a **Sample logins** button, which opens a list and fills in the form. The Dean imports students from a CSV on the Students page (preview, then confirm).

---

## 12. Tests

The main files in `vtu-backend/tests/`:

| File | Focus |
|---|---|
| `test_schema_offline.py` | Models and migration produce identical DDL (no database needed) |
| `test_schema_constraints.py` | PK/FK/CHECK/unique behaviour, role-association, source consistency, partial unique index, view behaviour, append-only trigger |
| `test_auth.py` | Login, disabled accounts, token revocation, rate limiting, role/department/club/student scoping |
| `test_workflow.py` | Event lifecycle, request state machine, eligibility rules, club review, Dean approval, correction supersession, accountability counts |
| `test_documents.py` | Upload validation (MIME/signature/size), storage failure handling, vault scoping, evidence links, archive/delete |
| `test_ocr_review.py`, `test_ocr_evidence.py` | One-click accept, suggestions, reject reasons, bulk actions, re-check, added rows, discard, points check, late awards, revoke; the image of each row |
| `test_ocr.py` | Batch life cycle, extraction via a fake extractor, validation rules, review actions, re-validation, retry/stalled recovery, commit atomicity and rollback |
| `test_two_ids.py` | USN and admission number: matching rules, login, search, assignment, import |
| `test_reports_clubs.py` | Export access, scope, formula safety; the club list importer |
| `test_second_read.py` | Which text is read twice and which reading is used |
| `test_integration.py` | End-to-end flows |
| `test_accounts.py`, `test_db_accounts.py`, `test_real_environment.py` | Logins and passwords; the limited database account; the scripts that prepare the real database |
| `test_db_safety.py` | The guards below |

**Safety design:** `tests/conftest.py` derives `<db>_test` from the configured database, refuses any server except the project's Docker PostgreSQL (`localhost:5433`, `127.0.0.1:5433`, `db:5432`), refuses protected names (`vtu_ledger`, `vtu_ledger_frontend`, `vtu_ledger_real`, `postgres`, `template*`), creates and migrates a throw-away database for the session, uses a temp storage directory, and drops it afterwards. The application database is never created, migrated or seeded by tests.

The commands are in `vtu-backend/README.md` ("Checks"). The website has Playwright tests in `vtu-ledger/e2e/`.

---

## 13. Deviations, gaps and stale documentation

These are the places where the code, `CLAUDE.md` and the other docs do not line up. I'm listing them rather than smoothing them over.

1. **PP-Structure is not used** (accepted by the owner on 2026-12-26, CLAUDE.md 18.5). CLAUDE.md §2 and §9 specify "PaddleOCR + PP-Structure". The code uses PaddleOCR text detection/recognition only (`requirements-ocr.txt` has `paddleocr` and `paddlepaddle`, no PP-Structure/table model) and rebuilds tables with custom geometry code in `ocr/table.py`. It works for the expected `USN | NAME | POINTS` layout; heavily irregular tables would fail with `structure_issue`/`ExtractionError`. Switching to PP-Structure's table recognition would need approval and a new `Extractor` implementation (the interface makes that contained).
2. **Proposed, not yet owner-approved OCR constant:** the 0.90 low-confidence threshold (hard-coded). The two ID formats were approved on 2026-12-26.
3. **Clubs.** `app/data/clubs.json` was compiled from public search results, not from an official export, so it may be incomplete.
4. **Rate limiting is per process and in-memory** (`ratelimit.py`); it resets on restart and does not work across multiple API instances.
5. **OCR background work uses FastAPI background tasks** (owner-approved MVP choice). A restart loses an in-flight run; the `mark-failed` + retry path exists for exactly that.
6. **Local file storage, not S3/R2** (owner-approved MVP choice); the `Storage` interface is in place for replacement.
7. **Not implemented:** PDF reports. CSV and Excel exports exist.
8. **Certificate OCR** (student form pre-fill) is not implemented (lower priority per CLAUDE.md).
9. **HOD document scope** relies on the uploader being a student of the HOD's department or the document backing such a student's request/award; documents with no such link (e.g. a club-uploaded sheet) are not visible to HOD.
10. **A club whose last lead is disabled later** keeps the claims already waiting for it; the Dean appoints a new lead to clear them. New claims go to the Dean.
11. **Legacy migrations** in `alembic/versions/` are unused but kept; `alembic.ini` points only at `versions_v2`.

---

## 14. Phase map (CLAUDE.md §14 → implementation)

| Phase | Status | Where |
|---|---|---|
| 1–2 Setup, database | Done | `docker-compose.yml`, `.env.example`, `db.py` |
| 3–4 Schema, seed, view | Done | `alembic/versions_v2`, `scripts/seed.py` |
| 5 FastAPI foundation | Done | `main.py`, `config.py`, `db.py` |
| 6 Auth and RBAC | Done | `security.py`, `deps.py`, `permissions.py`, `routers/auth.py` |
| 7 Student/department | Done | `routers/students.py`, `services/students.py` |
| 8 Clubs and events | Done | `services/events.py`, `routers/events.py` |
| 9 Documents and storage | Done | `services/documents.py`, `app/storage/` |
| 10 Point request workflow | Done | `services/request_workflow.py`, `routers/claims.py` |
| 11 OCR pipeline | Done (PaddleOCR only, see §13.1) | `app/ocr/` |
| 12 Dean verification and awarding | Done | `services/ocr.py` (`commit_batch`) |
| 13 Ledger and vaults | Done | `document_scope`, `/ledger`, `/documents`, student vault UI |
| 14 HOD and Dean dashboards | Done (directory/accountability views) | `Hod.jsx`, `Dean*.jsx` |
| 15 Audit and exports | Done, except PDF reports | `routers/audit_log.py`, `routers/reports.py`, `DeanAudit.jsx` |
| 16 Integration and testing | Server and browser tests, run by GitHub | `tests/`, `vtu-ledger/e2e/` |
