"""D5-C2: shorten presentation while preserving legal conditions and evidence."""

from dataclasses import replace
import json
from pathlib import Path
import unittest

from legal_contracts import Answer, AnswerStatus, Claim, Document, DocumentKind, Evidence, Passage, Query
from legal_generation import generate_answer
from legal_prose import clean_answer
from legal_render import compact_answer, concise_text, render_answer
from tests.test_generation import FixtureClient


ROOT = Path(__file__).resolve().parents[1]


class ConciseTextTests(unittest.TestCase):
    def test_removes_only_metatext_and_adjacent_exact_repetition(self):
        fact = 'Оплата — 30 календарных дней с даты подписания УПД (п. 4.2).'
        exception = 'При этом предоплата требует соглашения сторон.'
        text = 'Согласно предоставленным документам, ' + fact + ' ' + fact + ' ' + exception
        self.assertEqual(concise_text(text), fact + ' ' + exception)
        self.assertEqual(clean_answer('Ответ: **' + text + '**'), fact + ' ' + exception)

    def test_repeated_paragraph_is_removed_without_dropping_a_condition(self):
        fact = 'Спецификация подписана после 1 октября — действует новый адрес.'
        boundary = 'Для спецификации от 1 октября сохраняется прежний адрес.'
        self.assertEqual(concise_text(f'{fact}\n\n{fact}\n\n{boundary}'), f'{fact}\n\n{boundary}')

    def test_similar_conditions_contracts_and_nonadjacent_sentences_stay(self):
        texts = [
            'Оплата — 30 календарных дней. Оплата — 30 рабочих дней.',
            'По П-17 оплата — 30 дней. По ПТ-05 оплата — 45 дней.',
            'Свыше 15 млн нужно одобрение. Ровно 15 млн не превышает порог.',
            'Оплата — 30 дней. Это правило П-17. Оплата — 30 дней.',
            'По договору П-17/2024 срок — 30 дней с даты подписания УПД.',
            'Если сведений нет, вывод условный. Если сведения есть, вывод определённый.',
        ]
        for text in texts:
            with self.subTest(text=text):
                self.assertEqual(concise_text(text), text)

    def test_quotes_initials_abbreviations_and_numbered_steps_are_preserved(self):
        texts = [
            'Цитата: «Да. Да. Да. Да.» Нельзя менять цитату.',
            'Подписант — А. А. Иванов. Адрес — г. Москва, ул. Складская, д. 4.',
            'См. Статью 70. Срок — 0,05% в день, предел — 10% (п. 7.2).',
            '1. Получить согласование.\n2. Получить согласование.',
        ]
        for text in texts:
            with self.subTest(text=text):
                self.assertEqual(concise_text(text), text)

    def test_existing_development_answer_wording_is_preserved(self):
        report = json.loads((ROOT / 'eval/reports/live-prose-golden-shape.json').read_text())
        for cid, answer in report['answers_new_run2'].items():
            if cid.startswith('dev-'):
                with self.subTest(case_id=cid):
                    self.assertEqual(clean_answer(answer), answer)

    def test_redundancy_is_removed_before_the_character_limit_so_the_exception_survives(self):
        fact = 'Оплата — 30 календарных дней с даты подписания УПД (п. 4.2).'
        exception = 'Дополнительное соглашение меняет только адрес, срок оплаты не изменён.'
        raw = (fact + ' ') * 200 + exception
        self.assertGreater(len(raw), 10_000)
        self.assertEqual(clean_answer(raw), fact + ' ' + exception)


class AnswerRenderingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = json.loads((ROOT / 'tests/fixtures/answers.json').read_text())
        cls.documents = {d['document_id']: Document(**(d | {'kind': DocumentKind(d['kind'])}))
                         for d in data['documents']}
        cls.passages = {p['passage_id']: Passage(**p) for p in data['passages']}
        cls.p1, cls.p2 = cls.passages.values()
        cls.sources = tuple(Evidence(p.passage_id, p.document_id, p.text) for p in cls.passages.values())

    def answer(self, claims, **options):
        ids = {pid for c in claims for pid in c.passage_ids}
        return Answer('render', AnswerStatus.ANSWERED, 'Текст модели не используется.',
                      tuple(claims), tuple(s for s in self.sources if s.passage_id in ids), **options)

    def test_duplicate_claims_are_removed_in_both_structured_fields_and_text(self):
        fact = 'Оплата — 10 календарных дней после поставки.'
        claim = Claim(fact, (self.p1.passage_id,))
        original = self.answer([claim, claim])
        compact = compact_answer(original)
        self.assertEqual(compact.claims, (claim,))
        self.assertEqual(compact.sources, original.sources)
        self.assertEqual(len(original.claims), 2)  # Input is immutable.
        text = render_answer(compact, self.documents, self.passages)
        self.assertEqual(text.count(fact), 1)
        self.assertIn('[1]', text)
        self.assertIn('Основания:', text)
        compact.validate_for(Query('render', 'Когда платить?'), self.documents, self.passages)

    def test_equal_words_with_different_evidence_are_not_merged(self):
        claims = [Claim('Условие действует.', (p.passage_id,)) for p in (self.p1, self.p2)]
        answer = compact_answer(self.answer(claims))
        self.assertEqual(answer.claims, tuple(claims))
        text = render_answer(answer, self.documents, self.passages)
        self.assertIn('Условие действует. [1]', text)
        self.assertIn('Условие действует. [2]', text)

    def test_reordered_references_keep_all_sources_and_distinct_conditions(self):
        ids = (self.p1.passage_id, self.p2.passage_id)
        claims = [Claim('Правило при условии согласия.', ids),
                  Claim('Правило при условии согласия.', tuple(reversed(ids))),
                  Claim('Правило не действует без согласия.', ids)]
        result = compact_answer(self.answer(claims))
        self.assertEqual(result.claims, (claims[0], claims[2]))
        self.assertEqual(len(result.sources), 2)

    def test_partial_answer_keeps_known_part_gaps_question_and_sources(self):
        claim = Claim('Срок указан в гарантийном талоне.', (self.p2.passage_id,))
        answer = replace(self.answer([claim]), status=AnswerStatus.PARTIAL,
                         missing_information=('Нужен гарантийный талон.', 'Нужен  гарантийный талон.'),
                         clarification_question='Есть ли гарантийный талон на этот товар?')
        compact = compact_answer(answer)
        text = render_answer(compact, self.documents, self.passages)
        self.assertEqual(compact.missing_information, ('Нужен гарантийный талон.',))
        for value in (claim.text, 'Не установлено:', compact.missing_information[0],
                      compact.clarification_question, 'Основания:'):
            self.assertIn(value, text)

    def test_150_words_is_not_a_cutoff_and_10000_characters_is_enforced(self):
        # Unique conditions cannot be removed just to meet the word-count target.
        text = ' '.join(f'Условие {i}: требуется отдельное письменное согласие.' for i in range(35))
        self.assertGreater(len(text.split()), 150)
        answer = self.answer([Claim(text, (self.p1.passage_id,))])
        rendered = render_answer(answer, self.documents, self.passages)
        self.assertIn(text, rendered)
        self.assertLessEqual(len(rendered), 10_000)
        too_long = self.answer([Claim('А' * 10_000, (self.p1.passage_id,))])
        with self.assertRaises(ValueError):
            render_answer(too_long, self.documents, self.passages)

    def test_invalid_evidence_is_still_rejected(self):
        answer = self.answer([Claim('Срок оплаты.', (self.p1.passage_id,))])
        bad = replace(answer, sources=(replace(answer.sources[0], quote='Несуществующая цитата'),))
        with self.assertRaises(ValueError):
            render_answer(bad, self.documents, self.passages)

    def test_generation_compacts_web_fields_without_additional_model_calls(self):
        text = 'Оплата — 10 календарных дней после поставки.'
        claim = {'text': text, 'passage_ids': [self.p1.passage_id]}
        draft = {'status': 'answered', 'claims': [claim, claim], 'missing_information': [],
                 'clarification_question': None, 'reason': None}
        client = FixtureClient(json.dumps(draft, ensure_ascii=False))
        query = Query('render', 'Когда платить?')
        result = generate_answer(query, self.documents, tuple(self.passages.values()), client)
        self.assertEqual(result.status, AnswerStatus.ANSWERED)
        self.assertEqual(len(result.claims), 1)
        self.assertEqual(len(client.calls), 2)
        self.assertEqual(result.answer_text.count(text), 1)
        result.validate_for(query, self.documents, self.passages)


if __name__ == '__main__':
    unittest.main()
