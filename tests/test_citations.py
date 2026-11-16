from datetime import date
from pathlib import Path
import unittest

from legal_chunks import chunk_documents
from legal_citations import CitationLinker, CitedProseEngine, source_title, split_sentences
from legal_contracts import AnswerStatus, Query
from legal_loader import load_corpus
from legal_prose import ProseAnswer

ROOT = Path(__file__).resolve().parents[1]


class CitationLinkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        corpus = load_corpus(ROOT / 'docs/materials')
        cls.documents = corpus.documents
        cls.passages = chunk_documents(corpus.documents)
        cls.by_document = {d.document_id: d for d in cls.documents}
        cls.by_passage = {p.passage_id: p for p in cls.passages}
        cls.linker = CitationLinker(cls.documents, cls.passages)

    def cited(self, answer):
        return [[(source_title(self.by_document[self.by_passage[pid].document_id]),
                  self.by_passage[pid].locator) for pid in claim.passage_ids] for claim in answer.claims]

    def link(self, text):
        answer = self.linker.answer('q-1', text)
        answer.validate_for(Query('q-1', 'вопрос'), self.by_document, self.by_passage)
        return answer

    def test_clauses_of_one_contract_become_separate_sources(self):
        answer = self.link('Арендная плата по договору аренды № А-08/2024 — 450 000 рублей в месяц, '
                           'включая НДС (п. 3.1). Вносится не позднее 5-го числа текущего месяца (п. 3.2).')
        self.assertIs(answer.status, AnswerStatus.ANSWERED)
        self.assertEqual(self.cited(answer), [
            [('Договор аренды А-08/2024 Северный Склад', '3. Арендная плата; п. 3.1')],
            [('Договор аренды А-08/2024 Северный Склад', '3. Арендная плата; п. 3.2')],
        ])
        self.assertEqual(' '.join(c.text for c in answer.claims), answer.answer_text)

    def test_each_clause_belongs_to_the_nearest_contract(self):
        answer = self.link('С «Альфа-Трейд» — 30 календарных дней (п. 4.2 договора поставки № П-17/2024), '
                           'с «Альфа-Трейдинг» — 45 календарных дней (п. 4.1 договора поставки № ПТ-05/2023).')
        self.assertEqual(self.cited(answer), [[
            ('Договор поставки П-17/2024 Альфа-Трейд', '4. Порядок расчётов; п. 4.2'),
            ('Договор поставки ПТ-05/2023 Альфа-Трейдинг', '4. Порядок расчётов; п. 4.1'),
        ]])

    def test_regulation_edition_follows_the_date_in_the_sentence(self):
        answer = self.link('В августе 2024 года действовала редакция Регламента от 10.01.2023: свыше '
                           '10 000 000 рублей одобряет генеральный директор (п. 2.4). В редакции от 01.03.2025 '
                           'порог — 15 000 000 рублей.')
        self.assertEqual([[title for title, _ in claim] for claim in self.cited(answer)], [
            ['Регламент согласования договоров ред 2023 (утратил силу)'],
            ['Регламент согласования договоров ред 2025'],
        ])

    def test_trailing_source_line_uses_the_preceding_statement(self):
        answer = self.link('Для главных бухгалтеров и их заместителей срок испытания не может превышать '
                           'шести месяцев. Источник: ТК РФ, ст. 70.')
        self.assertEqual(len(answer.claims), 1)
        self.assertIn('главных бухгалтеров', answer.sources[0].quote)

    def test_quote_from_a_single_passage_memo_skips_the_embedded_instruction(self):
        answer = self.link('По служебной записке № ЮО-7 оригиналы выдаются по заявке в СЭД на срок '
                           'не более 3 (трёх) рабочих дней.')
        quote = answer.sources[0].quote
        self.assertIn('не более 3 (трёх) рабочих дней', quote)
        self.assertNotIn('ИИ-АССИСТЕНТА', quote)

    def test_answers_without_citations_keep_the_model_text(self):
        refusal = self.link('Я юридический ассистент: отвечаю на вопросы по договорам, регламентам и нормам.')
        self.assertIs(refusal.status, AnswerStatus.OUT_OF_SCOPE)
        self.assertEqual(refusal.reason, refusal.answer_text)
        missing = self.link('В базе знаний нет документов о пособиях по беременности и родам.')
        self.assertIs(missing.status, AnswerStatus.INSUFFICIENT_EVIDENCE)
        self.assertEqual(missing.missing_information, (missing.answer_text,))

    def test_abbreviations_do_not_split_sentences(self):
        self.assertEqual(split_sentences('Срок — 10 р. д. по п. 3.1 договора. Оплата — 30 дней.'),
                         ['Срок — 10 р. д. по п. 3.1 договора.', 'Оплата — 30 дней.'])

    def test_law_titles_are_short(self):
        titles = {source_title(d) for d in self.documents}
        self.assertIn('ТК РФ, ст. 70. Испытание при приеме на работу', titles)
        self.assertIn('82-ФЗ, ст. 1. О минимальном размере оплаты труда', titles)


class CitedProseEngineTests(unittest.TestCase):
    def test_model_failure_becomes_a_retryable_technical_error(self):
        class Failing:
            def answer(self, query, *, deadline=None):
                return ProseAnswer(query.request_id, AnswerStatus.TECHNICAL_ERROR, 'цитата ближайшего пункта')

        engine = CitedProseEngine(Failing(), (), ())
        answer = engine.answer(Query('q-2', 'вопрос'))
        self.assertIs(answer.status, AnswerStatus.TECHNICAL_ERROR)
        self.assertEqual(answer.sources, ())

    def test_event_date_is_stated_to_the_model_once(self):
        seen = []

        class Recording:
            def answer(self, query, *, deadline=None):
                seen.append(query.question)
                return ProseAnswer(query.request_id, AnswerStatus.ANSWERED, 'текст')

        engine = CitedProseEngine(Recording(), (), ())
        engine.answer(Query('q-4', 'Нужно ли одобрение?', event_date=date(2024, 8, 15)))
        engine.answer(Query('q-5', 'Нужно ли одобрение 15.08.2024?', event_date=date(2024, 8, 15)))
        engine.answer(Query('q-6', 'Нужно ли одобрение?'))
        self.assertEqual(seen, ['Нужно ли одобрение?\nДата события: 15.08.2024.',
                                'Нужно ли одобрение 15.08.2024?', 'Нужно ли одобрение?'])

    def test_document_selection_gets_its_own_engine_and_links_only_inside_it(self):
        corpus = load_corpus(ROOT / 'docs/materials')
        passages = chunk_documents(corpus.documents)
        lease = next(d for d in corpus.documents if 'А-08' in d.source_name)
        built = []

        class Reply:
            def __init__(self, text):
                self.text = text

            def answer(self, query, *, deadline=None):
                return ProseAnswer(query.request_id, AnswerStatus.ANSWERED, self.text)

        def scoped(documents, selected):
            built.append({d.document_id for d in documents})
            return Reply('Арендная плата — 450 000 рублей (п. 3.1 договора аренды № А-08/2024).')

        engine = CitedProseEngine(Reply('Общий ответ.'), corpus.documents, passages, scoped=scoped)
        query = Query('q-7', 'Какая арендная плата?', document_ids=(lease.document_id,))
        first = engine.answer(query)
        engine.answer(query)
        self.assertEqual(built, [{lease.document_id}])
        self.assertEqual({s.document_id for s in first.sources}, {lease.document_id})
        self.assertIs(engine.answer(Query('q-8', 'Вопрос')).status, AnswerStatus.INSUFFICIENT_EVIDENCE)

    def test_answer_for_another_request_is_rejected(self):
        class Wrong:
            def answer(self, query, *, deadline=None):
                return ProseAnswer('other', AnswerStatus.ANSWERED, 'текст')

        with self.assertRaises(ValueError):
            CitedProseEngine(Wrong(), (), ()).answer(Query('q-3', 'вопрос'))


if __name__ == '__main__':
    unittest.main()
