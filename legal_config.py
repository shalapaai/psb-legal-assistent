"""Explicit environment configuration; no .env reads or work at import time."""

from collections.abc import Mapping
from dataclasses import dataclass, field
import math
import os
from pathlib import Path
from urllib.parse import urlsplit


class ConfigurationError(ValueError):
    """Invalid/missing settings. Messages contain names, never env values."""


def _first(env: Mapping[str, str], *names: str, default: str = "") -> str:
    for name in names:
        value = env.get(name, "").strip()
        # The official starter treats an unexpanded variable name as unset.
        if value and value != name:
            return value
    return default


def _number(env: Mapping[str, str], name: str, default, kind):
    try:
        return kind(_first(env, name, default=str(default)))
    except (ValueError, OverflowError):
        raise ConfigurationError(f"Некорректный числовой параметр {name}") from None


@dataclass(frozen=True, slots=True)
class Settings:
    base_url: str
    api_key: str = field(repr=False)
    model: str
    data_dir: Path = Path("data")
    temperature: float = 0.0
    max_tokens: int = 1024
    max_workers: int = 8
    top_k: int = 4
    chunker: str = "common"
    embedding_model: str | None = None
    reranker_model: str | None = None
    reranker_top_n: int = 2
    timeout_seconds: float = 90.0
    connect_timeout_seconds: float = 5.0
    operation_timeout_seconds: float = 180.0
    max_retries: int = 2
    retry_base_seconds: float = 0.5
    max_retry_delay_seconds: float = 5.0
    # prose: one grounded call per question (platform batch default);
    # structured: claims/verification pipeline used by the web UI.
    answer_mode: str = "prose"

    def __post_init__(self) -> None:
        if not isinstance(self.base_url, str):
            raise ConfigurationError("Укажите LLM_BASE_URL или OPENAI_BASE_URL")
        base = self.base_url.strip().rstrip("/")
        try:
            url = urlsplit(base)
            valid = (
                url.scheme in {"http", "https"}
                and bool(url.hostname)
                and url.username is None and url.password is None
                and not url.query and not url.fragment
                and not any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in base)
            )
            url.port  # Validate a supplied port without echoing it in errors.
        except ValueError:
            valid = False
        if not valid:
            raise ConfigurationError("Некорректный адрес LLM_BASE_URL/OPENAI_BASE_URL")
        if (
            not isinstance(self.api_key, str) or not self.api_key
            or not self.api_key.isascii()
            or any(ord(c) <= 32 or ord(c) == 127 for c in self.api_key)
        ):
            raise ConfigurationError("Укажите корректный LLM_API_KEY или OPENAI_API_KEY")
        for name, value in (("LLM_MODEL", self.model), ("CHUNKER", self.chunker)):
            if not isinstance(value, str) or not value.strip():
                raise ConfigurationError(f"Укажите {name}")
        for name, value in (("EMB_MODEL", self.embedding_model), ("RERANKER_MODEL", self.reranker_model)):
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ConfigurationError(f"Некорректный {name}")
        for name, value in (
            ("MAX_TOKENS", self.max_tokens), ("MAX_WORKERS", self.max_workers),
            ("TOP_K", self.top_k), ("RERANKER_TOP_N", self.reranker_top_n),
        ):
            if type(value) is not int or value <= 0:
                raise ConfigurationError(f"{name} должен быть положительным целым")
        if type(self.max_retries) is not int or not 0 <= self.max_retries <= 5:
            raise ConfigurationError("LLM_MAX_RETRIES должен быть целым от 0 до 5")
        for name, value, allow_zero in (
            ("TEMPERATURE", self.temperature, True),
            ("LLM_TIMEOUT_SECONDS", self.timeout_seconds, False),
            ("LLM_CONNECT_TIMEOUT_SECONDS", self.connect_timeout_seconds, False),
            ("LLM_OPERATION_TIMEOUT_SECONDS", self.operation_timeout_seconds, False),
            ("LLM_RETRY_BASE_SECONDS", self.retry_base_seconds, True),
            ("LLM_MAX_RETRY_DELAY_SECONDS", self.max_retry_delay_seconds, False),
        ):
            if (
                isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value < 0 or (value == 0 and not allow_zero)
            ):
                raise ConfigurationError(f"Некорректный {name}")
        if self.answer_mode not in {"prose", "structured"}:
            raise ConfigurationError("ANSWER_MODE должен быть prose или structured")
        if self.temperature > 2:
            raise ConfigurationError("TEMPERATURE должен быть от 0 до 2")
        if not isinstance(self.data_dir, Path):
            raise ConfigurationError("data_dir должен быть pathlib.Path")
        object.__setattr__(self, "base_url", base)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        env = os.environ if env is None else env
        return cls(
            base_url=_first(env, "LLM_BASE_URL", "OPENAI_BASE_URL", "BASE_URL"),
            api_key=_first(env, "LLM_API_KEY", "OPENAI_API_KEY"),
            model=_first(env, "LLM_MODEL", "OPENAI_MODEL", "GEN_MODEL"),
            data_dir=Path(_first(env, "DATA_DIR", default="data")),
            temperature=_number(env, "TEMPERATURE", 0.0, float),
            max_tokens=_number(env, "MAX_TOKENS", 1024, int),
            max_workers=_number(env, "MAX_WORKERS", 8, int),
            top_k=_number(env, "TOP_K", 4, int),
            chunker=_first(env, "CHUNKER", default="common"),
            embedding_model=_first(env, "EMB_MODEL") or None,
            reranker_model=_first(env, "RERANKER_MODEL") or None,
            reranker_top_n=_number(env, "RERANKER_TOP_N", 2, int),
            timeout_seconds=_number(env, "LLM_TIMEOUT_SECONDS", 90.0, float),
            connect_timeout_seconds=_number(env, "LLM_CONNECT_TIMEOUT_SECONDS", 5.0, float),
            operation_timeout_seconds=_number(env, "LLM_OPERATION_TIMEOUT_SECONDS", 180.0, float),
            max_retries=_number(env, "LLM_MAX_RETRIES", 2, int),
            retry_base_seconds=_number(env, "LLM_RETRY_BASE_SECONDS", 0.5, float),
            max_retry_delay_seconds=_number(env, "LLM_MAX_RETRY_DELAY_SECONDS", 5.0, float),
            answer_mode=_first(env, "ANSWER_MODE", default="prose").lower(),
        )
