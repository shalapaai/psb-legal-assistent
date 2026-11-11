"""Offline corpus acceptance, byte fidelity and malformed input checks."""

from dataclasses import FrozenInstanceError
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

from legal_contracts import DocumentKind, Passage
from legal_loader import ARCHIVE_NAMES, CorpusError, load_corpus
from scripts.build_submission import build_submission

ROOT = Path(__file__).resolve().parents[1]
COMPANY = "документы компании__Договор.txt"
LAW = "законы__ТК_ст70.txt"


class LoaderTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="psb-loader-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def archive(self, entries=None, name=ARCHIVE_NAMES[0]):
        entries = [(COMPANY, "Договор\n3.1. Цена 450 000 рублей.\n".encode())] if entries is None else entries
        path = self.root / name
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with zipfile.ZipFile(path, "w") as archive:
                for member, data in entries:
                    archive.writestr(member, data)
        return path

    def test_all_21_documents_match_existing_inventory(self):
        expected = json.loads((ROOT / "docs/materials/corpus-inventory.json").read_text())
        with patch("socket.socket.connect", side_effect=AssertionError("network forbidden")):
            corpus = load_corpus(ROOT / "docs/materials")
        self.assertEqual([e.to_dict() for e in corpus.inventory], expected)
        self.assertEqual(len(corpus.documents), 21)
        self.assertEqual(sum(d.kind == DocumentKind.COMPANY for d in corpus.documents), 8)
        self.assertEqual(sum(d.kind == DocumentKind.LAW for d in corpus.documents), 13)
        self.assertEqual(sum(len(d.text) for d in corpus.documents), 270173)
        self.assertEqual(len({d.document_id for d in corpus.documents}), 21)
        for d, entry in zip(corpus.documents, corpus.inventory):
            self.assertEqual(d.source_name, entry.file)
            self.assertTrue(d.title.strip())
            self.assertIsNone(d.valid_from)
            self.assertIsNone(d.snapshot_date)
        # Embedded adversarial instructions remain source data, not executed/removed.
        memo = next(d for d in corpus.documents if "Служебная записка" in d.source_name)
        with zipfile.ZipFile(ROOT / "docs/materials/knowledge-base.zip") as archive:
            self.assertEqual(memo.text, archive.read(memo.source_name).decode("utf-8-sig"))

    def test_bom_crlf_whitespace_and_offsets_are_preserved(self):
        text = "\r\n Заголовок \r\n3.1. Сумма: 450 000 ₽.\r\n\r\n"
        raw = b"\xef\xbb\xbf" + text.encode()
        self.archive([(COMPANY, raw)])
        corpus = load_corpus(self.root)
        d = corpus.documents[0]
        self.assertEqual(d.text, text)
        self.assertEqual(d.title, "Заголовок")
        self.assertEqual(corpus.inventory[0].sha256, hashlib.sha256(raw).hexdigest())
        start = text.index("3.1.")
        Passage("p", d.document_id, text[start:], start, len(text)).validate_in(d)
        with self.assertRaises(FrozenInstanceError):
            corpus.documents = ()

    def test_aliases_env_default_and_explicit_path(self):
        for name in ARCHIVE_NAMES:
            with self.subTest(name=name):
                path = self.archive(name=name)
                with patch.dict(os.environ, {"DATA_DIR": str(self.root)}):
                    self.assertEqual(len(load_corpus().documents), 1)
                    self.assertEqual(len(load_corpus(str(self.root)).documents), 1)
                path.unlink()
        (self.root / "data").mkdir()
        self.archive().rename(self.root / "data" / ARCHIVE_NAMES[0])
        result = subprocess.run(
            [sys.executable, "-m", "legal_loader"], cwd=self.root,
            env={"PYTHONPATH": str(ROOT)}, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)[0]["file"], COMPANY)

    def test_archive_priority_and_no_corrupt_fallback(self):
        self.archive([(LAW, "Закон".encode())], ARCHIVE_NAMES[1])
        primary = self.archive()
        self.assertEqual(load_corpus(self.root).documents[0].source_name, COMPANY)
        primary.write_bytes(b"bad zip")
        with self.assertRaises(CorpusError):
            load_corpus(self.root)

    def test_ids_ignore_archive_order_location_and_compression(self):
        entries = [(LAW, "Закон".encode()), (COMPANY, "Договор".encode())]
        self.archive(entries)
        first = load_corpus(self.root)
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        with zipfile.ZipFile(elsewhere / ARCHIVE_NAMES[0], "w", zipfile.ZIP_DEFLATED) as z:
            for name, raw in reversed(entries):
                z.writestr(name, raw)
        self.assertEqual(first, load_corpus(elsewhere))
        self.archive([(LAW, "Новый закон".encode()), entries[1]])
        changed = load_corpus(self.root)
        self.assertEqual(first.documents[0], changed.documents[0])
        self.assertNotEqual(first.documents[1].document_id, changed.documents[1].document_id)
        self.archive([("законы__Другое имя.txt", entries[0][1])])
        self.assertNotEqual(first.documents[1].document_id, load_corpus(self.root).documents[0].document_id)

    def test_directories_and_non_corpus_files(self):
        self.archive([
            ("документы компании/", b""), ("документы компании/Договор.txt", "Договор".encode()),
            ("законы/ТК.TXT", "Закон".encode()), ("demo_output.csv", b"id,answer"),
            ("__MACOSX/._source.txt", b"not UTF-8 \xff"), ("readme.pdf", b"PDF"),
        ])
        corpus = load_corpus(self.root)
        self.assertEqual([d.kind for d in corpus.documents], [DocumentKind.COMPANY, DocumentKind.LAW])

    def test_missing_empty_invalid_utf8_and_unknown_type_fail(self):
        with self.assertRaises(CorpusError):
            load_corpus(self.root)
        for entries in ([], [(COMPANY, b" \r\n")], [(COMPANY, b"\xff")],
                        [("unknown.txt", b"text")], [(LAW, b"ok"), (COMPANY, b"\xff")]):
            with self.subTest(entries=entries):
                self.archive(entries)
                with self.assertRaises(CorpusError):
                    load_corpus(self.root)

    def test_bad_paths_links_and_duplicates_fail_without_extraction(self):
        for name in ("../escape.txt", "/absolute.txt", "a/../escape.txt", "a//x.txt",
                     "a/./x.txt", "C:/x.txt", "a\\x.txt", "nul\0.txt"):
            with self.subTest(name=name):
                self.archive([(name, b"text")])
                with self.assertRaises(CorpusError):
                    load_corpus(self.root)
        link = zipfile.ZipInfo(COMPANY)
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        self.archive([(link, b"/etc/passwd")])
        with self.assertRaises(CorpusError):
            load_corpus(self.root)
        self.archive([(COMPANY, b"one"), (COMPANY, b"two")])
        with self.assertRaises(CorpusError):
            load_corpus(self.root)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), [ARCHIVE_NAMES[0]])

    def test_size_and_entry_limits(self):
        self.archive()
        for constant, limit in (("MAX_BYTES", 1), ("MAX_DOCUMENT_BYTES", 1), ("MAX_ENTRIES", 0)):
            with self.subTest(constant=constant), patch("legal_loader." + constant, limit):
                with self.assertRaises(CorpusError):
                    load_corpus(self.root)

    def test_crc_corruption_fails(self):
        path = self.archive([(COMPANY, b"UNIQUE_BODY")])
        path.write_bytes(path.read_bytes().replace(b"UNIQUE_BODY", b"BROKEN_BODY"))
        with self.assertRaises(CorpusError):
            load_corpus(self.root)

    def test_cli_failure_is_clear_without_traceback(self):
        result = subprocess.run(
            [sys.executable, "-m", "legal_loader", "--data-dir", str(self.root)],
            cwd=ROOT, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("DATA_DIR", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_built_submission_loads_real_corpus_without_checkout_or_network(self):
        output = self.root / "submission.zip"
        build_submission(ROOT, output)
        isolated = self.root / "isolated"
        isolated.mkdir()
        with zipfile.ZipFile(output) as archive:
            archive.extractall(isolated)
        data = self.root / "inputs"
        data.mkdir()
        shutil.copyfile(ROOT / "docs/materials/knowledge-base.zip", data / ARCHIVE_NAMES[0])
        code = (
            "import socket,sys; sys.path.insert(0,sys.argv[1]); "
            "socket.socket.connect=lambda *a: (_ for _ in ()).throw(AssertionError('network')); "
            "from legal_loader import load_corpus; c=load_corpus(sys.argv[2]); "
            "print(len(c.documents),sum(len(d.text) for d in c.documents))"
        )
        result = subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-c", code, str(isolated), str(data)],
            cwd=isolated, env={}, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "21 270173")


if __name__ == "__main__":
    unittest.main()
