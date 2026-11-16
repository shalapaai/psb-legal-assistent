"""HTTP adapter over shared contracts and retrieval; no model work on import."""

from collections.abc import Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import fields, replace
from datetime import date
import json
import os
from pathlib import Path
from types import MappingProxyType

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from legal_chunks import chunk_documents
from legal_citations import CitedProseEngine, source_title
from legal_client import ProxyClient
from legal_config import Settings
from legal_contracts import (
    Answer, AnswerStatus, Document, Message, MessageRole, Passage, Query,
    SCHEMA_VERSION, require_unique,
)
from legal_engine import Engine, RetrievalEngine
from legal_loader import load_corpus
from legal_prose import ProseEngine
from legal_render import render_answer
from legal_timeline import temporal_context
from legal_validate import validate_answer

MAX_REQUEST_BYTES = 128_000
ROOT = Path(__file__).resolve().parents[2]


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON field')
        result[key] = value
    return result


def _constant(value):
    raise ValueError('Invalid JSON constant')


def decode_query(raw: bytes) -> Query:
    data = json.loads(raw, object_pairs_hook=_object, parse_constant=_constant)
    if not isinstance(data, dict) or set(data) - {f.name for f in fields(Query)}:
        raise ValueError('Expected Query fields')
    history = data.get('history', [])
    ids = data.get('document_ids', [])
    if not isinstance(history, list) or not isinstance(ids, list):
        raise ValueError('Expected JSON arrays')
    messages = []
    for message in history:
        if not isinstance(message, dict) or set(message) != {f.name for f in fields(Message)}:
            raise ValueError('Expected Message fields')
        messages.append(Message(MessageRole(message['role']), message['content']))
    event_date = data.get('event_date')
    if event_date is not None:
        parsed = date.fromisoformat(event_date)
        if parsed.isoformat() != event_date:
            raise ValueError('Expected ISO date')
        event_date = parsed
    return Query(**(data | {'history': tuple(messages), 'document_ids': tuple(ids),
                           'event_date': event_date}))


class ApiService:
    def __init__(self, documents: Sequence[Document], passages: Sequence[Passage],
                 engine: Engine | None = None):
        require_unique(tuple(d.document_id for d in documents), 'documents')
        require_unique(tuple(p.passage_id for p in passages), 'passages')
        self.documents: Mapping[str, Document] = MappingProxyType({d.document_id: d for d in documents})
        self.passages: Mapping[str, Passage] = MappingProxyType({p.passage_id: p for p in passages})
        for passage in passages:
            passage.validate_in(self.documents[passage.document_id])
        self.engine = engine

    def answer(self, query: Query) -> Answer:
        try:
            if self.engine is None:
                raise RuntimeError('Answer service unavailable')
            result = self.engine.answer(query)
            validate_answer(result, query, self.documents, self.passages)
            if query.document_ids and any(s.document_id not in query.document_ids for s in result.sources):
                raise ValueError('Answer outside document selection')
            return result
        except Exception:
            reason = 'Сервис ответа недоступен или результат не прошёл проверку.'
            result = Answer(query.request_id, AnswerStatus.TECHNICAL_ERROR, reason, reason=reason)
            return replace(result, answer_text=render_answer(result, {}, {}))


def answer_engine(documents: Sequence[Document], passages: Sequence[Passage], client,
                  settings: Settings) -> Engine:
    def retrieval(selected_documents, selected_passages):
        return RetrievalEngine(selected_documents, selected_passages, client, top_k=settings.top_k)

    def prose(selected_documents, selected_passages):
        return ProseEngine(selected_documents, selected_passages, client,
                           retrieval=retrieval(selected_documents, selected_passages),
                           max_tokens=settings.max_tokens)

    if settings.answer_mode != 'prose':
        return retrieval(documents, passages)
    return CitedProseEngine(prose(documents, passages), documents, passages, scoped=prose)


def web_documents(documents: Sequence[Document]) -> tuple[Document, ...]:
    return tuple(replace(d, title=source_title(d)) for d in documents)


def create_app(service: ApiService | None = None, *, data_dir: Path | None = None,
               static_dir: Path | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        client = None
        try:
            if service is not None:
                app.state.service = service
            else:
                try:
                    corpus = load_corpus(data_dir)
                    passages = chunk_documents(corpus.documents)
                    names = ('LLM_BASE_URL', 'OPENAI_BASE_URL', 'BASE_URL', 'LLM_API_KEY',
                             'OPENAI_API_KEY', 'LLM_MODEL', 'OPENAI_MODEL', 'GEN_MODEL')
                    engine = None
                    if any(os.environ.get(name, '').strip() not in {'', name} for name in names):
                        settings = Settings.from_env()
                        client = ProxyClient(settings)
                        engine = answer_engine(corpus.documents, passages, client, settings)
                    app.state.service = ApiService(web_documents(corpus.documents), passages, engine)
                except Exception:
                    raise RuntimeError('API startup failed: check corpus and proxy configuration.') from None
            yield
        finally:
            if client is not None:
                client.close()

    app = FastAPI(title='ПСБ — юридический ассистент', version=SCHEMA_VERSION, lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        return JSONResponse({'detail': 'Некорректный запрос.'}, status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request, exc):
        messages = {404: 'Источник или маршрут не найден.', 405: 'Метод не поддерживается.'}
        return JSONResponse({'detail': messages.get(exc.status_code, 'Запрос отклонён.')},
                            status_code=exc.status_code)

    @app.get('/api/health')
    def health():
        current = app.state.service
        return {'status': 'ready', 'schema_version': SCHEMA_VERSION,
                'documents': len(current.documents), 'passages': len(current.passages),
                'answer_service_configured': current.engine is not None}

    @app.get('/api/documents')
    def documents():
        return [{k: v for k, v in d.to_dict().items() if k != 'text'}
                for d in app.state.service.documents.values()]

    def document_by_id(document_id):
        document = app.state.service.documents.get(document_id)
        if document is None:
            raise HTTPException(404)
        return document

    @app.get('/api/documents/{document_id}')
    def document(document_id: str):
        return document_by_id(document_id).to_dict()

    @app.get('/api/documents/{document_id}/original')
    def original(document_id: str):
        return PlainTextResponse(document_by_id(document_id).text,
                                 headers={'Content-Disposition': 'inline; filename="document.txt"'})

    @app.get('/api/passages/{passage_id}')
    def passage(passage_id: str):
        selected = app.state.service.passages.get(passage_id)
        if selected is None:
            raise HTTPException(404)
        return selected.to_dict()

    async def read_query(request: Request):
        if request.headers.get('content-type', '').split(';', 1)[0].strip().lower() != 'application/json':
            return JSONResponse({'detail': 'Нужен application/json.'}, status_code=415)
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > MAX_REQUEST_BYTES:
                return JSONResponse({'detail': 'Запрос слишком большой.'}, status_code=413)
        try:
            query = decode_query(bytes(raw))
        except (ValueError, TypeError, KeyError, RecursionError, UnicodeError):
            return JSONResponse({'detail': 'Ожидается корректный Query v0.2.'}, status_code=422)
        current = app.state.service
        if any(did not in current.documents for did in query.document_ids):
            return JSONResponse({'detail': 'Неизвестный document_id.'}, status_code=422)
        return query

    @app.post('/api/source-context')
    async def source_context(request: Request):
        """Read selected metadata for this Query; no generation or session memory."""
        query = await read_query(request)
        if isinstance(query, JSONResponse):
            return query
        if not query.document_ids:
            return JSONResponse({'detail': 'Укажите документы оснований.'}, status_code=422)
        documents = tuple(app.state.service.documents[did] for did in query.document_ids)
        context = await run_in_threadpool(temporal_context, query, documents)
        return JSONResponse({'request_id': query.request_id, **context})

    @app.post('/api/questions', openapi_extra={'requestBody': {'required': True, 'content': {
        'application/json': {'schema': {'type': 'object'}, 'example': {
            'request_id': 'web-001', 'question': 'Какая арендная плата по А-08/2024?',
            'history': [], 'event_date': None, 'document_ids': [],
        }}}}})
    async def question(request: Request):
        query = await read_query(request)
        if isinstance(query, JSONResponse):
            return query
        current = app.state.service
        result = await run_in_threadpool(current.answer, query)
        code = 503 if result.status is AnswerStatus.TECHNICAL_ERROR else 200
        return JSONResponse(result.to_dict(), status_code=code)

    @app.api_route('/api/{unknown:path}', methods=['GET', 'POST'])
    def unknown_api(unknown: str):
        raise HTTPException(404)

    assets = static_dir if static_dir is not None else ROOT / 'frontend/dist'
    if assets.is_dir():
        app.mount('/', StaticFiles(directory=assets, html=True), name='frontend')
    return app


app = create_app()
