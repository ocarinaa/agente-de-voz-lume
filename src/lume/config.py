"""Configuração central (lida do .env). Nenhum segredo tem valor padrão."""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]

RunOrigin = Literal["live", "replay", "simulation", "eval"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", env_file_encoding="utf-8", extra="ignore")

    # chaves
    anthropic_api_key: SecretStr | None = None
    elevenlabs_api_key: SecretStr | None = None

    # LLM
    llm_router_model: str = "claude-opus-5-5"
    llm_specialist_model: str = "claude-opus-5-5"
    llm_effort: Literal["low", "medium", "high"] = "low"
    llm_timeout_s: float = 12.0

    # TTS
    tts_provider: Literal["elevenlabs", "piper"] = "elevenlabs"
    tts_fallback_provider: Literal["elevenlabs", "piper", "none"] = "piper"
    elevenlabs_model: str = "eleven_flash_v2_5"
    elevenlabs_voice_id: str = ""
    piper_voice: str = "pt_BR-faber-medium"

    # STT
    stt_model: str = "large-v3-turbo"
    stt_device: Literal["cuda", "cpu"] = "cuda"
    stt_compute_type: str = "int8_float16"
    stt_language: str = "pt"

    # API bancária simulada
    bank_api_url: str = "http://127.0.0.1:8100"
    tool_timeout_ms: int = 2500
    tool_max_retries: int = 1

    # limites do agente
    max_tool_calls_per_turn: int = 4
    max_clarifications: int = 2

    # aplicação
    app_host: str = "127.0.0.1"
    app_port: int = 8000
    data_dir: Path = Field(default=ROOT / "data" / "runtime")
    reference_date: date = date(2026, 12, 3)
    run_origin: RunOrigin = "live"

    dashboard_password: str = ""

    @property
    def events_db(self) -> Path:
        return self._abs(self.data_dir) / "events.db"

    @property
    def bank_db(self) -> Path:
        return self._abs(self.data_dir) / "bank.db"

    @property
    def audio_dir(self) -> Path:
        return ROOT / "data" / "audio"

    @staticmethod
    def _abs(p: Path) -> Path:
        return p if p.is_absolute() else ROOT / p


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s._abs(s.data_dir).mkdir(parents=True, exist_ok=True)
    s.audio_dir.mkdir(parents=True, exist_ok=True)
    return s
