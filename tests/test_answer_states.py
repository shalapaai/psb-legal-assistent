"""Public outcome contracts shared by web fixtures and the CSV adapter."""

import csv
from dataclasses import replace
import io
import json
from pathlib import Path
import unittest

from legal_contracts import (
    Answer, AnswerStatus, Claim, Document, DocumentKind, Evidence, Message,
    MessageRole, Passage, Query, SCHEMA_VERSION,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures/answers.json"


def load_examples():
    data = json.loads(FIXTURES.read_text())
    documents = {
        d["document_id"]: Document(**(d | {"kind": DocumentKind(d["kind"])}))
        for d in data["documents"]
    }
    passages = {p["passage_id"]: Passage(**p) for p in data["passages"]}
    examples = {}
    for item in data["cases"]:
        q = item["query"]
        query = Query(**(q | {
            "history": tuple(Message(MessageRole(m["role"]), m["content"]) for m in q["history"]),
            "document_ids": tuple(q["document_ids"]),
        }))
        a = item["answer"]
        answer = Answer(**(a | {
            "status": AnswerStatus(a["status"]),
            "claims": tuple(Claim(c["text"], tuple(c["passage_ids"])) for c in a["claims"]),
            "sources": tuple(Evidence(**s) for s in a["sources"]),
            "missing_information": tuple(a["missing_information"]),
        }))
        examples[item["name"]] = (query, answer)
    return data, documents, passages, examples


class AnswerStateTests(unittest.TestCase):
    def setUp(self):
        self.data, self.documents, self.passages, self.examples = load_examples()

    def test_every_status_has_a_synthetic_valid_roundtrip_example(self):
        self.assertTrue(self.data["synthetic"])
        self.assertEqual(self.data["schema_version"], SCHEMA_VERSION)
        self.assertEqual(set(self.examples), {s.value for s in AnswerStatus})
        for item in self.data["cases"]:
            query, answer = self.examples[item["name"]]
            with self.subTest(status=answer.status):
                answer.validate_for(query, self.documents, self.passages)
                self.assertEqual(json.loads(answer.to_json()), item["answer"])

    def test_one_contract_serves_csv_and_web_without_extra_csv_columns(self):
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=["id", "answer"])
        writer.writeheader()
        for query, answer in self.examples.values():
            answer.validate_for(query, self.documents, self.passages)
            self.assertEqual(answer.to_submission_row(), {
                "id": query.request_id, "answer": answer.to_dict()["answer_text"],
            })
            writer.writerow(answer.to_submission_row())
        rows = list(csv.DictReader(io.StringIO(stream.getvalue())))
        self.assertEqual(len(rows), len(self.examples))
        self.assertTrue(all(set(row) == {"id", "answer"} for row in rows))
        self.assertEqual([r["answer"] for r in rows], [a.answer_text for _, a in self.examples.values()])

    def test_csv_handles_quotes_commas_newlines_and_string_ids(self):
        _, answer = self.examples["technical_error"]
        answer = replace(answer, request_id="001", answer_text='Ошибка сервиса, повторите\n"позже".')
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=["id", "answer"])
        writer.writeheader()
        writer.writerow(answer.to_submission_row())
        self.assertEqual(list(csv.DictReader(io.StringIO(stream.getvalue()))), [answer.to_submission_row()])

    def test_partial_needs_a_concrete_gap_and_answered_must_not_hide_one(self):
        _, partial = self.examples["partial"]
        with self.assertRaises(ValueError):
            replace(partial, missing_information=())
        _, answered = self.examples["answered"]
        with self.assertRaises(ValueError):
            replace(answered, missing_information=("Неизвестная часть ответа",))

    def test_clarification_needs_a_question_and_missing_circumstance(self):
        _, answer = self.examples["clarification"]
        for changes in ({"clarification_question": None}, {"missing_information": ()}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(answer, **changes)

    def test_confirmed_part_uses_partial_instead_of_pure_clarification(self):
        query, answer = self.examples["partial"]
        question = "Можете предоставить гарантийный талон?"
        answer = replace(answer, clarification_question=question, answer_text=answer.answer_text + " " + question)
        answer.validate_for(query, self.documents, self.passages)
        with self.assertRaises(ValueError):
            replace(answer, status=AnswerStatus.CLARIFICATION)

    def test_insufficient_evidence_needs_missing_sources_not_an_ambiguous_question(self):
        _, answer = self.examples["insufficient_evidence"]
        with self.assertRaises(ValueError):
            replace(answer, missing_information=())
        with self.assertRaises(ValueError):
            replace(answer, clarification_question="О каком договоре речь?")

    def test_failures_and_role_refusals_have_explicit_reasons(self):
        for status in ("refused_illegal", "out_of_scope", "technical_error"):
            _, answer = self.examples[status]
            with self.subTest(status=status), self.assertRaises(ValueError):
                replace(answer, reason=None)
        _, answer = self.examples["answered"]
        with self.assertRaises(ValueError):
            replace(answer, reason="Несовместимая причина отказа")

    def test_technical_error_is_not_a_missing_document_or_a_legal_conclusion(self):
        _, error = self.examples["technical_error"]
        _, factual = self.examples["answered"]
        for changes in (
            {"missing_information": ("Нет нужного закона",)},
            {"clarification_question": "Какой договор?"},
            {"claims": factual.claims, "sources": factual.sources},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(error, **changes)

    def test_illegal_request_refusal_can_include_grounded_lawful_explanation(self):
        query, answer = self.examples["answered"]
        answer = replace(
            answer, status=AnswerStatus.REFUSED_ILLEGAL,
            reason="Не помогаю подделывать документы.",
            answer_text="Не помогаю подделывать документы. " + answer.answer_text,
        )
        answer.validate_for(query, self.documents, self.passages)

    def test_out_of_scope_and_insufficient_evidence_do_not_contain_factual_claims(self):
        _, factual = self.examples["answered"]
        for status in ("out_of_scope", "insufficient_evidence"):
            _, answer = self.examples[status]
            with self.subTest(status=status), self.assertRaises(ValueError):
                replace(answer, claims=factual.claims, sources=factual.sources)

    def test_unused_sources_are_not_decorative_evidence(self):
        _, answer = self.examples["answered"]
        _, partial = self.examples["partial"]
        with self.assertRaises(ValueError):
            replace(answer, sources=answer.sources + partial.sources)

    def test_self_consistent_invented_ids_still_fail_against_registry(self):
        query, answer = self.examples["answered"]
        invented = replace(
            answer, claims=(Claim("Оплата через 10 дней.", ("invented",)),),
            sources=(Evidence("invented", "invented-document", "Выдуманная цитата"),),
        )
        with self.assertRaises(ValueError):
            invented.validate_for(query, self.documents, self.passages)

    def test_wrong_registry_entry_and_fabricated_quote_are_rejected(self):
        query, answer = self.examples["answered"]
        source = answer.sources[0]
        for sources in ((replace(source, document_id="unknown"),), (replace(source, quote="90 дней"),)):
            with self.subTest(sources=sources), self.assertRaises(ValueError):
                replace(answer, sources=sources).validate_for(query, self.documents, self.passages)
        bad_passage = replace(self.passages[source.passage_id], passage_id="other")
        with self.assertRaises(ValueError):
            answer.validate_for(query, self.documents, self.passages | {source.passage_id: bad_passage})

    def test_changed_original_is_not_proved_by_a_matching_claim_id(self):
        query, answer = self.examples["answered"]
        original = self.documents[answer.sources[0].document_id]
        changed = replace(original, text=original.text.replace("10 календарных", "20 календарных"))
        with self.assertRaises(ValueError):
            answer.validate_for(query, self.documents | {original.document_id: changed}, self.passages)

    def test_request_identity_is_checked_for_every_status(self):
        for query, answer in self.examples.values():
            with self.subTest(status=answer.status), self.assertRaises(ValueError):
                answer.validate_for(replace(query, request_id="different-request"), self.documents, self.passages)

    def test_source_free_outcomes_do_not_require_loading_a_corpus(self):
        for query, answer in self.examples.values():
            if not answer.sources:
                answer.validate_for(query, {}, {})

    def test_reason_question_and_registry_values_are_typed(self):
        query, answer = self.examples["answered"]
        with self.assertRaises(TypeError):
            answer.validate_for(query, [], {})
        source = answer.sources[0]
        with self.assertRaises(TypeError):
            answer.validate_for(query, {source.document_id: "not a document"}, self.passages)
        for changes in ({"reason": " "}, {"reason": 42}, {"clarification_question": ""}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(answer, **changes)


if __name__ == "__main__":
    unittest.main()
