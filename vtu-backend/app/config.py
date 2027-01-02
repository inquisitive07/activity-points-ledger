from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The Vite development server (npm run dev). Production deployments set CORS_ORIGINS to their own frontend origin.
DEV_CORS_ORIGINS = "http://localhost:5173,http://127.0.0.1:5173"


DEFAULT_JWT_SECRET = "change-me-in-production"


def parse_origins(value: str) -> list[str]:
    """Comma-separated origins -> list. Every origin must be explicit http(s); "*" is refused."""
    origins = [o.strip().rstrip("/") for o in value.split(",") if o.strip()]
    for origin in origins:
        if "*" in origin or not origin.startswith(("http://", "https://")):
            raise ValueError(f"CORS origin {origin!r} must be an explicit http(s) origin, not a wildcard")
    return origins


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # The API's own, limited account (scripts/db_roles.py). No password is built in: start.sh writes the private .env files.
    database_url: str = "postgresql+psycopg://vtu@localhost:5433/vtu_ledger"
    # The owner account, for migrations and scripts/db_roles.py only. The API process never receives it.
    migration_database_url: str = ""
    jwt_secret: str = DEFAULT_JWT_SECRET
    access_token_minutes: int = 480
    # Private local file storage for uploads (MVP). Object storage (S3-compatible) is a later phase.
    storage_dir: str = "./storage"
    max_upload_bytes: int = 10 * 1024 * 1024
    # Browser origins allowed to call the API: comma-separated in the environment, e.g.
    # CORS_ORIGINS=https://ledger.example.edu. "*" is refused: only listed origins are allowed.
    cors_origins: str = DEV_CORS_ORIGINS
    # A QUEUED or PROCESSING OCR batch with no progress (no page finished) for this many minutes may be marked FAILED by
    # the Dean (POST /ocr/batches/{id}/mark-failed), for example after the API process was restarted mid-run.
    ocr_stale_minutes: int = 30
    # Page preprocessing in front of PaddleOCR (rotation, skew, contrast, noise; app/ocr/preprocess.py). OCR_PREPROCESS=false
    # reads documents exactly as the engine receives them. OCR_DEBUG_DIR, when set, keeps every page as decoded and as
    # processed there (PNG, owner-only directory) for inspection. Those images are student data: leave it unset in production.
    ocr_preprocess: bool = True
    ocr_debug_dir: str = ""
    # Load the OCR models in the background when the API starts, so the first document does not wait for them.
    ocr_preload: bool = False
    # Shown by /health. "presentation" lets the login page offer the sample logins; any other value never does.
    app_environment: str = "real"
    # Pages read at the same time, each by its own single-threaded engine (0 = half the CPUs, at most 4). More pages at
    # once is much faster than more threads per page; each engine needs roughly 0.5 GB of memory.
    ocr_page_workers: int = 0
    # Read doubtful text a second time from a sharper crop (app/ocr/paddle.py, "Second read").
    ocr_second_read: bool = True
    # Reference roster for the Dean's roster evaluation (app/ocr/roster.py): a CSV of usn,name,program_id,admission_year
    # read into memory, never imported into the database. Student data: keep the file outside Git and readable only by
    # the API user. Unset (the default) = no roster evaluation.
    roster_csv_path: str = ""
    roster_admission_year: int = 2024
    # PROGRAM ID -> department mapping for the Dean's student import (app/services/student_import.py). Unset = the
    # reviewable file app/data/program_departments.json, in which only entries marked "verified" are used.
    student_import_mapping_path: str = ""

    @field_validator("cors_origins")
    @classmethod
    def explicit_origins(cls, v):
        parse_origins(v)
        return v

    @field_validator("ocr_stale_minutes")
    @classmethod
    def positive_minutes(cls, v):
        if v < 1:
            raise ValueError("OCR_STALE_MINUTES must be at least 1")
        return v

    @property
    def jwt_secret_problem(self) -> str:
        """Why the API must not start with this secret ("" = fine): anyone could sign tokens with a known or short one."""
        weak = self.jwt_secret.startswith(("change-me", "replace-with")) or len(self.jwt_secret) < 32
        return "JWT_SECRET must be a random value of at least 32 characters (run ./start.sh, or: openssl rand -hex 32)" if weak else ""

    @property
    def cors_origin_list(self) -> list[str]:
        return parse_origins(self.cors_origins)


settings = Settings()
