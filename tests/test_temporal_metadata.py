"""Temporal acceptance on organizer sources and conservative missing-data cases."""

from dataclasses import replace
from datetime import date
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import zipfile

from legal_chunks import chunk_documents
from legal_contracts import Document, DocumentKind, Query
from legal_generation import build_messages
from legal_loader import load_corpus
from legal_timeline import build_timeline

ROOT = Path(__file__).resolve().parents[1]


class TemporalMetadataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = load_corpus(ROOT / "docs/materials")
        cls.documents = cls.corpus.documents

    def document(self, name):
        return next(d for d in self.documents if name in d.source_name)

    def synthetic(self, text, *, kind=DocumentKind.COMPANY):
        return Document("synthetic", text.splitlines()[0], "снимок-2099.txt", text, kind)

    def test_letter_date_is_not_start_of_requirement(self):
        letter = self.document("Письмо")
        self.assertEqual(letter.signed_at, date(2025, 4, 15))
        self.assertEqual(letter.valid_from, date(2025, 4, 21))
        self.assertIsNone(letter.valid_to)
        self.assertIn("до подписания любого договора с иностранным контрагентом", letter.applicability)
        self.assertIn("до внесения соответствующих изменений в Регламент", letter.applicability)

    def test_addendum_distinguishes_signature_effect_and_specification_condition(self):
        addendum = self.document("Доп соглашение")
        self.assertEqual(addendum.signed_at, date(2024, 9, 3))
        self.assertEqual(addendum.valid_from, date(2024, 9, 3))
        self.assertIsNone(addendum.valid_to)
        self.assertEqual(addendum.applicability,
                         "Новый адрес доставки применяется к партиям Товара, "
                         "Спецификации на которые подписаны после 1 октября 2024 г.")

    def test_regulations_distinguish_edition_approval_and_effect(self):
        old, new = self.document("ред 2023"), self.document("ред 2025")
        self.assertEqual(old.version_label, "Редакция от 10.01.2023")
        self.assertEqual(new.version_label, "Редакция от 01.03.2025")
        self.assertEqual(old.valid_to, date(2025, 3, 1))
        self.assertEqual(new.valid_from, old.valid_to)
        self.assertIsNone(old.valid_from)
        self.assertIsNone(new.valid_to)
        self.assertIsNone(old.signed_at)
        self.assertIsNone(new.signed_at)

    def test_law_snapshot_never_sets_whole_article_validity(self):
        laws = [d for d in self.documents if d.kind == DocumentKind.LAW]
        self.assertEqual(len(laws), 13)
        for law in laws:
            with self.subTest(law=law.source_name):
                self.assertEqual(law.snapshot_date, date(2026, 10, 10))
                for field in ("valid_from", "valid_to", "version_label", "signed_at"):
                    self.assertIsNone(getattr(law, field))
        self.assertIn("1 марта 2027", self.document("ТК_ст59").text)

    def test_contract_dates_require_explicit_effect_and_preserve_renewal(self):
        supply = self.document("Договор поставки П-17")
        other = self.document("Договор поставки ПТ-05")
        lease = self.document("Договор аренды")
        self.assertEqual(supply.signed_at, date(2024, 2, 12))
        self.assertEqual(supply.valid_from, supply.signed_at)
        self.assertIn("до 31 декабря 2026", supply.applicability)
        self.assertIsNone(supply.valid_to)
        self.assertEqual(other.signed_at, date(2023, 6, 20))
        self.assertIsNone(other.valid_from)
        self.assertIsNone(other.valid_to)
        self.assertIn("автоматически продлевается", other.applicability)
        self.assertIn("если ни одна из Сторон не заявит", other.applicability)
        self.assertEqual(lease.signed_at, date(2024, 8, 1))
        self.assertIsNone(lease.valid_from)
        self.assertIsNone(lease.valid_to)
        self.assertIn("неопределённый срок", lease.applicability)

    def test_relations_link_only_explicit_targets_and_clauses(self):
        links = {(r.source_document_id, r.target_document_id, r.kind, r.locator)
                 for r in self.corpus.relations}
        self.assertEqual(links, {
            (self.document("Доп соглашение").document_id,
             self.document("Договор поставки П-17").document_id, "amends", "п. 3.2"),
            (self.document("Письмо").document_id,
             self.document("ред 2025").document_id, "supplements", "п. 5.4"),
            (self.document("ред 2025").document_id,
             self.document("ред 2023").document_id, "replaces", None),
        })

    def test_relation_quotes_are_exact_source_spans(self):
        docs = {d.document_id: d for d in self.documents}
        for link in self.corpus.relations:
            with self.subTest(kind=link.kind):
                self.assertIn(link.target_document_id, docs)
                self.assertNotEqual(link.source_document_id, link.target_document_id)
                self.assertGreaterEqual(link.start, 0)
                self.assertGreater(link.end, link.start)
                self.assertEqual(docs[link.source_document_id].text[link.start:link.end], link.quote)
                self.assertEqual(json.loads(link.to_json())["quote"], link.quote)

    def test_text_ids_inventory_and_passage_offsets_survive_enrichment(self):
        originals = tuple(replace(d, version_label=None, valid_from=None, valid_to=None,
                                  signed_at=None, snapshot_date=None, applicability=None)
                          for d in self.documents)
        with zipfile.ZipFile(ROOT / "docs/materials/knowledge-base.zip") as archive:
            for document in self.documents:
                self.assertEqual(document.text, archive.read(document.source_name).decode("utf-8-sig"))
        self.assertEqual(chunk_documents(originals), chunk_documents(self.documents))
        self.assertEqual(build_timeline(originals).documents, self.documents)
        expected = json.loads((ROOT / "docs/materials/corpus-inventory.json").read_text())
        self.assertEqual([entry.to_dict() for entry in self.corpus.inventory], expected)

    def test_metadata_reaches_generation_as_iso_dates_and_literal_condition(self):
        document = self.document("Доп соглашение")
        passages = chunk_documents((document,))
        messages = build_messages(Query("temporal", "Куда доставить товар?"),
                                  {document.document_id: document}, passages)
        context = json.loads(messages[1]["content"])["context"]
        self.assertTrue(context)
        for item in context:
            metadata = item["document"]
            self.assertEqual(metadata["signed_at"], "2024-09-03")
            self.assertEqual(metadata["valid_from"], "2024-09-03")
            self.assertEqual(metadata["applicability"], document.applicability)
            self.assertNotIn("text", metadata)

    def test_unknown_dates_are_not_guessed_from_body_or_filename(self):
        document = self.synthetic(
            "ДОГОВОР № Н-01/2024\nУпоминаются 1 января 2024 г. и 31 декабря 2099 г.\n"
            "Дата поставки — 1 декабря 2025 г.\nДоговор вступает в силу с даты подписания."
        )
        result = build_timeline((document,)).documents[0]
        for field in ("signed_at", "valid_from", "valid_to", "snapshot_date", "version_label"):
            self.assertIsNone(getattr(result, field))

    def test_invalid_and_conflicting_explicit_dates_remain_unknown(self):
        cases = (
            ("ДОГОВОР\nг. Москва — 31 февраля 2024 г.", "signed_at"),
            ("РЕГЛАМЕНТ\nДействует с 31.02.2024.", "valid_from"),
            ("РЕГЛАМЕНТ\nДействует с 01.03.2024. Действует с 01.04.2024.", "valid_from"),
            ("РЕГЛАМЕНТ\nРедакция от 31.02.2024", "version_label"),
            ("РЕГЛАМЕНТ\nРедакция от 01.03.2024\nРедакция от 01.04.2024", "version_label"),
            ("ДОГОВОР\nг. Москва — 1 марта 2024 г.\nг. Москва — 2 марта 2024 г.", "signed_at"),
        )
        for text, field in cases:
            with self.subTest(text=text):
                self.assertIsNone(getattr(build_timeline((self.synthetic(text),)).documents[0], field))

    def test_conflicting_start_does_not_fall_back_to_signature(self):
        document = self.synthetic(
            "ДОГОВОР\nг. Москва — 1 марта 2024 г.\nДействует с 01.04.2024.\n"
            "Договор вступает в силу с даты подписания."
        )
        result = build_timeline((document,)).documents[0]
        self.assertEqual(result.signed_at, date(2024, 3, 1))
        self.assertIsNone(result.valid_from)

    def test_invalid_interval_does_not_crash_loader_or_invent_validity(self):
        document = self.synthetic(
            "РЕГЛАМЕНТ\nРЕДАКЦИЯ УТРАТИЛА СИЛУ с 01.03.2024\nДействует с 01.04.2024."
        )
        result = build_timeline((document,)).documents[0]
        self.assertIsNone(result.valid_from)
        self.assertIsNone(result.valid_to)

    def test_approval_and_referenced_editions_are_not_own_edition(self):
        document = self.synthetic(
            "РЕГЛАМЕНТ\nУтверждён приказом № 14-П от 17.02.2025\n"
            "Редакция от 10.01.2023 утрачивает силу."
        )
        result = build_timeline((document,)).documents[0]
        self.assertIsNone(result.signed_at)
        self.assertIsNone(result.valid_from)
        self.assertIsNone(result.version_label)

    def test_law_future_annotations_do_not_become_whole_document_metadata(self):
        document = self.synthetic(
            "Источник: Закон от 01.01.2000\nДата выгрузки: 10.10.2026\n"
            "Статья изменена с 1 марта 2027 г.\nДействует с 01.03.2027.\n"
            "Редакция от 01.03.2027", kind=DocumentKind.LAW,
        )
        result = build_timeline((document,)).documents[0]
        self.assertEqual(result.snapshot_date, date(2026, 10, 10))
        self.assertIsNone(result.valid_from)
        self.assertIsNone(result.version_label)
        invalid = replace(document, text=document.text.replace("10.10.2026", "31.02.2026"))
        self.assertIsNone(build_timeline((invalid,)).documents[0].snapshot_date)

    def test_absent_targets_do_not_create_relations(self):
        for source in (self.document("Письмо"), self.document("Доп соглашение"),
                       self.document("ред 2025")):
            with self.subTest(source=source.source_name):
                timeline = build_timeline((source,))
                self.assertEqual(timeline.relations, ())
                self.assertEqual(timeline.documents, (source,))

    def test_ambiguous_targets_are_not_resolved_by_largest_date(self):
        for target, kind in ((self.document("Договор поставки П-17"), "amends"),
                             (self.document("ред 2025"), "supplements"),
                             (self.document("ред 2023"), "replaces")):
            with self.subTest(kind=kind):
                duplicate = replace(target, document_id="duplicate", source_name="duplicate-2099.txt")
                timeline = build_timeline(self.documents + (duplicate,))
                self.assertFalse(any(r.kind == kind for r in timeline.relations))

    def test_related_newer_revision_does_not_override_explicit_letter_reference(self):
        new = self.document("ред 2025")
        future = replace(new, document_id="future", text=new.text.replace("01.03.2025", "01.03.2027"))
        timeline = build_timeline(self.documents + (future,))
        letter_link = next(r for r in timeline.relations if r.kind == "supplements")
        self.assertEqual(letter_link.target_document_id, new.document_id)

    def test_crlf_nbsp_and_archive_order_do_not_break_spans(self):
        documents = tuple(replace(d, text=d.text.replace(" ", "\xa0").replace("\n", "\r\n"))
                          for d in self.documents)
        timeline = build_timeline(documents)
        self.assertEqual(timeline, build_timeline(timeline.documents))
        self.assertEqual(timeline.relations, build_timeline(tuple(reversed(documents))).relations)
        docs = {d.document_id: d for d in timeline.documents}
        self.assertEqual(len(timeline.relations), 3)
        self.assertEqual(docs[self.document("Письмо").document_id].valid_from, date(2025, 4, 21))
        self.assertEqual(docs[self.document("Доп соглашение").document_id].signed_at, date(2024, 9, 3))
        for link in timeline.relations:
            self.assertEqual(docs[link.source_document_id].text[link.start:link.end], link.quote)

    def test_enrichment_is_offline_and_rejects_duplicate_ids(self):
        with patch("socket.socket.connect", side_effect=AssertionError("network forbidden")):
            self.assertEqual(build_timeline(self.documents).documents, self.documents)
        with self.assertRaises(ValueError):
            build_timeline((self.documents[0], self.documents[0]))


if __name__ == "__main__":
    unittest.main()
