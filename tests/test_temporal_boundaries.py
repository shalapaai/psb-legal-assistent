from datetime import date
from pathlib import Path
import unittest

from legal_chunks import chunk_documents
from legal_contracts import Document, DocumentKind, Query
from legal_engine import RetrievalEngine
from legal_loader import load_corpus
from legal_prose import ProseEngine
from legal_timeline import law_amendments, law_change_notes, query_periods

ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 11, 14)


class TemporalBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = load_corpus(ROOT / 'docs/materials')
        cls.passages = chunk_documents(cls.corpus.documents)
        cls.engine = ProseEngine(cls.corpus.documents, cls.passages, None,
                                 retrieval=RetrievalEngine(cls.corpus.documents, cls.passages, None),
                                 today=TODAY)

    def law(self, fragment):
        return next(d for d in self.corpus.documents
                    if d.kind is DocumentKind.LAW and fragment in d.source_name)

    def brief(self, question):
        query = Query('1', question)
        _, shown = self.engine._law_context(self.engine._law_passages_for(query, None))
        return self.engine.date_brief(query, shown)

    def user_message(self, question):
        query = Query('1', question)
        return self.engine.build_messages(query, self.engine._law_passages_for(query, None))[1]['content']

    def test_specification_boundary_after_is_exclusive(self):
        first = self.brief('Спецификация подписана 1 октября 2024 года. Куда доставлять товар по договору '
                           'с ООО «Альфа-Трейд»?')
        self.assertIn('спецификация 01.10.2024 — условие не выполнено', first)
        self.assertIn('граничная дата не включается', first)
        second = self.brief('Спецификация подписана 2 октября 2024 г. Куда доставлять товар?')
        self.assertIn('спецификация 02.10.2024 — условие выполнено', second)
        self.assertIn('п. 3.2', second)

    def test_month_precision_does_not_pick_a_side_of_the_boundary(self):
        brief = self.brief('Спецификацию подписали в октябре 2024 года. Какой адрес доставки?')
        self.assertIn('спецификация октябрь 2024 — по этой точности даты условие не определить', brief)

    def test_delivery_date_does_not_replace_specification_date(self):
        brief = self.brief('Партия поставлена 20 октября 2024 года. По какому адресу её должны были привезти?')
        self.assertIn('не от даты поставки (20.10.2024)', brief)
        self.assertNotIn('условие выполнено', brief)
        mixed = self.brief('Поставка 15 октября 2024 по спецификации от 25 сентября 2024. Какой адрес?')
        self.assertIn('спецификация 25.09.2024 — условие не выполнено', mixed)
        self.assertNotIn('15.10.2024 — условие', mixed)

    def test_participle_of_delivery_is_a_delivery_date(self):
        periods, _ = query_periods(Query('1', 'Партия поставлена 20 октября 2024 года.'))
        self.assertEqual([p.role for p in periods], ['delivery'])

    def test_regulation_edition_switches_on_its_start_date(self):
        before = self.brief('Договор на 5 млн рублей заключаем 28 февраля 2025 г. Нужно согласование '
                            'финансового директора?')
        self.assertIn('на 28.02.2025 применяется редакция от 10.01.2023', before)
        on = self.brief('Договор на 5 млн рублей заключаем 1 марта 2025 г. Нужно согласование '
                        'финансового директора?')
        self.assertIn('на 01.03.2025 применяется редакция от 01.03.2025', on)
        august = self.brief('Договор на 12 млн рублей заключали в августе 2024 года. Нужно ли было '
                            'одобрение генерального директора?')
        self.assertIn('на август 2024 применяется редакция от 10.01.2023', august)

    def test_compliance_letter_starts_on_its_effective_date_not_signature(self):
        before = self.brief('Договор с иностранной компанией подписываем 20 апреля 2025 года. '
                            'Нужна санкционная проверка?')
        self.assertIn('требование действует с 21.04.2025; на 20.04.2025 к событию не применяется', before)
        on = self.brief('Договор с иностранной компанией подписываем 21.04.2025. Нужна санкционная проверка?')
        self.assertIn('на 21.04.2025 к событию применяется', on)
        self.assertNotIn('15.04.2025 к событию', on)

    def test_future_law_note_is_not_a_norm_in_force(self):
        self.assertEqual(self.brief('В каких случаях заключается срочный трудовой договор?'), '')
        self.assertEqual(self.brief('Какой максимальный срок испытания можно установить главному бухгалтеру?'), '')
        later = self.brief('Можно ли заключить срочный трудовой договор в 2027 году на время отпуска?')
        self.assertIn('изменения вступают в силу с 01.03.2027, их текста в базе нет', later)

    def test_missing_earlier_law_edition_is_reported_not_restored(self):
        probation = self.brief('Какой испытательный срок для главбуха можно было установить в 2024 году?')
        self.assertIn('статья 70: в базе редакция, действующая с 01.09.2026', probation)
        self.assertIn('по памяти её не восстанавливать', probation)
        rate = self.brief('Какая ставка налога на прибыль была в 2024 году?')
        self.assertIn('пункт 1: в базе редакция, действующая с 01.01.2026', rate)

    def test_retroactive_note_moves_the_start_of_the_edition(self):
        document = self.law('НК_ст284')
        clause = next(a for a in law_amendments(document)
                      if a.unit == 'Пункт 1.2' and a.effective == date(2023, 8, 31))
        self.assertEqual(clause.applies_from, date(2023, 1, 1))
        periods, _ = query_periods(Query('1', 'Ставка для резидентов ОЭЗ в июне 2023 года?'))
        unit = [p for p in self.passages if p.document_id == document.document_id
                and p.start <= clause.provision_start < p.end]
        notes = law_change_notes(document, unit, periods, today=TODAY)
        self.assertFalse(any('пункт 1.2: в базе редакция' in n for n in notes), notes)

    def test_amendments_attach_to_the_provision_below_them(self):
        document = self.law('ТК_ст59')
        amendments = law_amendments(document)
        self.assertEqual({a.effective for a in amendments}, {date(2027, 3, 1), date(2026, 9, 1)})
        self.assertTrue(all(document.text[a.provision_start:].startswith('Статья 59.') for a in amendments))

    def test_brief_is_absent_when_dates_change_nothing(self):
        self.assertEqual(self.brief('Какая арендная плата по договору с ООО «Северный Склад»?'), '')
        self.assertNotIn('СПРАВКА О ДАТАХ', self.user_message('Какой МРОТ установлен?'))

    def test_brief_reaches_the_prompt_before_the_question_without_technical_ids(self):
        message = self.user_message('Спецификация подписана 1 октября 2024 года. Какой адрес доставки?')
        self.assertLess(message.index('СПРАВКА О ДАТАХ'), message.index('ВОПРОС\n'))
        self.assertNotIn('passage-', message)

    def test_unrelated_laws_get_no_date_notes(self):
        brief = self.brief('Договор с иностранной компанией подписываем 20 апреля 2025 года. '
                           'Нужна санкционная проверка?')
        self.assertNotIn('ТК РФ', brief)
        self.assertNotIn('НК РФ', brief)

    def test_synthetic_law_without_export_date_gets_no_notes(self):
        document = Document('law-x', 'Статья 1', 'законы__x.txt',
                            'Статья 1 изменена с 1 марта 2027 г.\n\nСтатья 1. Текст.', DocumentKind.LAW)
        periods, _ = query_periods(Query('1', 'Как в 2027 году?'))
        self.assertEqual(law_change_notes(document, (), periods, today=TODAY, whole_document=True), [])


if __name__ == '__main__':
    unittest.main()
