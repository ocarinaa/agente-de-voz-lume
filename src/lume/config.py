"""Configuração central (lida do .env). Nenhum segredo tem valor padrão."""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]

RunOrigin = Literal["live", "replay", "simulation", "eval"]
LLMProvider = Literal["cerebras", "anthropic", "openai"]

# Modelo padrão de cada provedor (usado quando LLM_ROUTER_MODEL / LLM_SPECIALIST_MODEL ficam vazios).
DEFAULT_MODELS: dict[str, str] = {
    "cerebras": "qwen-3.8-27b",
    "anthropic": "claude-opus-5-5",
    "openai": "gpt-6.2-sol",
}
# Endereço da API no padrão OpenAI (Chat Completions). A Anthropic usa o SDK próprio.
DEFAULT_BASE_URLS: dict[str, str] = {
    "cerebras": "https://api.cerebras.ai/v1",
    "openai": "https://api.openai.com/v1",
}
KEY_ENV: dict[str, str] = {
    "cerebras": "CEREBRAS_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
}


class Settings(BaseSettings):
    # env_ignore_empty: "LLM_ROUTER_MODEL=" vazio no .env mantém o padrão em vez de virar "".
    model_config = SettingsConfigDict(
        env_file=ROOT / ".env", env_file_encoding="utf-8", extra="ignore", env_ignore_empty=True
    )

    # chaves
    cerebras_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    elevenlabs_api_key: SecretStr | None = None

    # LLM
    llm_provider: LLMProvider = "cerebras"
    llm_base_url: str = ""  # vazio = endereço padrão do provedor
    llm_router_model: str = ""  # vazio = DEFAULT_MODELS[llm_provider]
    llm_specialist_model: str = ""
    llm_effort: Literal["low", "medium", "high"] = "low"  # raciocínio do especialista
    # raciocínio do roteador; "none" só existe no Qwen (Cerebras), o gpt-oss aceita a partir de "low"
    llm_router_effort: Literal["none", "low", "medium", "high"] = "low"
    llm_timeout_s: float = 12.0

    # TTS
    tts_provider: Literal["elevenlabs", "piper"] = "elevenlabs"
    tts_fallback_provider: Literal["elevenlabs", "piper", "none"] = "piper"
    elevenlabs_model: str = "eleven_v4_turbo"  # o mais expressivo em tempo real (mediana 344 ms no 1º áudio)
    elevenlabs_voice_id: str = ""
    piper_voice: str = "pt_BR-faber-medium"

    # STT
    # STT: Scribe (ElevenLabs) com o Whisper local de reserva; "whisper" usa só o local.
    stt_provider: Literal["elevenlabs", "whisper"] = "elevenlabs"
    elevenlabs_stt_model: str = "scribe_v3"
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

    # preços de tabela para o custo ESTIMADO no painel (US$; vazio = custo daquele item ausente).
    # Padrões consultados em 04/12/2026: Cerebras qwen-3.8-27b US$ 0,99 / 1,49 por milhão de tokens (entrada / saída);
    # ElevenLabs eleven_v4_turbo US$ 0,05 por mil caracteres e Scribe US$ 0,22 por hora (API, uso avulso).
    preco_llm_entrada_usd_mtok: float | None = 0.99
    preco_llm_cache_usd_mtok: float | None = None  # vazio = igual à entrada (conservador)
    preco_llm_saida_usd_mtok: float | None = 1.49
    preco_tts_usd_mil_caracteres: float | None = 0.05
    preco_stt_usd_hora: float | None = 0.22

    @field_validator("cerebras_api_key", "anthropic_api_key", "openai_api_key", "elevenlabs_api_key", mode="before")
    @classmethod
    def _empty_is_none(cls, v: object) -> object:
        return None if isinstance(v, str) and not v.strip() else v

    @model_validator(mode="after")
    def _provider_defaults(self) -> Settings:
        default = DEFAULT_MODELS[self.llm_provider]
        self.llm_router_model = self.llm_router_model or default
        self.llm_specialist_model = self.llm_specialist_model or default
        self.llm_base_url = self.llm_base_url or DEFAULT_BASE_URLS.get(self.llm_provider, "")
        return self

    @property
    def llm_api_key(self) -> SecretStr | None:
        """Chave do provedor de LLM escolhido."""
        return {
            "cerebras": self.cerebras_api_key,
            "anthropic": self.anthropic_api_key,
            "openai": self.openai_api_key,
        }[self.llm_provider]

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
