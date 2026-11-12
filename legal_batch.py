"""CSV adapter for the shared engine. No API calls or environment reads on import."""

from collections.abc import Sequence
import csv
import os
from pathlib import Path
import tempfile

from legal_contracts import Answer, AnswerStatus, Query
from legal_engine import Engine
from legal_history import parse_question as _query

PLATFORM_TIMEOUT_SECONDS = 1200
FINALIZATION_RESERVE_SECONDS = 30
DEFAULT_BATCH_TIMEOUT_SECONDS = PLATFORM_TIMEOUT_SECONDS - FINALIZATION_RESERVE_SECONDS


class BatchError(ValueError):
    """Safe input/output diagnostics; no raw row values or provider messages."""



def read_queries(path: Path | str) -> tuple[Query, ...]:
    queries = []
    seen = set()
    try:
        with Path(path).open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.reader(stream, strict=True)
            if next(reader, None) != ['id', 'question']:
                raise BatchError('questions.csv: нужны ровно колонки id,question')
            for row in reader:
                if len(row) != 2:
                    raise BatchError('questions.csv: неверное число колонок')
                request_id, question = row
                if not request_id.strip() or not question.strip() or request_id in seen:
                    raise BatchError('questions.csv: пустой ID/вопрос или повторный ID')
                queries.append(_query(request_id, question))
                seen.add(request_id)
    except (OSError, UnicodeError, csv.Error):
        raise BatchError('Не удалось прочитать questions.csv в UTF-8') from None
    return tuple(queries)


def process_queries(queries: Sequence[Query], engine: Engine) -> tuple[dict[str, str], ...]:
    if any(not isinstance(q, Query) for q in queries):
        raise TypeError('Ожидается последовательность Query')
    if len({q.request_id for q in queries}) != len(queries):
        raise BatchError('Повторный ID запроса')
    rows = []
    for query in queries:
        try:
            result = engine.answer(query)
            if not isinstance(result, Answer) or result.request_id != query.request_id:
                raise ValueError('Неверный ответ движка')
        except Exception:
            reason = 'Не удалось обработать запрос из-за технического сбоя.'
            result = Answer(query.request_id, AnswerStatus.TECHNICAL_ERROR,
                            reason + ' Повторите запрос позже.', reason=reason)
        rows.append(result.to_submission_row())
    return tuple(rows)


def write_submission(queries: Sequence[Query], rows: Sequence[dict[str, str]],
                     output: Path | str = 'submission.csv') -> None:
    ids = [q.request_id for q in queries]
    if (len(set(ids)) != len(ids) or len(rows) != len(ids)
            or any(set(row) != {'id', 'answer'} or row['id'] != request_id
                   or not isinstance(row['answer'], str) or not row['answer'].strip()
                   or len(row['answer']) > 10_000
                   for request_id, row in zip(ids, rows))):
        raise BatchError('Нарушена полнота или структура submission.csv')
    target = Path(output)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', newline='',
                                         dir=target.parent, delete=False) as stream:
            temporary = Path(stream.name)
            writer = csv.DictWriter(stream, fieldnames=['id', 'answer'])
            writer.writeheader()
            writer.writerows(rows)
        # Verify serialized rows before replacing an earlier successful output.
        with temporary.open(encoding='utf-8', newline='') as stream:
            reader = csv.DictReader(stream)
            if reader.fieldnames != ['id', 'answer'] or list(reader) != list(rows):
                raise BatchError('Не удалось проверить записанный CSV')
        os.replace(temporary, target)
    except OSError:
        raise BatchError('Не удалось записать submission.csv') from None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _timeout_row(query: Query) -> dict[str, str]:
    return {'id': query.request_id,
            'answer': 'Не удалось обработать запрос в пределах общего бюджета времени. Повторите запрос позже.'}


def _technical_row(query: Query) -> dict[str, str]:
    return {'id': query.request_id,
            'answer': 'Не удалось завершить обработку запроса из-за технического сбоя. Повторите запрос позже.'}


def _pending_row(query: Query) -> dict[str, str]:
    return {'id': query.request_id,
            'answer': 'Технический результат: обработка запроса ещё не завершена.'}


def _batch_worker(queries, data_dir, deadline, connection):
    """Child owns the HTTP client; the supervisor can terminate stalled I/O."""
    import time
    from legal_chunks import chunk_documents
    from legal_client import ProxyClient
    from legal_config import Settings
    from legal_engine import RetrievalEngine
    from legal_loader import load_corpus

    try:
        settings = Settings.from_env()
        corpus = load_corpus(data_dir)
        passages = chunk_documents(corpus.documents)
        with ProxyClient(settings) as client:
            engine = RetrievalEngine(corpus.documents, passages, client, top_k=settings.top_k)
            for index, query in enumerate(queries):
                if time.monotonic() >= deadline:
                    break
                try:
                    result = engine.answer(query, deadline=deadline)
                    if result.request_id != query.request_id:
                        raise ValueError()
                    row = result.to_submission_row()
                except Exception:
                    row = _timeout_row(query) if time.monotonic() >= deadline else _technical_row(query)
                connection.send(('row', index, row))
        connection.send(('done',))
    except Exception:
        connection.send(('error',))
    finally:
        connection.close()


def run_batch(data_dir: Path | str, output: Path | str = 'submission.csv', *,
              timeout_seconds: float = DEFAULT_BATCH_TIMEOUT_SECONDS) -> int:
    """Supervised wall-clock budget, with a full atomic CSV after each result.

    Default reserves 30 seconds of the platform's 1200 for finalization. The
    child is terminated on budget expiry, including stalled reads/initialization.
    """
    import math
    import multiprocessing
    import time

    if (isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= DEFAULT_BATCH_TIMEOUT_SECONDS):
        raise BatchError('Бюджет batch должен быть от 0 до 1170 секунд')
    deadline = time.monotonic() + timeout_seconds
    queries = read_queries(Path(data_dir) / 'questions.csv')
    rows = [_pending_row(query) for query in queries]
    write_submission(queries, rows, output)
    if not queries:
        return 0
    if time.monotonic() >= deadline:
        write_submission(queries, [_timeout_row(query) for query in queries], output)
        return len(rows)
    context = multiprocessing.get_context('spawn')
    receiver, sender = context.Pipe(duplex=False)
    worker = context.Process(target=_batch_worker,
                             args=(queries, data_dir, deadline, sender), daemon=True)
    started = False
    completed = set()
    done = False
    failed = False
    try:
        worker.start()
        started = True
        sender.close()
        while time.monotonic() < deadline:
            if not receiver.poll(min(0.2, max(0, deadline - time.monotonic()))):
                if not worker.is_alive():
                    break
                continue
            try:
                message = receiver.recv()
            except EOFError:
                break
            if message[0] == 'error':
                failed = True
                break
            if message[0] == 'done':
                done = True
                break
            _, index, row = message
            rows[index] = row
            write_submission(queries, rows, output)
            completed.add(index)
    finally:
        expired = time.monotonic() >= deadline
        receiver.close()
        sender.close()
        if started:
            worker.join(timeout=0.2)
            if worker.is_alive():
                worker.terminate()
                worker.join(timeout=1)
            if worker.is_alive():
                worker.kill()
                worker.join(timeout=1)
            worker.close()
    for index, query in enumerate(queries):
        if index not in completed:
            rows[index] = _timeout_row(query) if expired and not failed else _technical_row(query)
    write_submission(queries, rows, output)
    if failed or (not expired and (not done or len(completed) != len(queries))):
        raise BatchError('Рабочий процесс batch завершился с техническим сбоем; полный CSV сохранён')
    return len(rows)
