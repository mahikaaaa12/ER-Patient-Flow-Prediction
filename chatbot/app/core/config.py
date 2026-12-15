from pathlib import Path
from typing import Dict, Optional
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_CHATBOT_DIR = Path(__file__).resolve().parents[2]
_PROJECT_ROOT = _CHATBOT_DIR.parent


class Settings(BaseSettings):
    # ==========================================
    # API & Application Server Configuration
    # ==========================================
    APP_NAME: str = Field(default="ER Patient Flow AI Chatbot", description="Application name")
    ENVIRONMENT: str = Field(default="development", description="Environment (development, staging, production)")
    APP_ENV: str = Field(default="development", description="Alias for environment")
    DEBUG: bool = Field(default=True, description="Enable FastAPI debug mode and auto-reload")
    API_HOST: str = Field(default="0.0.0.0", description="API bind host")
    API_PORT: int = Field(default=8001, description="API bind port")
    HOST: str = Field(default="0.0.0.0", description="Alias for API host")
    PORT: int = Field(default=8001, description="Alias for API port")
    LOG_LEVEL: str = Field(default="INFO", description="Logging level (DEBUG, INFO, WARNING, ERROR)")
    MAX_HISTORY_PER_SESSION: int = Field(default=50, description="Max conversation turns preserved per session")

    # ==========================================
    # Main ML Backend Internal API Client Config
    # ==========================================
    BACKEND_API_BASE_URL: str = Field(
        default="http://localhost:8000",
        description="Base URL of the authoritative ERFlow ML Inference Backend service",
    )
    ML_BACKEND_URL: Optional[str] = Field(
        default=None,
        description="Optional alias overriding BACKEND_API_BASE_URL when configured",
    )
    BACKEND_CONNECT_TIMEOUT_SECONDS: float = Field(
        default=3.0,
        ge=0.1,
        description="TCP connection timeout in seconds for backend API calls",
    )
    BACKEND_READ_TIMEOUT_SECONDS: float = Field(
        default=12.0,
        ge=0.5,
        description="HTTP read timeout in seconds for backend API calls",
    )
    BACKEND_MAX_RETRIES: int = Field(
        default=1,
        ge=0,
        le=5,
        description="Bounded retries on transient connection/5xx failures only (never 4xx)",
    )
    BACKEND_INTERNAL_AUTH_TOKEN: Optional[str] = Field(
        default=None,
        description="Optional server-to-server token sent via X-Internal-Service-Token; never logged or exposed to frontend",
    )
    AUTH_JWT_SECRET: Optional[str] = Field(
        default=None,
        description="Shared HMAC JWT secret matching backend AUTH_JWT_SECRET for verifying user sessions",
    )
    ERFLOW_AUTH_SECRET_KEY: Optional[str] = Field(
        default=None,
        description="Optional alias for AUTH_JWT_SECRET",
    )
    AUTH_STRICT_INTROSPECTION: bool = Field(
        default=False,
        description="When true, fail closed if backend introspection endpoint cannot be reached",
    )
    AUTH_COOKIE_DOMAIN: Optional[str] = Field(
        default=None,
        description="Optional shared cookie domain alignment",
    )
    RAG_ENABLED: bool = Field(
        default=True,
        description="Enable ChromaDB RAG knowledge-base retrieval integration",
    )
    PREDICTION_STALE_SECONDS: int = Field(
        default=300,
        ge=1,
        description="Age threshold (seconds) after which cached/returned prediction results are marked stale",
    )

    # ==========================================
    # Legacy Model Config Fields (Preserved for Config Validation Compatibility)
    # ==========================================
    MODEL_DIR: str = Field(default="./models", description="Legacy config directory path (unused in proxy architecture)")
    MODEL_REGISTRY_PATH: str = Field(default="./models", description="Legacy registry path alias")
    MODEL_VERSION: str = Field(default="1.0.0", description="Target model release version")
    PATIENT_VOLUME_MODEL_PATH: str = Field(default="./models/patient_volume_model.pkl")
    WAITING_TIME_MODEL_PATH: str = Field(default="./models/waiting_time_model.pkl")
    CROWDING_MODEL_PATH: str = Field(default="./models/crowding_model.pkl")
    HIGH_DEMAND_MODEL_PATH: str = Field(default="./models/high_demand_model.pkl")

    # Developer Mock Mode (FOR TESTING / DEVELOPMENT PIPELINE ONLY)
    USE_MOCK_MODE: bool = Field(default=False, description="Enable development mock ML provider for architecture testing")
    USE_MOCK_MODELS: bool = Field(default=False, description="Alias for USE_MOCK_MODE")

    model_config = SettingsConfigDict(
        env_file=(str(_PROJECT_ROOT / ".env"), str(_CHATBOT_DIR / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def effective_backend_url(self) -> str:
        raw = self.ML_BACKEND_URL or self.BACKEND_API_BASE_URL or "http://localhost:8000"
        return raw.rstrip("/")

    @property
    def model_paths(self) -> Dict[str, Path]:
        """Returns resolved Path objects for legacy config compatibility tests."""
        return {
            "patient_volume_model": Path(self.PATIENT_VOLUME_MODEL_PATH),
            "waiting_time_model": Path(self.WAITING_TIME_MODEL_PATH),
            "crowding_model": Path(self.CROWDING_MODEL_PATH),
            "high_demand_model": Path(self.HIGH_DEMAND_MODEL_PATH),
        }

    def check_configured_models(self) -> Dict[str, bool]:
        """Checks if configured paths exist on disk without failing."""
        return {name: path.exists() for name, path in self.model_paths.items()}


# Global settings singleton instance
settings = Settings()
