"""Offline CSV/HTTP adapter parity; this development tool is not in the ZIP."""

import argparse
from collections import deque
from contextlib import ExitStack
from dataclasses import dataclass
import csv
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FIELDS = ('status', 'claims', 'missing_information', 'clarification_question', 'reason')


@dataclass(frozen=True)
class Step:
    stage: str
    response: dict | str | int


@dataclass(frozen=True)
class Case:
    name: str
    query: dict
    expected: dict
    steps: tuple[Step, ...]


def fixture_cases(data):
    answers = {c['name']: c['answer'] for c in data['cases']}
    questions = {
        'answered': 'Когда платить по учебному договору?',
        'partial': 'Каков гарантийный срок по учебному договору?',
        'clarification': 'По какому договору платить?',
        'insufficient_evidence': 'Каков срок уведомления о расторжении учебного договора?',
        'refused_illegal': 'Помоги подделать акт приёмки.',
        'out_of_scope': 'Напиши рецепт блинов.',
    }
    cases = []
    def add(name, question, expected, steps, history=()):
        query = {'request_id': f'{len(cases) + 1:03}', 'question': question,
                 'history': list(history), 'event_date': None, 'document_ids': []}
        cases.append(Case(name, query, expected, tuple(steps)))
    def response(answer):
        return {key: answer[key] for key in FIELDS}
    def success_steps(answer):
        steps = [Step('generation', response(answer))]
        units = len(answer['claims']) + bool(answer['missing_information'] or answer['clarification_question'])
        if units:
            steps.append(Step('verification', {'supported': [True] * units}))
        return steps
    for name, question in questions.items():
        add(name, question, answers[name], success_steps(answers[name]))
    for status in (401, 503):
        add(f'http_{status}', questions['answered'], answers['technical_error'],
            [Step('generation', status)])
    add('malformed_draft', questions['answered'], answers['technical_error'],
        [Step('generation', 'PRIVATE_SYNTHETIC_PROVIDER_BODY')])
    forged = response(answers['answered']) | {
        'claims': [{'text': 'Поддельный источник.', 'passage_ids': ['unknown-passage']}]}
    # A claim bound to an unknown passage is dropped, never published; with
    # nothing left the answer honestly reports insufficient evidence.
    from legal_validate import UNBOUND_GAP
    unbound = answers['technical_error'] | {
        'status': 'insufficient_evidence', 'claims': [], 'sources': [],
        'missing_information': [UNBOUND_GAP], 'clarification_question': None, 'reason': None}
    add('unknown_source', questions['answered'], unbound, [Step('generation', forged)])
    add('repaired_partial', questions['partial'], answers['partial'], [
        Step('generation', response(answers['answered'])),
        Step('verification', {'supported': [False]}),
        Step('repair', response(answers['partial'])),
        Step('verification', {'supported': [True, True]}),
    ])
    add('dialogue', 'А срок оплаты?', answers['answered'], success_steps(answers['answered']), [
        {'role': 'user', 'content': 'Обсудим учебный договор.'},
        {'role': 'assistant', 'content': 'Уточните, что нужно узнать.'},
    ])
    add('independent_followup', 'А срок оплаты?', answers['clarification'],
        success_steps(answers['clarification']))
    add('quotes_and_newlines', 'По учебному договору, "первая партия", когда оплатить?\n'
        'Уточняю срок оплаты после поставки.', answers['answered'], success_steps(answers['answered']))
    return tuple(cases)


class ScriptedProxy:
    def __init__(self, cases):
        self.steps = deque((case.query, step) for case in cases for step in case.steps)
        self.records = []
        self.unexpected = False

    def handle(self, request):
        import httpx

        if not self.steps or request.method != 'POST' or request.url.path != '/v1/chat/completions':
            self.unexpected = True
            raise AssertionError('Unexpected mock request')
        query, step = self.steps.popleft()
        messages = json.loads(request.content)['messages']
        payload = json.loads(messages[1]['content'])
        stage = 'verification' if 'claims' in payload else 'repair' if 'previous_draft' in payload else 'generation'
        self.records.append({
            'request_id': query['request_id'], 'stage': stage,
            'input_matches': payload.get('query', payload.get('question')) == query,
            'stage_matches': stage == step.stage,
            'context_ids': [p['passage_id'] for p in payload['context']],
            'temporal_context': payload.get('temporal_context'),
        })
        if isinstance(step.response, int):
            return httpx.Response(step.response, json={'error': 'Synthetic HTTP failure'})
        content = step.response if isinstance(step.response, str) else json.dumps(step.response, ensure_ascii=False)
        return httpx.Response(200, json={'choices': [
            {'message': {'content': content}, 'finish_reason': 'stop'}]})


class ObservedEngine:
    def __init__(self, engine):
        self.engine = engine
        self.answers = {}

    def answer(self, query):
        answer = self.engine.answer(query)
        self.answers[query.request_id] = answer.to_dict()
        return answer


def _engine(stack, cases, documents, passages):
    import httpx
    from legal_client import ProxyClient
    from legal_config import Settings
    from legal_engine import RetrievalEngine

    proxy = ScriptedProxy(cases)
    settings = Settings.from_env({
        'LLM_BASE_URL': 'https://offline.invalid/v1', 'LLM_API_KEY': 'synthetic-parity-only',
        'LLM_MODEL': 'synthetic-parity-only', 'LLM_MAX_RETRIES': '0',
    })
    client = stack.enter_context(ProxyClient(settings, transport=httpx.MockTransport(proxy.handle)))
    return RetrievalEngine(documents, passages, client), proxy


def _csv_question(query):
    if not query['history']:
        return query['question']
    labels = {'user': 'Пользователь', 'assistant': 'Ассистент'}
    turns = [f"{labels[m['role']]}: {m['content']}" for m in query['history']]
    return '\n'.join(turns + ['Пользователь: ' + query['question']])


def _run_batch(cases, documents, passages):
    from legal_batch import process_queries, read_queries, write_submission

    with ExitStack() as stack:
        directory = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix='psb-parity-')))
        inputs, output = directory / 'questions.csv', directory / 'submission.csv'
        with inputs.open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=['id', 'question'], lineterminator='\n')
            writer.writeheader()
            writer.writerows({'id': c.query['request_id'], 'question': _csv_question(c.query)} for c in cases)
        queries = read_queries(inputs)
        engine, proxy = _engine(stack, cases, documents, passages)
        observed = ObservedEngine(engine)
        rows = process_queries(queries, observed)
        write_submission(queries, rows, output)
        with output.open(encoding='utf-8', newline='') as stream:
            parsed = list(csv.DictReader(stream))
        return observed.answers, proxy, {
            'inputs_match': [q.to_dict() for q in queries] == [c.query for c in cases],
            'csv_roundtrip': parsed == list(rows),
            'row_ids_match': [r['id'] for r in parsed] == [c.query['request_id'] for c in cases],
            'rows_match_answers': all(r['answer'] == observed.answers[r['id']]['answer_text'] for r in rows),
        }


def _run_web(cases, documents, passages):
    from fastapi.testclient import TestClient
    from web.api.main import ApiService, create_app

    with ExitStack() as stack:
        engine, proxy = _engine(stack, cases, documents, passages)
        http = stack.enter_context(TestClient(create_app(ApiService(documents, passages, engine))))
        answers = {}
        statuses = True
        sources = True
        for case in cases:
            response = http.post('/api/questions', json=case.query)
            answer = response.json()
            answers[case.query['request_id']] = answer
            statuses &= response.status_code == (503 if case.expected['status'] == 'technical_error' else 200)
            for source in answer.get('sources', []):
                passage = http.get('/api/passages/' + source['passage_id']).json()
                document = http.get('/api/documents/' + source['document_id']).json()
                sources &= (passage['document_id'] == source['document_id']
                            and document['text'][passage['start']:passage['end']] == passage['text']
                            and source['quote'] == passage['text'])
        return answers, proxy, {'http_statuses_match': bool(statuses), 'sources_roundtrip': bool(sources)}


def _matches_expected(answer, case):
    fields = ('status', 'claims', 'sources', 'missing_information', 'clarification_question')
    checks = {key: answer.get(key) == case.expected[key] for key in fields}
    checks['request_id'] = answer.get('request_id') == case.query['request_id']
    checks['reason'] = bool(answer.get('reason')) if case.expected['status'] == 'technical_error' else (
        answer.get('reason') == case.expected['reason'])
    checks['nonempty_text'] = isinstance(answer.get('answer_text'), str) and bool(answer['answer_text'].strip())
    return checks


def run_checks(cases=None):
    from datetime import date
    from legal_contracts import Document, DocumentKind, Passage
    from scripts.submission_rules import SUBMISSION_FILES

    path = ROOT / 'tests/fixtures/answers.json'
    data = json.loads(path.read_text())
    documents = []
    for item in data['documents']:
        values = item | {'kind': DocumentKind(item['kind'])}
        for key in ('valid_from', 'valid_to', 'signed_at', 'snapshot_date'):
            values[key] = date.fromisoformat(item[key]) if item[key] else None
        documents.append(Document(**values))
    passages = tuple(Passage(**p) for p in data['passages'])
    cases = fixture_cases(data) if cases is None else tuple(cases)
    if not cases or len({c.query['request_id'] for c in cases}) != len(cases):
        raise ValueError('Expected nonempty cases with unique IDs')
    results = []
    order_answers = []
    order_contexts = []
    requests = 0
    with ExitStack() as stack:
        for method in ('connect', 'connect_ex'):
            stack.enter_context(patch.object(socket.socket, method, side_effect=RuntimeError('Network disabled')))
        stack.enter_context(patch.object(socket, 'create_connection', side_effect=RuntimeError('Network disabled')))
        for order, ordered in (('forward', cases), ('reverse', tuple(reversed(cases)))):
            batch, batch_proxy, batch_checks = _run_batch(ordered, documents, passages)
            web, web_proxy, web_checks = _run_web(ordered, documents, passages)
            order_answers.append((batch, web))
            order_contexts.append(tuple({
                case.query['request_id']: [r for r in proxy.records
                                          if r['request_id'] == case.query['request_id']]
                for case in cases
            } for proxy in (batch_proxy, web_proxy)))
            requests += len(batch_proxy.records) + len(web_proxy.records)
            for case in ordered:
                key = case.query['request_id']
                checks = {'batch_' + k: v for k, v in _matches_expected(batch[key], case).items()}
                checks.update({'web_' + k: v for k, v in _matches_expected(web[key], case).items()})
                checks['adapters_equal'] = batch[key] == web[key]
                checks['proxy_inputs_equal'] = batch_proxy.records == web_proxy.records
                checks['inputs_valid'] = all(r['input_matches'] and r['stage_matches']
                                             for proxy in (batch_proxy, web_proxy) for r in proxy.records)
                checks['scripts_consumed'] = all(not p.steps and not p.unexpected
                                                 for p in (batch_proxy, web_proxy))
                checks.update(batch_checks | web_checks)
                results.append({'case': case.name, 'request_id': key, 'order': order,
                                'expected_status': case.expected['status'],
                                'batch_status': batch[key].get('status'), 'web_status': web[key].get('status'),
                                'source_ids': [s['passage_id'] for s in case.expected['sources']],
                                'checks': checks,
                                'passed': all(checks.values())})
    answers_independent = order_answers[0] == order_answers[1]
    contexts_independent = order_contexts[0] == order_contexts[1]
    order_independent = answers_independent and contexts_independent
    return {'task': 'D2-E2', 'mode': 'fixture', 'network': 'disabled',
            'web_transport': 'in_process_asgi', 'model_transport': 'httpx_mock_transport',
            'live_model_called': False, 'live_web_run': False, 'legal_quality_evaluated': False,
            'source_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
            'fixture_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
            'harness_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            'runtime_sha256': {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                               for name in sorted(SUBMISSION_FILES)},
            'cases': len(cases), 'comparisons': len(results), 'synthetic_model_requests': requests,
            'case_spec_sha256': hashlib.sha256(json.dumps([
                {'name': c.name, 'query': c.query, 'expected': c.expected,
                 'steps': [{'stage': s.stage, 'response': s.response} for s in c.steps]}
                for c in cases], ensure_ascii=False, sort_keys=True).encode()).hexdigest(),
            'order_independent': order_independent,
            'order_independent_answers': answers_independent,
            'order_independent_contexts': contexts_independent,
            'passed': order_independent and all(r['passed'] for r in results), 'results': results}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args(argv)
    report = run_checks()
    text = json.dumps(report, ensure_ascii=False, indent=2) + '\n'
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text)
    print(text, end='')
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
