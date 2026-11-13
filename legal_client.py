"""Small shared proxy client, adapted from Alpha's timeout/retry/error pattern.

No model routing, budgets, Redis or raw provider diagnostics are carried over.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import math
import random
from threading import BoundedSemaphore
import time

import httpx

from legal_config import ConfigurationError, Settings


class ProxyError(RuntimeError):
    """Safe public diagnostics: never attach requests, responses or credentials."""


class AuthenticationError(ProxyError):
    pass


class ProtocolError(ProxyError):
    pass


class DeadlineExceeded(ProxyError):
    pass


class RequestError(ProxyError):
    def __init__(self, *, status_code: int | None = None, retryable: bool = False):
        message = "Прокси недоступен или отклонил запрос"
        if status_code is not None:
            message += f" (HTTP {status_code})"
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


@dataclass(frozen=True, slots=True)
class Usage:
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


@dataclass(frozen=True, slots=True)
class Completion:
    text: str = field(repr=False)
    model: str
    usage: Usage | None = None


@dataclass(frozen=True, slots=True)
class RerankHit:
    index: int
    score: float | None = None


def _texts(values: Sequence[str]) -> list[str]:
    if (
        isinstance(values, (str, bytes)) or not isinstance(values, Sequence)
        or not values or any(not isinstance(v, str) or not v.strip() for v in values)
    ):
        raise ConfigurationError("Нужен непустой список непустых текстов")
    return list(values)


def _finite(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Не число")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Неконечное число")
    return result


class ProxyClient:
    def __init__(
        self, settings: Settings, *, transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        observer: Callable[[dict], None] | None = None,
    ):
        self.settings = settings
        self._clock = clock
        self._sleep = sleep
        self._observer = observer
        self._slots = BoundedSemaphore(settings.max_workers)
        self._http = httpx.Client(
            transport=transport, trust_env=False, follow_redirects=False,
            timeout=settings.timeout_seconds,
            limits=httpx.Limits(
                max_connections=settings.max_workers,
                max_keepalive_connections=settings.max_workers,
            ),
        )

    def close(self) -> None:
        self._http.close()

    def _emit(self, event):
        if self._observer is not None:
            try:
                self._observer(event)
            except Exception:
                pass  # Diagnostics must not change model/CSV behavior.

    def __enter__(self) -> "ProxyClient":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    @staticmethod
    def _retry_after(response: httpx.Response) -> float:
        raw = response.headers.get("Retry-After", "0")
        try:
            delay = float(raw)
        except ValueError:
            try:
                when = parsedate_to_datetime(raw)
                if when.tzinfo is None:
                    when = when.replace(tzinfo=timezone.utc)
                delay = (when - datetime.now(timezone.utc)).total_seconds()
            except (ValueError, TypeError, OverflowError):
                return 0
        return max(0.0, delay) if math.isfinite(delay) else 0.0

    def _post(self, route: str, payload: dict, deadline: float | None) -> dict:
        stop = self._clock() + self.settings.operation_timeout_seconds
        if deadline is not None:
            if isinstance(deadline, bool) or not isinstance(deadline, (int, float)) or not math.isfinite(deadline):
                raise ConfigurationError("deadline должен быть конечным monotonic timestamp")
            stop = min(stop, deadline)
        last_error = RequestError(retryable=True)
        for attempt in range(self.settings.max_retries + 1):
            remaining = stop - self._clock()
            if remaining <= 0:
                raise DeadlineExceeded("Исчерпан бюджет времени обращения к прокси")
            if not self._slots.acquire(timeout=remaining):
                raise DeadlineExceeded("Исчерпан бюджет ожидания свободного запроса")
            retry_after = 0.0
            try:
                remaining = stop - self._clock()
                if remaining <= 0:
                    raise DeadlineExceeded("Исчерпан бюджет времени обращения к прокси")
                timeout = min(self.settings.timeout_seconds, remaining)
                attempt_started = self._clock()
                self._emit({'kind': 'http_start'})
                response = None
                transport_failed = False
                try:
                    response = self._http.post(
                        self.settings.base_url + route,
                        headers={"Authorization": "Bearer " + self.settings.api_key},
                        json=payload,
                        timeout=httpx.Timeout(
                            timeout, connect=min(self.settings.connect_timeout_seconds, timeout)
                        ),
                        follow_redirects=False,
                    )
                except httpx.TransportError:
                    # Never propagate provider/transport text or its request object.
                    last_error = RequestError(retryable=True)
                    transport_failed = True
                finally:
                    self._emit({'kind': 'http_end', 'seconds': self._clock() - attempt_started,
                                'status_code': response.status_code if response is not None else None,
                                'transport_failed': transport_failed})
                if response is not None:
                    if self._clock() >= stop:
                        raise DeadlineExceeded("Ответ прокси получен после бюджета времени")
                    code = response.status_code
                    if code in {401, 403}:
                        raise AuthenticationError(
                            f"Прокси отклонил доступ (HTTP {code}); проверьте доступ у организаторов"
                        )
                    if 200 <= code < 300:
                        try:
                            data = response.json()
                        except ValueError:
                            raise ProtocolError("Прокси вернул некорректный JSON") from None
                        if not isinstance(data, dict):
                            raise ProtocolError("Прокси вернул JSON неверной структуры")
                        return data
                    retryable = code in {408, 429} or 500 <= code < 600
                    last_error = RequestError(status_code=code, retryable=retryable)
                    if not retryable:
                        raise last_error
                    retry_after = self._retry_after(response)
            finally:
                self._slots.release()
            if attempt == self.settings.max_retries:
                raise last_error from None
            base = min(
                self.settings.max_retry_delay_seconds,
                self.settings.retry_base_seconds * 2 ** attempt,
            )
            delay = max(retry_after, min(
                self.settings.max_retry_delay_seconds, base + random.uniform(0, base / 4)
            ))
            # A long Retry-After means stop, never retry earlier than requested.
            if delay > self.settings.max_retry_delay_seconds:
                raise last_error from None
            if delay >= stop - self._clock():
                raise DeadlineExceeded("Не хватает бюджета времени для повтора")
            self._emit({'kind': 'retry_wait', 'delay_seconds': delay,
                        'status_code': last_error.status_code})
            if delay:
                self._sleep(delay)
        raise AssertionError("Недостижимое состояние повторов")

    @staticmethod
    def _prepare_messages(messages: Sequence[Mapping[str, str]]) -> list[dict]:
        if isinstance(messages, (str, bytes)) or not isinstance(messages, Sequence) or not messages:
            raise ConfigurationError("Список сообщений пуст или некорректен")
        prepared = []
        for message in messages:
            if (
                not isinstance(message, Mapping) or set(message) != {"role", "content"}
                or not isinstance(message["role"], str)
                or message["role"] not in {"system", "user", "assistant"}
                or not isinstance(message["content"], str) or not message["content"].strip()
            ):
                raise ConfigurationError("Некорректное сообщение для генерации")
            prepared.append(dict(message))
        return prepared

    def generate(
        self, messages: Sequence[Mapping[str, str]], *, max_tokens: int | None = None,
        deadline: float | None = None,
    ) -> str:
        """Lenient generation for the prose answer path.

        An answer cut by the token limit is still an answer, and a missing
        usage block says nothing about its text, so neither is an error here.
        Only an empty reply is: the caller then retries or falls back.
        """
        prepared = self._prepare_messages(messages)
        limit = self.settings.max_tokens if max_tokens is None else max_tokens
        if type(limit) is not int or limit <= 0:
            raise ConfigurationError("max_tokens должен быть положительным целым")
        data = self._post("/chat/completions", {
            "model": self.settings.model, "messages": prepared,
            "temperature": self.settings.temperature,
            "max_tokens": limit, "stream": False,
        }, deadline)
        try:
            text = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ProtocolError("Прокси не вернул текст ответа") from None
        if not isinstance(text, str) or not text.strip():
            raise ProtocolError("Прокси вернул пустой ответ")
        return text

    def complete(
        self, messages: Sequence[Mapping[str, str]], *, deadline: float | None = None,
    ) -> Completion:
        prepared = self._prepare_messages(messages)
        data = self._post("/chat/completions", {
            "model": self.settings.model, "messages": prepared,
            "temperature": self.settings.temperature,
            "max_tokens": self.settings.max_tokens, "stream": False,
        }, deadline)
        try:
            choice = data["choices"][0]
            text = choice["message"]["content"]
            if not isinstance(text, str) or not text.strip() or choice.get("finish_reason") != "stop":
                raise ValueError("Пустой или незавершённый ответ")
            usage = None
            if data.get("usage") is not None:
                counts = [data["usage"][k] for k in ("prompt_tokens", "completion_tokens", "total_tokens")]
                if any(type(n) is not int or n < 0 for n in counts):
                    raise ValueError("Некорректный usage")
                usage = Usage(*counts)
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            raise ProtocolError("Прокси не вернул завершённый текст и корректный usage") from None
        return Completion(text=text, model=self.settings.model, usage=usage)

    def embeddings(self, texts: Sequence[str], *, deadline: float | None = None) -> list[list[float]]:
        if not self.settings.embedding_model:
            raise ConfigurationError("Для embeddings нужен EMB_MODEL из окружения")
        texts = _texts(texts)
        data = self._post("/embeddings", {
            "model": self.settings.embedding_model, "input": texts, "encoding_format": "float",
        }, deadline)
        try:
            items = data["data"]
            if not isinstance(items, list) or len(items) != len(texts):
                raise ValueError("Не все векторы")
            vectors = [None] * len(texts)
            for item in items:
                index = item["index"]
                if type(index) is not int or not 0 <= index < len(texts) or vectors[index] is not None:
                    raise ValueError("Некорректный индекс")
                raw = item["embedding"]
                if not isinstance(raw, list) or not raw:
                    raise ValueError("Пустой вектор")
                vectors[index] = [_finite(v) for v in raw]
            if any(v is None for v in vectors) or len({len(v) for v in vectors}) != 1:
                raise ValueError("Несогласованные векторы")
        except (KeyError, TypeError, ValueError, OverflowError):
            raise ProtocolError("Прокси вернул некорректные embeddings") from None
        return vectors

    def rerank(
        self, query: str, documents: Sequence[str], *, top_n: int | None = None,
        deadline: float | None = None,
    ) -> tuple[RerankHit, ...]:
        if not self.settings.reranker_model:
            raise ConfigurationError("Для rerank нужен RERANKER_MODEL из окружения")
        if not isinstance(query, str) or not query.strip():
            raise ConfigurationError("Для rerank нужен непустой вопрос")
        documents = _texts(documents)
        limit = self.settings.reranker_top_n if top_n is None else top_n
        if type(limit) is not int or limit <= 0:
            raise ConfigurationError("top_n должен быть положительным целым")
        limit = min(limit, len(documents))
        data = self._post("/rerank", {
            "model": self.settings.reranker_model, "query": query,
            "documents": documents, "top_n": limit,
        }, deadline)
        try:
            items = data.get("results", data.get("data"))
            if not isinstance(items, list) or not 1 <= len(items) <= limit:
                raise ValueError("Некорректное число результатов")
            hits = []
            seen = set()
            for item in items:
                index = item["index"]
                if type(index) is not int or not 0 <= index < len(documents) or index in seen:
                    raise ValueError("Некорректный индекс")
                seen.add(index)
                score = item.get("relevance_score", item.get("score"))
                hits.append(RerankHit(index, None if score is None else _finite(score)))
        except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
            raise ProtocolError("Прокси вернул некорректный результат rerank") from None
        return tuple(hits)
