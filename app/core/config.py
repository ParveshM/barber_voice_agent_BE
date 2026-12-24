"""Application settings, loaded from environment variables (and the local env file)."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

AppEnv = Literal["local", "staging", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]


class Settings(BaseSettings):
    # hide_input_in_errors: a validation error must never print secrets read from the env.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    app_env: AppEnv
    log_level: LogLevel
    database_url: str
    barber_pin: str = ""
    auth_secret: str = ""
    token_ttl_seconds: int = 86400
    # Agent LLM (ADR-003). The key is only required when the agent is actually used.
    llm_provider: Literal["gemini"] = "gemini"
    llm_model: str = "gemini-3.5-flash-lite"
    llm_api_key: SecretStr = SecretStr("")
    # The Gemini API rejects deadlines under 10 s. The voice pipeline (M4) needs its own,
    # shorter "too slow" limit for callers.
    llm_timeout_seconds: float = Field(default=10.0, ge=10)
    # Speech (ADR-002). STT runs locally; TTS uses Google Cloud with Application Default
    # Credentials (GOOGLE_APPLICATION_CREDENTIALS is read by Google's library, not here).
    stt_provider: Literal["koyal"] = "koyal"
    stt_model: str = "adalat-ai/koyal-ml-120m-1.0-onnx"
    tts_provider: Literal["gcloud"] = "gcloud"
    tts_voice: str = "ml-IN-Chirp3-HD-Kore"
    tts_timeout_seconds: float = Field(default=5.0, gt=0)
    google_cloud_project: str = ""

    @property
    def docs_enabled(self) -> bool:
        return self.app_env != "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
