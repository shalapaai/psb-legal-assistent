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
PROSE_TEMPERATURE = 0.0
RETRY_WORKERS = 2
RETRY_WAIT_MULTIPLIERS = (1, 3, 6, 12, 12, 12, 12)
RETRY_RESERVE_SECONDS = 90


def retry_wait_seconds() -> float:
    try:
        value = float(os.environ.get('BATCH_RETRY_WAIT_SECONDS', '5'))
    except ValueError:
        return 5.0
    return min(max(value, 0.0), 60.0)


def retry_failed(failed, queries, answer_one, send, deadline, *, workers, base_wait, clock=None, sleep=None):
    """Re-ask questions that got only the fallback quote while time remains.

    An overloaded proxy answers 429/503 for a while; the first pass spends a
    few seconds of retries and degrades to a quote the judge scores as a loss,
    while most of the 20-minute budget is unused. Fewer workers and growing
    pauses give the proxy room; a row is replaced only by a real answer.
    """
    import time
    from concurrent.futures import ThreadPoolExecutor

    clock = clock or time.monotonic
    sleep = sleep or time.sleep
    remaining = list(failed)
    for multiplier in RETRY_WAIT_MULTIPLIERS:
        pause = base_wait * multiplier
        if not remaining or clock() + pause >= deadline - RETRY_RESERVE_SECONDS:
            break
        sleep(pause)
        with ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix='legal-retry') as pool:
            results = list(pool.map(lambda index: (index, answer_one(queries[index])), remaining))
        remaining = []
        for index, (row, status) in results:
            if status == 'technical_error':
                remaining.append(index)
            else:
                send(('row', index, row))
    return remaining


class BatchError(ValueError):
    """Safe input/output diagnostics; no raw row values or provider messages."""


def submission_settings(settings):
    """Greedy decoding for the prose answer: the same ZIP scored 41.103 and 33.197.

    A non-zero TEMPERATURE from the task configuration adds sampling noise to
    every answer; the judge zeroes a question for one invented detail.
    """
    if settings.answer_mode != 'prose':
        return settings
    from dataclasses import replace

    return replace(settings, temperature=PROSE_TEMPERATURE)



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


def _batch_worker(queries, data_dir, deadline, connection, observe=False):
    """Child owns the HTTP client; the supervisor can terminate stalled I/O."""
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
    from threading import Lock, local
    import time
    from legal_chunks import chunk_documents
    from legal_client import ProxyClient
    from legal_config import Settings
    from legal_engine import RetrievalEngine
    from legal_loader import load_corpus

    request = local()
    send_lock = Lock()

    def send(message):
        # Connection.send is not safe for concurrent writers: protect full frames.
        with send_lock:
            connection.send(message)

    def emit(event):
        if observe:
            try:
                send(('telemetry', event | {'request_id': getattr(request, 'request_id', None)}))
            except (OSError, EOFError):
                pass

    def stage(name, started):
        emit({'kind': 'stage', 'name': name, 'seconds': time.monotonic() - started})

    try:
        settings = submission_settings(Settings.from_env())
        started = time.monotonic()
        corpus = load_corpus(data_dir)
        stage('load_corpus', started)
        started = time.monotonic()
        passages = chunk_documents(corpus.documents)
        stage('chunk', started)
        options = {'observer': emit} if observe else {}
        with ProxyClient(settings, **options) as raw_client:
            client = raw_client
            if observe:
                from legal_observability import ObservedClient, configuration_fingerprint, corpus_fingerprint
                client = ObservedClient(raw_client, emit)
                emit({'kind': 'prepared', 'corpus_sha256': corpus_fingerprint(corpus),
                      'configuration_sha256': configuration_fingerprint(settings),
                      'documents': len(corpus.documents), 'passages': len(passages),
                      'max_workers': settings.max_workers})
            started = time.monotonic()
            engine = RetrievalEngine(corpus.documents, passages, client, top_k=settings.top_k)
            if settings.answer_mode == 'prose':
                from legal_prose import ProseEngine

                engine = ProseEngine(corpus.documents, passages, client, retrieval=engine,
                                     max_tokens=settings.max_tokens)
            stage('index', started)
            def answer_one(query):
                request.request_id = query.request_id
                started = time.monotonic()
                emit({'kind': 'request_start'})
                status = 'technical_error'
                try:
                    if time.monotonic() >= deadline:
                        row, status = _timeout_row(query), 'deadline_exceeded'
                    else:
                        result = engine.answer(query, deadline=deadline)
                        if result.request_id != query.request_id:
                            raise ValueError()
                        row = result.to_submission_row()
                        status = result.status.value
                except Exception:
                    row = _timeout_row(query) if time.monotonic() >= deadline else _technical_row(query)
                    if time.monotonic() >= deadline:
                        status = 'deadline_exceeded'
                finally:
                    emit({'kind': 'request_done', 'seconds': time.monotonic() - started, 'status': status})
                    del request.request_id
                return row, status

            workers = min(settings.max_workers, len(queries))
            scheduled = iter(enumerate(queries))
            completed = 0
            failed = []
            # Keep only MAX_WORKERS futures, not an unbounded queue of hidden N.
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix='legal-query') as pool:
                pending = {}

                def submit_next():
                    if time.monotonic() < deadline:
                        item = next(scheduled, None)
                        if item is not None:
                            index, query = item
                            pending[pool.submit(answer_one, query)] = index

                for _ in range(workers):
                    submit_next()
                try:
                    while pending and time.monotonic() < deadline:
                        done, _ = wait(pending, timeout=max(0, deadline - time.monotonic()),
                                       return_when=FIRST_COMPLETED)
                        if not done:
                            break
                        for future in done:
                            index = pending.pop(future)
                            row, status = future.result()
                            send(('row', index, row))
                            if status == 'technical_error':
                                failed.append(index)
                            completed += 1
                            submit_next()
                finally:
                    for future in pending:
                        future.cancel()
            retry_failed(failed, queries, answer_one, send, deadline,
                         workers=min(RETRY_WORKERS, workers), base_wait=retry_wait_seconds())
            # If HTTP stalls, the parent still terminates this entire process at
            # the same deadline; no executor thread can hold the supervisor open.
        if completed == len(queries):
            send(('done',))
    except Exception:
        try:
            send(('error',))
        except (OSError, EOFError):
            pass
    finally:
        connection.close()


def _run_batch(data_dir, output, *, timeout_seconds, report, started_at) -> int:
    """Supervised wall-clock budget, with a full atomic CSV after each result.

    Default reserves 30 seconds of the platform's 1200 for finalization. The
    child is terminated on budget expiry, including stalled reads/initialization.
    """
    import multiprocessing
    import time

    deadline = started_at + timeout_seconds
    started = time.monotonic()
    queries = read_queries(Path(data_dir) / 'questions.csv')
    if report:
        report.queries(queries)
        report.stage('read_queries', time.monotonic() - started)

    def save_csv(current):
        started = time.monotonic()
        write_submission(queries, current, output)
        if report:
            report.stage('csv_write', time.monotonic() - started)
            report.save()

    rows = [_pending_row(query) for query in queries]
    save_csv(rows)
    if not queries:
        return 0
    if time.monotonic() >= deadline:
        save_csv([_timeout_row(query) for query in queries])
        if report:
            report.outcome = 'deadline_exceeded'
        return len(rows)
    context = multiprocessing.get_context('spawn')
    receiver, sender = context.Pipe(duplex=False)
    arguments = (queries, data_dir, deadline, sender) + ((True,) if report else ())
    worker = context.Process(target=_batch_worker, args=arguments, daemon=True)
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
            if message[0] == 'telemetry':
                if report:
                    report.event(message[1])
                continue
            _, index, row = message
            rows[index] = row
            save_csv(rows)
            completed.add(index)
            if report:
                report.checkpoint(index)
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
    save_csv(rows)
    if report:
        report.outcome = 'deadline_exceeded' if expired else 'completed'
    if failed or (not expired and (not done or len(completed) != len(queries))):
        raise BatchError('Рабочий процесс batch завершился с техническим сбоем; полный CSV сохранён')
    return len(rows)


def run_batch(data_dir: Path | str, output: Path | str = 'submission.csv', *,
              timeout_seconds: float = DEFAULT_BATCH_TIMEOUT_SECONDS,
              report_path: Path | str | None = None, run_mode: str = 'unverified',
              revision: str | None = None) -> int:
    """Run batch with optional separate, checkpointed, text-free telemetry."""
    import sys
    import time
    import math

    if (isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= DEFAULT_BATCH_TIMEOUT_SECONDS):
        raise BatchError('Бюджет batch должен быть от 0 до 1170 секунд')
    started = time.monotonic()
    report = None
    if report_path is not None:
        from legal_observability import RunReport
        report = RunReport(report_path, output=output, mode=run_mode, revision=revision,
                           started=started, timeout_seconds=timeout_seconds)
    try:
        return _run_batch(data_dir, output, timeout_seconds=timeout_seconds,
                          report=report, started_at=started)
    except BaseException:
        if report:
            report.outcome = 'technical_error'
        raise
    finally:
        if report:
            report.finish(report.outcome)
            if not report.saved:
                print('Технический отчёт недоступен; проверьте отдельный путь JSON.', file=sys.stderr)
