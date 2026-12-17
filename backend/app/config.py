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
    max_file_mb: int = 20
    max_pages: int = 100
    max_pdfs_per_client: int = 50
    job_max_attempts: int = 3
    per_firm_max_running_jobs: int = 2
    cache_ttl_seconds: int = 900
    cookie_secure: bool = False  # True behind HTTPS in production
    vision_api_key: str = ""  # server-side only


settings = Settings()
