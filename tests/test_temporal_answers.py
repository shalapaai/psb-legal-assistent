"""Temporal decisions from source metadata; model replies are scripted, not scored."""

from dataclasses import replace
from datetime import date
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from legal_chunks import chunk_documents
from legal_contracts import Message, MessageRole, Query
from legal_generation import build_messages, generate_answer
from legal_loader import load_corpus
from legal_timeline import query_periods, temporal_context

ROOT = Path(__file__).resolve().parents[1]


class ScriptedClient:
    def __init__(self, *steps):
        self.steps = list(steps)
        self.payloads = []

    def complete(self, messages, **kwargs):
        self.payloads.append(json.loads(messages[1]['content']))
        return SimpleNamespace(text=json.dumps(self.steps.pop(0), ensure_ascii=False))


class TemporalAnswerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.documents = load_corpus(ROOT / 'docs/materials').documents

    def doc(self, name):
        return next(d for d in self.documents if name in d.source_name)

    def context(self, text, **kwargs):
        return temporal_context(Query('temporal', text, **kwargs), self.documents)

    def state(self, context, name):
        did = self.doc(name).document_id
        return next(s for s in context['document_states'] if s['document_id'] == did)

    def test_historical_regulation_is_available_and_new_one_is_not_retroactive(self):
        context = self.context('Договор согласовывали в августе 2024 года.')
        self.assertEqual(context['preferred_company_editions'], [
            {'period_index': 0, 'document_id': self.doc('ред 2023').document_id}])
        self.assertEqual(self.state(context, 'ред 2025')['period_states'], ['not_yet_effective'])
        self.assertIsNone(self.doc('ред 2023').valid_from)

    def test_change_boundary_is_exclusive_for_old_edition(self):
        before = self.context('Согласование 28.02.2025.')
        after = self.context('Согласование 01.03.2025.')
        self.assertEqual(before['preferred_company_editions'][0]['document_id'], self.doc('ред 2023').document_id)
        self.assertEqual(after['preferred_company_editions'][0]['document_id'], self.doc('ред 2025').document_id)
        self.assertEqual(self.state(after, 'ред 2023')['period_states'], ['no_longer_effective'])

    def test_year_crossing_changes_is_not_replaced_by_arbitrary_day(self):
        context = self.context('Кто согласовывал договор в 2025 году?')
        period = context['periods'][0]
        self.assertEqual((period['first_day'], period['last_day'], period['precision']),
                         ('2025-01-01', '2025-12-31', 'year'))
        self.assertEqual(self.state(context, 'ред 2023')['period_states'], ['period_crosses_change'])
        self.assertEqual(self.state(context, 'ред 2025')['period_states'], ['period_crosses_change'])
        self.assertEqual(context['preferred_company_editions'], [])

    def test_earlier_missing_revision_is_not_inferred_from_latest_date(self):
        context = self.context('Регламент согласования в 2022 году?')
        self.assertEqual(self.state(context, 'ред 2023')['period_states'], ['before_available_edition'])
        self.assertEqual(context['preferred_company_editions'], [])

    def test_month_is_inclusive_interval_and_leap_year_is_supported(self):
        periods, errors = query_periods(Query('month', 'В феврале 2024 года?'))
        self.assertEqual((periods[0].first_day, periods[0].last_day), (date(2024, 2, 1), date(2024, 2, 29)))
        self.assertFalse(errors)

    def test_year_range_keeps_middle_years_and_crossing_revision(self):
        for separator in ('-', '–', '—'):
            with self.subTest(separator=separator):
                context = self.context(f'Согласование в 2024{separator}2026 годах?')
                self.assertEqual(len(context['periods']), 1)
                self.assertEqual(context['periods'][0]['first_day'], '2024-01-01')
                self.assertEqual(context['periods'][0]['last_day'], '2026-12-31')
                self.assertFalse(context['preferred_company_editions'])

    def test_reversed_year_range_is_invalid_not_two_separate_dates(self):
        periods, errors = query_periods(Query('range', 'В 2026–2024 годах?'))
        self.assertEqual(periods, ())
        self.assertTrue(errors)

    def test_numeric_iso_russian_and_nbsp_dates_agree(self):
        for text in ('Согласование 21.04.2025', 'Согласование 2025-04-21',
                     'Согласование 21 апреля 2025 г.', 'Согласование 21\xa0апреля\xa02025 г.'):
            with self.subTest(text=text):
                periods, errors = query_periods(Query('date', text))
                self.assertEqual(len(periods), 1)
                self.assertEqual(periods[0].first_day, date(2025, 4, 21))
                self.assertEqual(periods[0].last_day, periods[0].first_day)
                self.assertFalse(errors)

    def test_specification_role_does_not_leak_into_later_approval_date(self):
        for separator in ('. ', ', '):
            with self.subTest(separator=separator):
                text = 'Спецификация подписана 30.09.2024' + separator + 'Согласование договора было 02.03.2025.'
                periods, errors = query_periods(Query('roles', text))
                self.assertFalse(errors)
                self.assertEqual([p.role for p in periods], ['specification', 'event'])
                self.assertEqual([p.first_day for p in periods], [date(2024, 9, 30), date(2025, 3, 2)])

    def test_specification_comparison_keeps_role_across_year_abbreviation(self):
        periods, errors = query_periods(Query('roles', 'Спецификации подписаны 30.09.2024 г. и 02.10.2024 г.'))
        self.assertFalse(errors)
        self.assertEqual([p.role for p in periods], ['specification', 'specification'])

    def test_contract_number_year_is_not_event_date(self):
        periods, errors = query_periods(Query('number', 'Куда доставить по П-17/2024?'))
        self.assertEqual(periods, ())
        self.assertFalse(errors)

    def test_invalid_date_is_not_converted_to_whole_year_or_old_history_date(self):
        periods, errors = query_periods(Query('invalid', 'Поставка 31.02.2024.', history=(
            Message(MessageRole.USER, 'Поставка 01.01.2024.'),)))
        self.assertEqual(periods, ())
        self.assertTrue(errors)

    def test_explicit_api_event_date_has_priority_over_generic_text_date(self):
        context = self.context('Согласование 01.01.2024.', event_date=date(2025, 4, 22))
        self.assertEqual(context['periods'], [{'first_day': '2025-04-22', 'last_day': '2025-04-22',
                                             'precision': 'day', 'role': 'event', 'source': 'event_date',
                                             'relation': 'within'}])

    def test_two_event_dates_are_preserved_for_comparison(self):
        context = self.context('Сравни согласование 28.02.2025 и 01.03.2025.')
        self.assertEqual(len(context['periods']), 2)
        self.assertEqual([s['document_id'] for s in context['preferred_company_editions']],
                         [self.doc('ред 2023').document_id, self.doc('ред 2025').document_id])

    def test_letter_date_does_not_replace_requirement_start(self):
        for day, expected in ((15, 'not_yet_effective'), (20, 'not_yet_effective'),
                              (21, 'candidate_subject_to_conditions'), (22, 'candidate_subject_to_conditions')):
            with self.subTest(day=day):
                context = self.context(f'Подписание иностранного договора {day}.04.2025.')
                self.assertEqual(self.state(context, 'Письмо')['period_states'], [expected])

    def test_specification_condition_uses_strict_after_boundary(self):
        for value, expected in (('30.09.2024', 'not_met'), ('01.10.2024', 'not_met'),
                                ('02.10.2024', 'met')):
            with self.subTest(value=value):
                context = self.context('Спецификация подписана ' + value)
                condition = self.state(context, 'Доп соглашение')['specification_condition']
                self.assertEqual(condition['operator'], 'gt')
                self.assertEqual(condition['period_states'][0]['state'], expected)

    def test_inclusive_condition_is_not_treated_as_strict(self):
        addendum = self.doc('Доп соглашение')
        inclusive = replace(addendum, applicability=addendum.applicability.replace('после', 'с'))
        context = temporal_context(Query('inclusive', 'Спецификация подписана 01.10.2024.'), (inclusive,))
        condition = context['document_states'][0]['specification_condition']
        self.assertEqual(condition['operator'], 'ge')
        self.assertEqual(condition['period_states'][0]['state'], 'met')

    def test_user_after_date_is_not_mistaken_for_event_on_boundary(self):
        context = self.context('Спецификация подписана после 1 октября 2024 г.')
        self.assertEqual(context['periods'][0]['relation'], 'after')
        condition = self.state(context, 'Доп соглашение')['specification_condition']
        self.assertEqual(condition['period_states'][0]['state'], 'met')

    def test_user_from_date_can_still_include_strict_boundary(self):
        context = self.context('Спецификация подписана начиная с 1 октября 2024 г.')
        condition = self.state(context, 'Доп соглашение')['specification_condition']
        self.assertEqual(condition['period_states'][0]['state'], 'needs_precise_date')

    def test_user_before_boundary_never_satisfies_strict_after_condition(self):
        context = self.context('Спецификация подписана до 1 октября 2024 г.')
        condition = self.state(context, 'Доп соглашение')['specification_condition']
        self.assertEqual(condition['period_states'][0]['state'], 'not_met')

    def test_negated_exact_date_is_not_a_confirmed_specification_date(self):
        context = self.context('Спецификация подписана не 01.10.2024.')
        self.assertEqual(context['periods'][0]['role'], 'negated_date')
        condition = self.state(context, 'Доп соглашение')['specification_condition']
        self.assertEqual(condition['state'], 'requires_specification_date')

    def test_not_after_is_an_upper_bound_not_after(self):
        context = self.context('Спецификация подписана не после 01.10.2024.')
        condition = self.state(context, 'Доп соглашение')['specification_condition']
        self.assertEqual(condition['period_states'][0]['state'], 'not_met')

    def test_open_event_range_crossing_revision_change_needs_more_precision(self):
        context = self.context('Согласование после 1 января 2025 г.')
        self.assertEqual(self.state(context, 'ред 2023')['period_states'], ['period_crosses_change'])
        self.assertEqual(self.state(context, 'ред 2025')['period_states'], ['period_crosses_change'])
        self.assertFalse(context['preferred_company_editions'])

    def test_delivery_date_does_not_satisfy_specification_condition(self):
        context = self.context('Поставка в ноябре 2024 года.', event_date=date(2024, 11, 12))
        condition = self.state(context, 'Доп соглашение')['specification_condition']
        self.assertEqual(condition['state'], 'requires_specification_date')
        self.assertFalse(condition['period_states'])

    def test_specification_and_delivery_dates_do_not_get_mixed(self):
        context = self.context('Спецификация подписана 30.09.2024, поставка 12.11.2024.')
        self.assertEqual([p['role'] for p in context['periods']], ['specification', 'delivery'])
        condition = self.state(context, 'Доп соглашение')['specification_condition']
        self.assertEqual(condition['period_states'], [{'period_index': 0, 'state': 'not_met'}])

    def test_month_of_specification_can_require_precise_date(self):
        context = self.context('Спецификация подписана в октябре 2024 года.')
        condition = self.state(context, 'Доп соглашение')['specification_condition']
        self.assertEqual(condition['period_states'][0]['state'], 'needs_precise_date')

    def test_user_history_supplies_specification_but_assistant_dates_do_not(self):
        context = self.context('Куда доставить по П-17/2024?', history=(
            Message(MessageRole.USER, 'По П-17/2024 спецификация подписана 30.09.2024.'),
            Message(MessageRole.ASSISTANT, 'Ошибочно: 02.10.2024.'),))
        condition = self.state(context, 'Доп соглашение')['specification_condition']
        self.assertEqual(context['periods'][0]['source'], 'history.user')
        self.assertEqual(condition['period_states'][0]['state'], 'not_met')

    def test_current_specification_overrides_previous_date(self):
        context = self.context('Спецификация подписана 02.10.2024.', history=(
            Message(MessageRole.USER, 'Спецификация подписана 30.09.2024.'),))
        condition = self.state(context, 'Доп соглашение')['specification_condition']
        self.assertEqual(condition['period_states'][0]['state'], 'met')
        self.assertEqual(len(context['periods']), 1)

    def test_new_contract_and_new_topic_do_not_inherit_stale_date(self):
        history = (Message(MessageRole.USER, 'По П-17/2024 спецификация подписана 30.09.2024.'),)
        for question in ('Оплата по ПТ-05/2023?', 'Какой срок испытания главного бухгалтера?'):
            with self.subTest(question=question):
                periods, errors = query_periods(Query('new', question, history=history))
                self.assertEqual(periods, ())
                self.assertFalse(errors)

    def test_old_issue_date_does_not_imply_missing_historical_law(self):
        context = self.context('Облигации выпущены в 2005 году. Как облагается доход?')
        self.assertEqual(context['periods'][0]['role'], 'issue')
        self.assertEqual(self.state(context, 'НК_ст224')['period_states'],
                         ['snapshot_does_not_establish_validity'])

    def test_law_snapshot_does_not_select_historical_or_future_article_version(self):
        for year in (2024, 2027):
            with self.subTest(year=year):
                context = self.context(f'МРОТ и трудовые договоры в {year} году?')
                self.assertEqual(self.state(context, 'МРОТ')['period_states'],
                                 ['snapshot_does_not_establish_validity'])
                self.assertEqual(self.state(context, 'ТК_ст59')['period_states'],
                                 ['snapshot_does_not_establish_validity'])
                self.assertIsNone(self.doc('МРОТ').valid_from)

    def test_reference_date_and_signature_are_not_automatic_effective_dates(self):
        context = self.context('Письмо К-12 от 15.04.2025: какие требования?')
        self.assertEqual(context['periods'][0]['role'], 'reference')
        self.assertEqual(self.state(context, 'Письмо')['period_states'], ['date_is_not_the_event'])
        context = self.context('Аренда в мае 2024 года?')
        self.assertEqual(self.state(context, 'Договор аренды')['period_states'], ['validity_not_established'])

    def test_only_selected_documents_enter_temporal_guidance(self):
        lease = self.doc('Договор аренды')
        passages = chunk_documents((lease,))[:1]
        query = Query('selected', 'Аренда в 2024 году?')
        messages = build_messages(query, {d.document_id: d for d in self.documents}, passages)
        payload = json.loads(messages[1]['content'])
        self.assertEqual([s['document_id'] for s in payload['temporal_context']['document_states']],
                         [lease.document_id])
        self.assertEqual(payload['query'], query.to_dict())
        self.assertEqual(payload['context'][0]['text'], passages[0].text)

    def test_generation_checker_and_repair_share_same_temporal_decisions(self):
        old, new = self.doc('ред 2023'), self.doc('ред 2025')
        passages = tuple(p for p in chunk_documents((old, new)) if p.locator and '2.3' in p.locator)
        old_p = next(p for p in passages if p.document_id == old.document_id)
        new_p = next(p for p in passages if p.document_id == new.document_id)
        def draft(passage):
            return {'status': 'answered', 'claims': [{'text': passage.text.strip(),
                                                     'passage_ids': [passage.passage_id]}],
                    'missing_information': [], 'clarification_question': None, 'reason': None}
        client = ScriptedClient(draft(new_p), {'supported': [False]}, draft(old_p), {'supported': [True]})
        result = generate_answer(Query('revision', 'Договор согласовывали в августе 2024 года.'),
                                 {old.document_id: old, new.document_id: new}, passages, client)
        self.assertEqual(result.status.value, 'answered')
        self.assertEqual([s.document_id for s in result.sources], [old.document_id])
        self.assertEqual(len(client.payloads), 4)
        guidance = client.payloads[0]['temporal_context']
        self.assertEqual(guidance['preferred_company_editions'][0]['document_id'], old.document_id)
        for payload in client.payloads[1:]:
            self.assertEqual(payload['temporal_context'], guidance)
