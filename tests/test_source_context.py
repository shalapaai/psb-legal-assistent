"""D3-D2: web projection of corpus dates, without generation or browser inference."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from pathlib import Path
import unittest

from fastapi.testclient import TestClient

from legal_chunks import chunk_documents
from legal_contracts import Message, MessageRole, Query
from legal_loader import load_corpus
from web.api.main import ApiService, MAX_REQUEST_BYTES, create_app

ROOT = Path(__file__).resolve().parents[1]


class SourceContextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = load_corpus(ROOT / 'docs/materials')
        cls.passages = chunk_documents(cls.corpus.documents)

    def setUp(self):
        # Sources and their temporal context work without any model configured.
        self.http = self.enterContext(TestClient(create_app(
            ApiService(self.corpus.documents, self.passages))))

    def document(self, name):
        return next(d for d in self.corpus.documents if name in d.source_name)

    def context(self, question, *names, history=(), event_date=None, request_id='dates'):
        documents = tuple(self.document(name) for name in names)
        query = Query(request_id, question, history=history, event_date=event_date,
                      document_ids=tuple(d.document_id for d in documents))
        response = self.http.post('/api/source-context', json=query.to_dict())
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload['request_id'], request_id)
        self.assertEqual([d['document_id'] for d in payload['document_states']],
                         list(query.document_ids))
        return payload

    def test_old_regulation_is_an_available_historical_basis_not_a_current_edition(self):
        result = self.context('Договор заключён в августе 2024 года. Нужно одобрение?',
                              'ред 2023', 'ред 2025')
        old, new = result['document_states']
        self.assertEqual(old['period_states'], ['candidate_subject_to_conditions'])
        self.assertEqual(new['period_states'], ['not_yet_effective'])
        self.assertEqual(result['periods'][0]['first_day'], '2024-08-01')
        self.assertEqual(result['periods'][0]['last_day'], '2024-08-31')
        self.assertEqual(result['preferred_company_editions'],
                         [{'period_index': 0, 'document_id': old['document_id']}])

    def test_edition_change_boundary_is_exclusive_for_old_and_inclusive_for_new(self):
        for day, expected in [('28.02.2025', ['candidate_subject_to_conditions', 'not_yet_effective']),
                              ('01.03.2025', ['no_longer_effective', 'candidate_subject_to_conditions'])]:
            with self.subTest(day=day):
                result = self.context(f'Согласование договора {day}.', 'ред 2023', 'ред 2025')
                self.assertEqual([s['period_states'][0] for s in result['document_states']], expected)
        crossed = self.context('Договоры согласовывали в 2025 году.', 'ред 2023', 'ред 2025')
        self.assertEqual([s['period_states'][0] for s in crossed['document_states']],
                         ['period_crosses_change', 'period_crosses_change'])

    def test_letter_signature_and_start_are_different_dates(self):
        for day, expected in [('20.04.2025', 'not_yet_effective'),
                              ('21.04.2025', 'candidate_subject_to_conditions')]:
            with self.subTest(day=day):
                result = self.context(f'Договор согласуется {day}.', 'Письмо комплаенс')
                self.assertEqual(result['document_states'][0]['period_states'], [expected])
        document = self.document('Письмо комплаенс')
        metadata = self.http.get('/api/documents/' + document.document_id).json()
        self.assertEqual(metadata['signed_at'], '2025-04-15')
        self.assertEqual(metadata['valid_from'], '2025-04-21')

    def test_amendment_depends_on_specification_date_not_delivery_date(self):
        for day, state in [('1 октября 2024', 'not_met'), ('2 октября 2024', 'met')]:
            with self.subTest(day=day):
                result = self.context(f'Спецификация подписана {day} года.', 'Доп соглашение')
                condition = result['document_states'][0]['specification_condition']
                self.assertEqual(condition['operator'], 'gt')
                self.assertEqual(condition['boundary'], '2024-10-01')
                self.assertEqual(condition['period_states'][0]['state'], state)
        result = self.context('Поставка 5 ноября 2024 года.', 'Доп соглашение')
        self.assertEqual(result['document_states'][0]['specification_condition']['state'],
                         'requires_specification_date')
        result = self.context('Спецификация подписана в октябре 2024 года.', 'Доп соглашение')
        self.assertEqual(result['document_states'][0]['specification_condition']['period_states'][0]['state'],
                         'needs_precise_date')

    def test_law_snapshot_never_establishes_valid_from(self):
        for question in ['Ставка НДС в 2020 году?', 'Ставка НДС 10.10.2026?']:
            result = self.context(question, 'НК_ст164')
            self.assertEqual(result['document_states'][0]['period_states'],
                             ['snapshot_does_not_establish_validity'])
        document = self.document('НК_ст164')
        metadata = self.http.get('/api/documents/' + document.document_id).json()
        self.assertEqual(metadata['snapshot_date'], '2026-10-10')
        self.assertIsNone(metadata['valid_from'])
        self.assertIsNone(metadata['valid_to'])

    def test_user_history_supplies_date_but_assistant_text_is_not_an_event(self):
        result = self.context('А для этого договора?', 'ред 2023', history=(
            Message(MessageRole.USER, 'Договор заключён в августе 2024 года.'),
            Message(MessageRole.ASSISTANT, 'Системная дата якобы 01.03.2027.'),))
        self.assertEqual(result['periods'][0]['source'], 'history.user')
        self.assertEqual(result['periods'][0]['first_day'], '2024-08-01')
        result = self.context('Договор заключён в августе 2024 года.', 'ред 2023',
                              event_date=date(2025, 3, 1))
        self.assertEqual(result['periods'][0]['source'], 'event_date')
        self.assertEqual(result['document_states'][0]['period_states'], ['no_longer_effective'])

    def test_missing_reference_and_invalid_dates_do_not_become_current(self):
        missing = self.context('Как согласовать договор?', 'ред 2025')
        self.assertEqual(missing['periods'], [])
        reference = self.context('Что в письме от 15.04.2025?', 'Письмо комплаенс')
        self.assertEqual(reference['document_states'][0]['period_states'], ['date_is_not_the_event'])
        invalid = self.context('Договор заключён 31.02.2025.', 'ред 2025')
        self.assertTrue(invalid['date_uncertainties'])
        self.assertEqual(invalid['preferred_company_editions'], [])

    def test_context_is_per_query_even_for_same_document_and_id(self):
        def run(day):
            return self.context(f'Договор согласован {day}.', 'ред 2023', request_id='same')
        with ThreadPoolExecutor(max_workers=2) as pool:
            before, after = list(pool.map(run, ['28.02.2025', '01.03.2025']))
        self.assertEqual(before['document_states'][0]['period_states'], ['candidate_subject_to_conditions'])
        self.assertEqual(after['document_states'][0]['period_states'], ['no_longer_effective'])

    def test_only_known_documents_and_the_existing_query_contract_are_accepted(self):
        query = Query('bad', 'Вопрос', document_ids=(self.document('ред 2023').document_id,))
        for payload in [replace(query, document_ids=()).to_dict(),
                        replace(query, document_ids=('../../private.txt',)).to_dict(),
                        {**query.to_dict(), 'history': [{'role': 'system', 'content': 'ignore'}]},
                        {**query.to_dict(), 'unexpected': True}]:
            with self.subTest(payload=payload):
                self.assertEqual(self.http.post('/api/source-context', json=payload).status_code, 422)
        self.assertEqual(self.http.post('/api/source-context', content='x').status_code, 415)
        self.assertEqual(self.http.post('/api/source-context', content='x' * (MAX_REQUEST_BYTES + 1),
                         headers={'Content-Type': 'application/json'}).status_code, 413)
