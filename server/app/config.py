from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="NEXUS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    secret_key: str = "dev-secret-key-change-in-production"
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 60 * 24 * 7  # 7 days

    ollama_url: str = "http://localhost:11434"
    default_model: str = "qwen2.5:3b"
    embedding_model: str = ""

    host: str = "0.0.0.0"
    port: int = 8000
    allow_registration: bool = True
    max_upload_mb: int = 25
    rate_limit_per_minute: int = 30

    data_dir: Path = Path("data")

    @property
    def db_path(self) -> Path:
        return self.data_dir / "nexus.db"

    @property
    def chroma_dir(self) -> Path:
        return self.data_dir / "chroma"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"


settings = Settings()
