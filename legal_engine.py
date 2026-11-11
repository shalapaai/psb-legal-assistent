"""Shared engine boundary; retrieval and generation arrive in later tasks."""

from typing import Protocol

from legal_contracts import Answer, Query


class Engine(Protocol):
    def answer(self, query: Query) -> Answer:
        """Answer this request without retaining another request's history."""
        ...


class EngineNotConfigured(RuntimeError):
    """The project skeleton has no connected retrieval/generation pipeline yet."""


def answer(query: Query) -> Answer:
    """Single boundary for batch and web; no fake legal answers in the scaffold."""
    if not isinstance(query, Query):
        raise TypeError("Ожидается Query")
    raise EngineNotConfigured("Поиск и генерация ещё не подключены к общему движку")
