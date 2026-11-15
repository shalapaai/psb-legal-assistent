"""Prose batch path: full company context, grounded numbers, never a service message."""

from datetime import date
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from legal_chunks import chunk_documents
from legal_contracts import AnswerStatus, DocumentKind, Message, MessageRole, Query
from legal_engine import RetrievalEngine
from legal_generation import generate_answer
from legal_loader import load_corpus
from legal_prose import (ProseEngine, clean_answer, display_name, expand_legal_terms, final_answer,
                         ungrounded_numbers)

ROOT = Path(__file__).resolve().parents[1]


class ScriptedClient:
    """generate() replies in order; an Exception item is raised instead."""
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def generate(self, messages, *, max_tokens=None, deadline=None):
        self.calls.append(dict(messages=messages, max_tokens=max_tokens, deadline=deadline))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


class ProseHelpersTests(unittest.TestCase):
    def test_numbers_must_come_from_sources_or_question(self):
        sources = 'Арендная плата 450 000 рублей в месяц (п. 3.1), редакция от 10.01.2023, 7%.'
        self.assertEqual(ungrounded_numbers('Плата 450000 руб. по п. 3.1, рост до 7%, с 2023 г.', sources), [])
        self.assertEqual(ungrounded_numbers('Плата 500 000 рублей и пени 15%.', sources), ['500000', '15'])
        # Single digits are list numbering or counts unless they carry a percent sign.
        self.assertEqual(ungrounded_numbers('1. Сначала. 2. Потом в 3 раза.', sources), [])
        self.assertEqual(ungrounded_numbers('Ставка 5%.', sources), ['5'])

    def test_only_the_final_answer_reaches_the_csv(self):
        reply = 'РАЗБОР:\nП-17/2024, п. 4.2: «30 календарных дней». 90 дней — неверно.\n\nОТВЕТ:\nОплата — 30 дней (п. 4.2).'
        self.assertEqual(final_answer(reply), 'Оплата — 30 дней (п. 4.2).')
        self.assertEqual(final_answer('**ОТВЕТ:** Да (п. 4.3).'), 'Да (п. 4.3).')
        self.assertEqual(final_answer('Да (п. 4.3).'), 'Да (п. 4.3).')
        self.assertEqual(final_answer('РАЗБОР:\nдоговор аренды, п. 4.3, круглосуточно'), '')

    def test_an_analysis_cut_before_the_answer_is_retried(self):
        client = ScriptedClient('РАЗБОР:\nп. 4.3', 'РАЗБОР:\nп. 4.3\nОТВЕТ:\nДа, круглосуточно (п. 4.3).')
        result = ProseEngine(load_corpus(ROOT / 'docs/materials').documents, [], client,
                             today=date(2026, 11, 14)).answer(Query('7', 'Пропускают ночью?'))
        self.assertEqual(result.answer_text, 'Да, круглосуточно (п. 4.3).')
        self.assertEqual(len(client.calls), 2)

    def test_clean_answer_removes_markdown_and_role_prefix(self):
        self.assertEqual(clean_answer('Ответ: **Да.** См. `п. 4.3`.\n\n\n\n## Итог\nВсё.'),
                         'Да. См. п. 4.3.\n\nИтог\nВсё.')
        self.assertLessEqual(len(clean_answer('Очень длинно. ' * 2000)), 9_500)


class ProseEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = load_corpus(ROOT / 'docs/materials')
        cls.passages = chunk_documents(cls.corpus.documents)
        cls.retrieval = RetrievalEngine(cls.corpus.documents, cls.passages, None)

    def engine(self, client, **options):
        return ProseEngine(self.corpus.documents, self.passages, client, retrieval=self.retrieval,
                           today=date(2026, 11, 14), **options)

    def test_every_prompt_carries_all_company_documents_and_relevant_laws(self):
        engine = self.engine(ScriptedClient())
        query = Query('2', 'Какой максимальный срок испытания можно установить главному бухгалтеру?')
        system, user = (m['content'] for m in engine.build_messages(query, engine._law_passages_for(query, None)))
        self.assertIn('14.11.2026', system)
        for document in self.corpus.documents:
            if document.kind is DocumentKind.COMPANY:
                self.assertIn(document.text.strip()[:200], user)
            self.assertIn(display_name(document), user)  # The catalog names every source.
        self.assertIn('главных бухгалтеров и их заместителей', user)
        self.assertNotIn('passage-', user)  # No 64-char technical IDs to copy.
        self.assertIn('ВОПРОС\n' + query.question, user)

    def test_dialogue_history_is_passed_as_history(self):
        engine = self.engine(ScriptedClient())
        query = Query('6', 'А за сколько дней проверить качество?', history=(
            Message(MessageRole.USER, 'Гарантия по договору с ООО «Альфа-Трейд»?'),
            Message(MessageRole.ASSISTANT, '24 месяца с даты поставки (п. 5.2).')))
        user = engine.build_messages(query, [])[1]['content']
        self.assertIn('ИСТОРИЯ ДИАЛОГА\nПользователь: Гарантия', user)
        self.assertIn('Ассистент: 24 месяца', user)

    def test_one_call_answers_and_markdown_is_cleaned(self):
        client = ScriptedClient('**Да.** Арендодатель обязан обеспечить круглосуточный доступ (п. 4.3).')
        result = self.engine(client).answer(Query('7', 'Нас должны пропускать ночью на склад?'))
        self.assertEqual(result.status, AnswerStatus.ANSWERED)
        self.assertEqual(result.answer_text, 'Да. Арендодатель обязан обеспечить круглосуточный доступ (п. 4.3).')
        self.assertEqual(len(client.calls), 1)
        self.assertGreaterEqual(client.calls[0]['max_tokens'], 2048)
        self.assertEqual(result.to_submission_row(), {'id': '7', 'answer': result.answer_text})

    def test_invented_number_triggers_one_grounded_regeneration(self):
        client = ScriptedClient('Арендная плата — 470 000 рублей (п. 3.1).',
                                'Арендная плата — 450 000 рублей в месяц, включая НДС (п. 3.1).')
        result = self.engine(client).answer(Query('1', 'Какая арендная плата по договору с «Северным Складом»?'))
        self.assertEqual(result.answer_text, 'Арендная плата — 450 000 рублей в месяц, включая НДС (п. 3.1).')
        self.assertEqual(len(client.calls), 2)
        self.assertIn('470000', client.calls[1]['messages'][-1]['content'])

    def test_todays_date_and_question_numbers_need_no_regeneration(self):
        client = ScriptedClient('По действующей на 14.11.2026 редакции срок — 6 месяцев (ст. 70 ТК РФ); '
                                'договор на 12 млн рублей.')
        self.engine(client).answer(Query('2', 'Договор на 12 млн рублей: какой срок испытания бухгалтеру?'))
        self.assertEqual(len(client.calls), 1)

    def test_style_example_numbers_do_not_count_as_sources(self):
        # 500 000 appears only in a system-prompt example, never in the knowledge base.
        client = ScriptedClient('Плата 500 000 рублей.', 'Плата 450 000 рублей (п. 3.1).')
        result = self.engine(client).answer(Query('1', 'Арендная плата?'))
        self.assertEqual(result.answer_text, 'Плата 450 000 рублей (п. 3.1).')

    def test_edition_aside_without_event_date_triggers_one_regeneration(self):
        aside = ('Шесть месяцев (ст. 70 ТК РФ). В базе статья приведена в редакции, изменённой с 1 сентября '
                 '2026 г. (Федеральный закон от 9 апреля 2026 г. № 91-ФЗ).')
        clean = 'Для главных бухгалтеров срок испытания не может превышать шести месяцев (ст. 70 ТК РФ).'
        client = ScriptedClient(aside, clean)
        result = self.engine(client).answer(Query('2', 'Какой максимальный срок испытания главному бухгалтеру?'))
        self.assertEqual(result.answer_text, clean)
        self.assertEqual(len(client.calls), 2)
        self.assertIn('нет даты события', client.calls[1]['messages'][-1]['content'])

    def test_edition_remark_is_kept_when_the_question_has_a_date(self):
        text = 'В августе 2024 года действовала редакция от 10.01.2023, прежняя редакция порога (п. 2.4).'
        client = ScriptedClient(text)
        result = self.engine(client).answer(Query('5', 'Договор на 12 млн рублей заключали в августе 2024 года. '
                                                        'Нужно одобрение генерального директора?'))
        self.assertEqual(result.answer_text, text)
        self.assertEqual(len(client.calls), 1)

    def test_a_worse_regeneration_keeps_the_first_draft(self):
        first = 'Плата 450 000 рублей, рост до 999 000.'
        client = ScriptedClient(first, 'Плата 111 111 и 222 222 рублей.')
        result = self.engine(client).answer(Query('1', 'Арендная плата?'))
        self.assertEqual(result.answer_text, first)

    def test_no_regeneration_close_to_the_batch_deadline(self):
        client = ScriptedClient('Плата 470 000 рублей.')
        engine = self.engine(client, clock=lambda: 1000.0)
        result = engine.answer(Query('1', 'Арендная плата?'), deadline=1030.0)
        self.assertEqual(result.answer_text, 'Плата 470 000 рублей.')
        self.assertEqual(len(client.calls), 1)

    def test_model_outage_falls_back_to_the_closest_clause_not_a_service_message(self):
        client = ScriptedClient(RuntimeError('provider down'), RuntimeError('provider down'))
        result = self.engine(client).answer(Query('1', 'Какая арендная плата по договору с ООО «Северный Склад»?'))
        self.assertEqual(result.status, AnswerStatus.TECHNICAL_ERROR)
        self.assertIn('«', result.answer_text)
        self.assertNotIn('Повторите', result.answer_text)
        self.assertNotIn('provider down', result.answer_text)
        self.assertEqual(len(client.calls), 2)

    def test_complete_only_client_is_supported(self):
        client = SimpleNamespace(complete=lambda messages, deadline=None: SimpleNamespace(text='Да (п. 4.3).'))
        result = self.engine(client).answer(Query('7', 'Пропускают ночью?'))
        self.assertEqual(result.answer_text, 'Да (п. 4.3).')


class ScoreRecoveryRegressionTests(unittest.TestCase):
    """Failures found by replaying the 18 demo questions through the pipeline."""

    @classmethod
    def setUpClass(cls):
        cls.corpus = load_corpus(ROOT / 'docs/materials')
        cls.documents = {d.document_id: d for d in cls.corpus.documents}
        cls.passages = chunk_documents(cls.corpus.documents)

    def test_validity_banner_is_not_a_document_title(self):
        old = next(d for d in self.corpus.documents if 'ред 2023' in d.source_name)
        self.assertEqual(old.title, 'РЕГЛАМЕНТ СОГЛАСОВАНИЯ ДОГОВОРОВ ООО «МЕРИДИАН»')
        self.assertTrue(old.text.startswith('РЕДАКЦИЯ УТРАТИЛА СИЛУ'))  # Text stays verbatim.
        self.assertEqual(old.valid_to, date(2025, 3, 1))  # The timeline still reads the banner.

    def archive_rule(self):
        return next(p for p in self.passages if 'не более 3 (трёх) рабочих дней' in p.text
                    and 'Выдача оригиналов' in p.text)

    def answer(self, question, text):
        passage = self.archive_rule()
        draft = dict(status='answered', claims=[dict(text=text, passage_ids=[passage.passage_id])],
                     missing_information=[], clarification_question=None, reason=None)

        def complete(messages, *, deadline=None):
            if messages[0]['content'].startswith('ПРОВЕРКА'):
                count = len(json.loads(messages[1]['content'])['claims'])
                return SimpleNamespace(text=json.dumps({'supported': [True] * count}))
            return SimpleNamespace(text=json.dumps(draft, ensure_ascii=False))
        return generate_answer(Query('11', question), self.documents, (passage,),
                               SimpleNamespace(complete=complete))

    def test_refuting_the_questions_own_term_is_not_an_invented_term(self):
        result = self.answer('Можно выдать коллеге оригинал договора на четыре рабочих дня?',
                             'Нет, на четыре рабочих дня выдать нельзя: выдача оригиналов производится '
                             'на срок не более 3 (трёх) рабочих дней.')
        self.assertEqual(result.status, AnswerStatus.ANSWERED)
        self.assertIn('не более 3', result.answer_text)

    def test_a_term_absent_from_the_question_is_still_withheld(self):
        result = self.answer('На какой срок можно выдать оригинал договора?',
                             'Выдать можно на четыре рабочих дня, а не на 3 рабочих дня.')
        self.assertEqual(result.status, AnswerStatus.INSUFFICIENT_EVIDENCE)
        self.assertNotIn('четыре', result.answer_text)


if __name__ == '__main__':
    unittest.main()


class LegalTermsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = load_corpus(ROOT / 'docs/materials')
        cls.passages = chunk_documents(cls.corpus.documents)
        cls.engine = ProseEngine(cls.corpus.documents, cls.passages, ScriptedClient(),
                                 retrieval=RetrievalEngine(cls.corpus.documents, cls.passages, None),
                                 today=date(2026, 11, 14))

    def test_abbreviations_are_expanded_without_losing_the_question(self):
        text = expand_legal_terms('Ставка НДС на УСН для IT-компании?')
        self.assertTrue(text.startswith('Ставка НДС на УСН для IT-компании?'))
        self.assertIn('упрощенную систему налогообложения', text)
        self.assertIn('информационных технологий', text)
        self.assertEqual(expand_legal_terms('Арендная плата?'), 'Арендная плата?')
        self.assertEqual(expand_legal_terms('ДИВИДЕНДЫ'), 'ДИВИДЕНДЫ')

    def law_prompt(self, question):
        return self.engine.build_messages(Query('1', question),
                                          self.engine._law_passages_for(Query('1', question), None))[1]['content']

    def test_abbreviated_tax_questions_reach_the_right_clause(self):
        self.assertIn('применяющие упрощенную систему налогообложения',
                      self.law_prompt('Компания на УСН выбрала ставку НДС 5%. Какие условия?'))
        self.assertIn('осуществляющих деятельность в области информационных технологий',
                      self.law_prompt('Какая ставка налога на прибыль для IT-компаний?'))
        self.assertIn('вывезенных в таможенной процедуре экспорта',
                      self.law_prompt('По какой ставке НДС облагается экспорт товаров?'))
