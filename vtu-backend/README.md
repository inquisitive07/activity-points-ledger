# RVCE Activity Points Ledger — Backend

Stack: FastAPI · SQLAlchemy 2 · Alembic · PostgreSQL 16 · PaddleOCR (Docker Compose).
Uploaded files use private local storage (a Docker volume); S3-compatible object storage is a later phase.

## Services
| Service | Runs in | Reach it from the Mac | Reach it from other containers |
|---|---|---|---|
| `api-frontend` (the API the website uses, own database) | Docker | `http://localhost:8002` | – |
| `db` (PostgreSQL 16) | Docker | `localhost:5433` (pgAdmin, psql) | `db:5432` |
| `api` (FastAPI) | Docker, native on Intel and Apple Silicon | `http://localhost:8001` (docs: `/docs`) | `api:8000` |

Port 5432 on the Mac is a separate Homebrew PostgreSQL server; it is not this project's database.

Volumes: `pgdata` (database files), `storage` (uploaded files), `paddle_models` (OCR model cache).
`docker compose stop` / `down` keep volumes; only `docker compose down -v` deletes them.

## Run
Normally: `./start.sh` in the repository root (and `./stop.sh`). It starts everything the website needs and is safe to
repeat. `./start.sh --build` also rebuilds the image, needed after changing `requirements*.txt` or the `Dockerfile`.

The separate main API on port 8001 (database `vtu_ledger`), by hand:

    cp .env.example .env
    docker compose build api                              # first build is slow (OCR libraries)
    docker compose run --rm --no-deps api python scripts/ocr_smoke.py   # optional OCR health check
    docker compose up -d                                  # db + api; migrations run on api start
    docker compose exec api python scripts/seed.py
    curl http://localhost:8001/health                     # {"status":"ok"}

### Demo accounts — LOCAL DEVELOPMENT / DEMO ONLY
Created by `scripts/seed.py` for the local Docker database. Every account uses the password **`vtu@123`** (stored
only as a bcrypt hash, with a separate salt per account). Never seed these accounts into a shared or production
database. The `@vtu.edu.in` login emails (and the students' contact emails) are fictional development/demo
values; they are kept unchanged because the append-only audit history references the login emails.

Demo USNs are fictional and follow the RVCE format `1RV` + joining year (YY) + department code (DD) + serial (NNN),
e.g. `1RV24IS063`.

| Email | Role | Linked to |
|---|---|---|
| `student@vtu.edu.in` | STUDENT | 1RV22CS001 Aarav Sharma (CS) |
| `student2@vtu.edu.in` | STUDENT | 1RV22IS014 Diya Nair (IS) — has reached the 100-point target |
| `student3@vtu.edu.in` | STUDENT | 1RV22EC008 Ishita Rao (EC) |
| `student4@vtu.edu.in` | STUDENT | 1RV22CD033 Neha Patil (CD) |
| `student5@vtu.edu.in` | STUDENT | 1RV23EI419 Karthik Bhat (EI, lateral) |
| `student6@vtu.edu.in` | STUDENT | 1RV23CY402 Rohan Gowda (CY, lateral) — **DISABLED**, login must be refused |
| `club@vtu.edu.in` | CLUB_LEAD | Robotics Club |
| `cultural.lead@vtu.edu.in` | CLUB_LEAD | Cultural Club |
| `nss.lead@vtu.edu.in` | CLUB_LEAD | NSS Unit |
| `coding.lead@vtu.edu.in` | CLUB_LEAD | Coding Club |
| `dean@vtu.edu.in` | DEAN | — |
| `hod@vtu.edu.in` | HOD | CS |
| `hod.ece@vtu.edu.in` | HOD | EC |

Also seeded (no account): 1RV19AI050 Ananya Hegde (AI), GRADUATED — kept for history.

Departments seeded: IS, CS, CY, CD, AI, EC, EI, ME, CV.

An existing database seeded before the RVCE change is converted once with `scripts/rvce_correction.py` (dry run by
default; see its docstring for the transaction and file-handling sequence).

## Migrations
    docker compose exec api alembic upgrade head
    docker compose exec api alembic current
    docker compose exec api alembic revision -m "describe change"

## Schema
The 14 tables, one view and the constraints are in `CLAUDE.md` section 5 and 18.5 and in `alembic/versions_v2/`
(`v2_0001` baseline, `v2_0002` `point_request.claimed_event_name`, `v2_0003` `student.admission_number`).
`alembic/versions/` is the earlier UUID schema, kept for history and never run.

## OCR speed
Measured on 2026-12-26 on an 8-core Apple M3 with the 17-page Rush Hours list (455 rows found in every run):

| Setup | Seconds per page | Rows with a valid ID |
|---|---|---|
| Before: Intel image, emulated (other programs were running) | 65.5 | 435 |
| Native image, several pages at once | 11.7 | 441 |
| The same with the second read (the default) | 14.1 | 442 |

`OCR_PAGE_WORKERS` sets how many pages are read at once (default: half the CPUs, at most 4). It peaked at 2.8 GB of memory
on this list; use 2 if Docker has little memory. `OCR_SECOND_READ=false` turns the second read off. `OCR_PRELOAD=true`
loads the models at startup.

## Two IDs per student
A student has a VTU USN (`1RV24CS001`), a college admission number (`RVCE24BCS001`), or both; either identifies them at
sign-in, in search, on signed lists and in imports (`app/student_ids.py`). Until VTU issues the USN, `student.usn` holds
the admission number. The Dean then uses **Students > (student) > Assign USN** (`POST /students/{id}/assign-usn`);
account, requests, awards and OCR records follow (`ON UPDATE CASCADE`), and the admission number keeps working.
A signed list may have a `USN` column, a `SIN` / `Admission No` column, or both.

## Student data (never commit it)
    # from the repository root: a roster and an import file for one admission year, from the college workbook
    uv run --with openpyxl python build_roster.py --year 2025 --workbook "<Basket course ....xlsx>" \
        --output student_roster_2025.csv --import-csv student_import_2025.csv --entry-type LATERAL
Then as Dean in the app: approve the department mappings, preview the import CSV, confirm it. Helpers (run in the
`api-frontend` container; dry run unless `--apply`): `scripts/import_preview.py` (counts only),
`scripts/backfill_admission_numbers.py` (adds admission numbers to registered students),
`scripts/fill_semesters.py --academic-year 2026 --term odd` (fills blank semesters from the admission year; an assumption),
`scripts/demo_student_accounts.py` (demo logins for one admission year).

## Clubs
`app/data/clubs.json` is the reviewable list. `scripts/import_clubs.py --database vtu_ledger_frontend` shows what would
change; `--apply` writes it. The demo clubs are renamed in place, so their events, awards and logins stay. New clubs have
no login until a Club Lead account is made for them.

## Reports
    GET /reports/students?format=csv|xlsx&department=&admission_year=&target_reached=    DEAN, HOD (own department)
    GET /reports/requests?format=csv|xlsx&department=&status=                            DEAN, HOD (own department)
    GET /reports/clubs?format=csv|xlsx                                                   DEAN
Cells that a spreadsheet would run as a formula are neutralised. Each export is audited with counts and filters only.

## CP1 — Authentication and authorization
    POST /auth/login    {email, password} -> {access_token, token_type, expires_in, user}
    GET  /auth/me       (Bearer token)
    POST /auth/logout   (Bearer token) -> 204; that token stops working
    GET  /students, GET /students/{usn}   (DEAN: all · HOD: own department · STUDENT: self · CLUB_LEAD: 403)
- bcrypt password hashes; HS256 JWT with the login email as `sub`, lifetime `ACCESS_TOKEN_MINUTES` (default 480).
- Every request reloads `user_account`: role and `account_status` come from the database, never from the token.
  DISABLED accounts get 403 at login and 401 with any existing token.
- Logout writes a `LOGOUT` audit row carrying the token's `jti`; tokens with a logged-out `jti` are rejected.
- Object scopes for students, requests, awards and documents live in `app/permissions.py`.
- Login, failed login, disabled-account login and logout are audited (`entity_type = user_account`, `entity_id = 0`).
- Set a long random `JWT_SECRET` outside local development (the API logs a warning for the default).

    docker compose run --rm --no-deps api pytest -q tests     # uses vtu_ledger_test only

## CP2 — Events and the point request workflow
    GET   /events?status=&academic_year=&club_id=   STUDENT: published (non-DRAFT) · CLUB_LEAD: own club · DEAN/HOD: all
    GET   /events/{id}
    POST  /events                       CLUB_LEAD (own club) or DEAN (non-club); created as DRAFT
    PATCH /events/{id}                  owner only, while DRAFT or PUBLISHED
    POST  /events/{id}/status           {event_status}: DRAFT -> PUBLISHED -> COMPLETED -> CLOSED, one step
    GET   /clubs                        any signed-in user
    GET   /clubs/accountability         DEAN; MISSING_FROM_LIST and CORRECTION requests only
    POST  /requests                     STUDENT; club event -> PENDING_CLUB, non-club -> PENDING_DEAN
    GET   /requests?status=&request_type=&event_id=, GET /requests/{id}   scoped by role
    POST  /requests/{id}/withdraw       the requesting student, while pending
    POST  /requests/{id}/club-review    CLUB_LEAD of the event's club {action: VERIFY|REJECT, comment}
    POST  /requests/{id}/dean-review    DEAN {action: APPROVE|REJECT, comment}; APPROVE writes POINT_LEDGER
New requests: PUBLISHED and COMPLETED events only (CLOSED is view-only; open requests on it stay reviewable);
Only ACTIVE students may submit (GRADUATED, INACTIVE, ARCHIVED: 403) but all keep read access. Rejections need a comment. RESOLVED is set only by the signed-list (OCR) workflow. Approval locks the request
(and, for corrections, the corrected award) and commits request, award and audit rows in one transaction.

Tests use a separate `<db>_test` database, never your real data: `docker compose exec api pytest -q tests`

## CP3 — Documents, private storage and authorized retrieval
    POST /documents                     multipart: file, document_type, event_id? -> 201 (no storage_key, ever)
                                        STUDENT: CERTIFICATE, PHOTO, OTHER · CLUB_LEAD: ATTENDANCE_SHEET, PHOTO, REPORT
                                        (must tag one of their club's events) · DEAN: any type · HOD: 403
    GET  /documents?document_type=&event_id=&status=&request_id=&ledger_id=   the caller's vault (document_scope)
    GET  /documents/{id}                metadata + the caller-visible request_ids / ledger_ids it backs
    GET  /documents/{id}/content?disposition=attachment|inline   streams the file after the scope check
    POST /documents/{id}/archive        uploader or Dean: ACTIVE -> ARCHIVED
    POST /documents/{id}/delete         uploader or Dean: ACTIVE|ARCHIVED -> DELETED (soft; the file is kept)
    POST /requests/{id}/documents       {document_id} the requesting student, own ACTIVE document, request pending
    POST /ledger/{id}/documents         {document_id} the award's student (own document) or the Dean; evidence only
- Files: PDF, JPEG, PNG only, at most `MAX_UPLOAD_BYTES` (10 MB). The declared MIME type and the file signature must
  agree. SHA-256 and size are computed by the server. Oversized bodies are refused while streaming (`app/bodylimit.py`).
- Storage (`app/storage/`): private files under `STORAGE_DIR`, keys `uploads/YYYY/MM/<random>.<ext>` generated by
  the server, written to a temp file, fsynced and hard-linked into place (atomic, never overwritten). A failed
  database insert removes the new file; a failed write leaves no metadata. The interface (`put`, `open`, `exists`,
  `discard`) is what an S3-compatible backend would implement.
- Out-of-scope document IDs return 404, exactly like unknown IDs. Soft-deleted documents are visible to the Dean only.
- A document cannot be deleted while it backs an award, a pending/approved/resolved request, or a non-FAILED OCR
  batch. Uploads, evidence links, archive and delete are audited (no file contents or storage keys in the log).

## CP4/CP5 — OCR review and the ledger commit (summary)
    POST /ocr/batches {document_id} -> 202 QUEUED; GET /ocr/batches[/{id}[/records]]; POST /ocr/batches/{id}/retry
    PATCH /ocr/records/{id}; POST /ocr/records/{id}/accept|confirm|dismiss|reopen (all review actions: API_INTEGRATION.md); POST /ocr/batches/{id}/commit
Dean only. OCR output is staged in `ocr_batch` / `ocr_record`; only the commit writes `point_ledger`, all or nothing.

## CP6 — Frontend integration
Full frontend-facing reference: **`API_INTEGRATION.md`** (auth flow, errors, endpoints per screen, examples).

    POST /students/{usn}/status          DEAN {student_status, reason?}: ACTIVE | GRADUATED | INACTIVE | ARCHIVED (audited)
    GET  /audit?action=&entity_type=&entity_id=&user_email=&limit=&offset=   DEAN, paginated
    GET  /documents?usn=                 narrows the caller's vault to one student (HOD inspection view)
    POST /ocr/batches/{id}/confirm-valid confirm every currently VALID record in one step (never an award)
    POST /ocr/batches/{id}/mark-failed   recover a QUEUED/PROCESSING batch after OCR_STALE_MINUTES; then retry
    RequestOut.document_count, OcrRecordOut.issues, OcrBatchOut.issue_counts   new response fields
- CORS: `CORS_ORIGINS` (comma-separated exact origins; `*` refused), methods GET/POST/PATCH, headers
  Authorization/Content-Type, no credentials (the JWT is a header, not a cookie).
- Eligibility: only ACTIVE students submit new requests. Awarding is not limited by student status on either path:
  individual approvals already allowed it, and bulk commits now follow the same rule (a non-ACTIVE student's OCR
  row is flagged `STUDENT_NOT_ACTIVE` so the Dean confirms it individually).
- Stalled OCR: a batch whose background run was lost can be marked FAILED (no records exist for it) and retried; a
  run that finishes late is discarded, so recovery cannot duplicate records or awards.

## Frontend integration environment (port 8002)
An isolated API for manual testing of the React app. It shares the `db` server but uses its **own database
`vtu_ledger_frontend`**, its own storage volume (`storage_frontend`) and its own `.env.frontend` (separate JWT secret,
so tokens from port 8001 are rejected). It never reads `.env` and never touches `vtu_ledger`.

    cp .env.frontend.example .env.frontend      # then set a long random JWT_SECRET
    docker compose exec db psql -U vtu -d postgres -c "CREATE DATABASE vtu_ledger_frontend"     # once
    docker compose -f docker-compose.yml -f docker-compose.frontend.yml up -d --no-deps api-frontend
    docker compose -f docker-compose.yml -f docker-compose.frontend.yml exec api-frontend python scripts/seed_frontend.py
    curl http://localhost:8002/health

`scripts/seed_frontend.py` refuses to run unless both `DATABASE_URL` and `SELECT current_database()` name
`vtu_ledger_frontend`. Use `--no-deps` so the running `db`/`api` containers are not recreated. Plain
`docker compose ...` commands without `-f docker-compose.frontend.yml` report `api-frontend` as an orphan; that is
harmless (do not pass `--remove-orphans` unless you mean to remove it). Never use `down -v`.

**Before a demo:** `./scripts/check_demo_env.sh` (read-only) checks that the React `.env` points at 8002, that
`api-frontend` uses `vtu_ledger_frontend`, that `/health` is 200, and that CORS allows `http://localhost:5173`.

**After pulling a new migration:** the container runs `alembic upgrade head` only when it starts, but `--reload`
loads new code at once, so new code can meet an old schema. `/health` then answers **503 `schema_out_of_date`**
(and the startup log says so) instead of `ok`, and affected endpoints return a readable 500 naming both revisions.
Apply it with `docker compose -f docker-compose.yml -f docker-compose.frontend.yml exec api-frontend alembic upgrade head`.
Unhandled server errors are returned as JSON 500s inside CORS (`app/errors.py`), so the browser shows the real error
instead of "Cannot reach the server".
