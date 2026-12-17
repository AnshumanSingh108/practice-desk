from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env", "../.env.local"), extra="ignore"
    )

    database_url: str = "postgresql+psycopg://practice:practice@localhost:5432/practice"
    secret_key: str = "change-me"

    @field_validator("database_url")
    @classmethod
    def _psycopg_scheme(cls, v: str) -> str:
        # Neon hands out postgresql://; SQLAlchemy needs the psycopg driver name.
        for old in ("postgresql://", "postgres://"):
            if v.startswith(old):
                return "postgresql+psycopg://" + v[len(old):]
        return v

    storage_dir: str = "./storage"
    blob_mirror: bool = False  # also keep file bytes in Postgres so ephemeral-disk hosts lose nothing on restart
    seed_demo: bool = False  # create the synthetic demo firms/users on startup (deployed demo only)
    serve_frontend: bool = True  # serve frontend/dist from the API when it exists (single-container deploy)
    max_file_bytes: int = 20 * 1024 * 1024
    max_files_per_batch: int = 50
    max_pages: int = 100
    max_ocr_pages: int = 40  # scanned pages per document (OCR is the expensive step)
    max_pdfs_per_client: int = 50
    max_images_per_client: int = 50
    job_max_attempts: int = 3
    per_firm_max_running_jobs: int = 2
    job_backoff_seconds: float = 2.0
    job_stale_seconds: int = 600
    worker_poll_seconds: float = 1.0
    run_worker_in_api: bool = False  # run the worker loop as a thread inside the API (free-tier hosting)
    simulate_transient_marker: str = ""  # demo/test: filenames containing this fail once, transiently
    embedding_backend: str = "fastembed"  # fastembed | hash (tests / offline)
    min_similarity: float = 0.5  # fastembed only: best chunk below this cosine => 'Not found'
    min_term_coverage: float = 0.5  # share of the question's content terms a supporting chunk must contain
    search_top_k: int = 8
    cache_ttl_seconds: int = 900
    cookie_secure: bool = False  # True behind HTTPS in production
    tesseract_cmd: str = ""  # path to tesseract(.exe); empty = auto-detect
    ocr_dpi: int = 300
    ocr_psm: int = 6  # primary pass: one uniform block (steady on body text and tables)
    ocr_supplement_psm: int = 3  # second pass: automatic layout; only ADDS words that do not overlap (headlines)
    ocr_timeout_seconds: int = 90  # per Tesseract call; a timeout is a retryable (transient) failure
    ocr_low_conf: float = 60.0  # print words below this are flagged for review
    vision_api_key: str = ""  # server-side only


settings = Settings()
