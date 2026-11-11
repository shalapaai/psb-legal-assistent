"""CSV adapter for the shared engine. No API calls or environment reads on import."""

from collections.abc import Sequence
import csv
import os
from pathlib import Path
import re
import tempfile

from legal_contracts import Answer, AnswerStatus, Message, MessageRole, Query
from legal_engine import Engine


class BatchError(ValueError):
    """Safe input/output diagnostics; no raw row values or provider messages."""


_ROLE = re.compile(r'^(Пользователь|Ассистент):[ \t]*', re.MULTILINE)


def _query(request_id: str, text: str) -> Query:
    # Parse only the documented, alternating textual dialogue convention.
    # Ambiguous/other encodings remain intact for the generator, never eval().
    marks = list(_ROLE.finditer(text))
    roles = [m.group(1) for m in marks]
    if (marks and not text[:marks[0].start()].strip()
            and roles == ['Пользователь' if i % 2 == 0 else 'Ассистент'
                          for i in range(len(marks))]
            and roles[-1] == 'Пользователь'):
        contents = [text[m.end():marks[i + 1].start() if i + 1 < len(marks) else len(text)].strip()
                    for i, m in enumerate(marks)]
        if all(contents):
            history = tuple(Message(MessageRole.USER if i % 2 == 0 else MessageRole.ASSISTANT, t)
                            for i, t in enumerate(contents[:-1]))
            return Query(request_id, contents[-1], history=history)
    return Query(request_id, text)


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


def run_batch(data_dir: Path | str, output: Path | str = 'submission.csv') -> int:
    """Build corpus/index once, share one configured client across independent IDs."""
    queries = read_queries(Path(data_dir) / 'questions.csv')
    if not queries:
        write_submission(queries, (), output)
        return 0
    from legal_chunks import chunk_documents
    from legal_client import ProxyClient
    from legal_config import Settings
    from legal_engine import RetrievalEngine
    from legal_loader import load_corpus

    settings = Settings.from_env()
    corpus = load_corpus(data_dir)
    passages = chunk_documents(corpus.documents)
    with ProxyClient(settings) as client:
        engine = RetrievalEngine(corpus.documents, passages, client, top_k=settings.top_k)
        rows = process_queries(queries, engine)
    write_submission(queries, rows, output)
    return len(rows)
