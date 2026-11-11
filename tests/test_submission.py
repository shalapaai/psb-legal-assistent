"""Real build/extract/import gates, including hostile or accidental ZIP contents."""

from pathlib import Path
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

from scripts.build_submission import build_submission
from scripts.check_submission import check_submission
from scripts.submission_rules import ROOT, SUBMISSION_FILES, SubmissionError, validate_files


class SubmissionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="psb-package-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / "source"
        self.source.mkdir()
        for name in SUBMISSION_FILES:
            shutil.copyfile(ROOT / name, self.source / name)
        self.output = self.root / "submission.zip"

    def files(self):
        return {name: (self.source / name).read_bytes() for name in SUBMISSION_FILES}

    def archive(self, files=None):
        with zipfile.ZipFile(self.output, "w") as archive:
            for name, value in (self.files() if files is None else files).items():
                archive.writestr(name, value)
        return self.output

    def test_explicit_inventory_excludes_data_env_and_development_files(self):
        (self.source / ".env").write_text("LLM_API_KEY=test-only-private-value")
        (self.source / "questions.csv").write_text("id,question\n1,x")
        (self.source / "knowledge-base.zip").write_bytes(b"private data")
        (self.source / "legal_debug.py").write_text("print('do not package')")
        (self.source / "tests").mkdir()
        build_submission(self.source, self.output)
        with zipfile.ZipFile(self.output) as archive:
            self.assertEqual(set(archive.namelist()), set(SUBMISSION_FILES))
            for name in SUBMISSION_FILES:
                self.assertEqual(archive.read(name), (self.source / name).read_bytes())
        self.assertEqual(set(check_submission(self.output)), set(SUBMISSION_FILES))

    def test_build_is_reproducible_despite_changed_source_mtime(self):
        build_submission(self.source, self.output)
        first = self.output.read_bytes()
        for name in SUBMISSION_FILES:
            os.utime(self.source / name, (1700000000, 1700000000))
        build_submission(self.source, self.output)
        self.assertEqual(first, self.output.read_bytes())

    def test_missing_file_and_symlink_are_rejected(self):
        path = self.source / "legal_engine.py"
        original = path.read_bytes()
        path.unlink()
        with self.assertRaises(SubmissionError):
            build_submission(self.source, self.output)
        external = self.root / "external.py"
        external.write_bytes(original)
        path.symlink_to(external)
        with self.assertRaises(SubmissionError):
            build_submission(self.source, self.output)

    def test_invalid_build_does_not_replace_previous_archive(self):
        build_submission(self.source, self.output)
        first = self.output.read_bytes()
        (self.source / "requirements.txt").write_text("httpx>=0.28\n")
        with self.assertRaises(SubmissionError):
            build_submission(self.source, self.output)
        self.assertEqual(self.output.read_bytes(), first)

    def test_nested_extra_missing_and_traversal_entries_are_rejected(self):
        base = self.files()
        variants = [
            {"outer/" + name: data for name, data in base.items()},
            base | {".env": b"test-only-private"},
            base | {"../legal_extra.py": b"x=1"},
            base | {"legal_extra.py": b"x=1"},
            {name: data for name, data in base.items() if name != "solution.py"},
        ]
        for files in variants:
            with self.subTest(names=list(files)), self.assertRaises(SubmissionError):
                check_submission(self.archive(files))

    def test_duplicate_and_symlink_zip_members_are_rejected(self):
        self.archive()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with zipfile.ZipFile(self.output, "a") as archive:
                archive.writestr("solution.py", b"print('duplicate')")
        with self.assertRaises(SubmissionError):
            check_submission(self.output)
        with zipfile.ZipFile(self.output, "w") as archive:
            for name, value in self.files().items():
                info = zipfile.ZipInfo(name)
                info.create_system = 3
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                archive.writestr(info, value)
        with self.assertRaises(SubmissionError):
            check_submission(self.output)

    def test_bad_zip_and_excessive_sizes_are_rejected(self):
        self.output.write_bytes(b"not a zip")
        with self.assertRaises(SubmissionError):
            check_submission(self.output)
        self.archive()
        with patch("scripts.check_submission.MAX_BYTES", 10), self.assertRaises(SubmissionError):
            check_submission(self.output)
        with patch("scripts.submission_rules.MAX_BYTES", 10), self.assertRaises(SubmissionError):
            validate_files(self.files())

    def test_requirements_must_be_pinned_allowed_and_unique(self):
        for content in (
            "httpx>=0.28.1", "httpx==0.27.2", "redis==5.0.0", "-r private.txt",
            "httpx @ https://example.invalid/pkg.whl", "httpx==0.28.1\nhttpx==0.28.1",
        ):
            with self.subTest(content=content), self.assertRaises(SubmissionError):
                validate_files(self.files() | {"requirements.txt": content.encode()})

    def test_undeclared_external_and_local_package_imports_are_rejected(self):
        for code in ("import requests", "import redis", "from web.api import app", "from .legal_contracts import Query", "import legal_engine.hidden"):
            with self.subTest(code=code), self.assertRaises(SubmissionError):
                validate_files(self.files() | {"solution.py": code.encode()})
        with self.assertRaises(SubmissionError):
            validate_files(self.files() | {"solution.py": b"import httpx", "requirements.txt": b""})

    def test_obvious_credentials_in_assignments_defaults_and_headers_are_rejected(self):
        examples = (
            "LLM_API_KEY = 'test-private-value'", "config.api_key = 'test-private-value'",
            "headers = {'Authorization': 'Bearer test-private-value'}",
            "os.environ['OPENAI_API_KEY'] = 'test-private-value'",
            "client = Client(api_key='test-private-value')",
            "def client(api_key='test-private-value'): pass",
            "def client(*, password='test-private-value'): pass",
        )
        for code in examples:
            with self.subTest(code=code), self.assertRaises(SubmissionError) as caught:
                validate_files(self.files() | {"solution.py": code.encode()})
            self.assertNotIn("test-private-value", str(caught.exception))
        with self.assertRaises(SubmissionError):
            validate_files(self.files() | {"solution.py": ("value = 'sk-" + "x" * 30 + "'").encode()})

    def test_syntax_errors_are_reported_without_source_text(self):
        with self.assertRaises(SubmissionError) as caught:
            validate_files(self.files() | {"solution.py": b"bad test-private-value = ("})
        self.assertNotIn("test-private-value", str(caught.exception))

    def test_imports_have_no_inherited_credentials_or_pythonpath(self):
        path = self.source / "legal_engine.py"
        path.write_text(path.read_text() + "\nimport os\nassert 'LLM_API_KEY' not in os.environ\nassert 'PYTHONPATH' not in os.environ\n")
        build_submission(self.source, self.output)
        with patch.dict(os.environ, {"LLM_API_KEY": "test-private-value", "PYTHONPATH": "/outside/project"}):
            check_submission(self.output)

    def test_network_side_effects_and_child_output_are_not_accepted_or_echoed(self):
        path = self.source / "legal_engine.py"
        path.write_text(path.read_text() + "\nimport socket\nprint('test-private-value')\nsocket.create_connection(('proxy.invalid', 443))\n")
        build_submission(self.source, self.output)
        with self.assertRaises(SubmissionError) as caught:
            check_submission(self.output)
        self.assertNotIn("test-private-value", str(caught.exception))

    def test_import_time_exit_does_not_pass_as_success(self):
        path = self.source / "legal_engine.py"
        path.write_text(path.read_text() + "\nimport sys\nsys.exit(0)\n")
        build_submission(self.source, self.output)
        with self.assertRaises(SubmissionError):
            check_submission(self.output)

    def test_hanging_import_has_a_bounded_smoke_timeout(self):
        path = self.source / "legal_engine.py"
        path.write_text(path.read_text() + "\nwhile True: pass\n")
        build_submission(self.source, self.output)
        with self.assertRaises(SubmissionError):
            check_submission(self.output, timeout_seconds=0.1)

    def test_scripts_run_from_an_unrelated_working_directory(self):
        build = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts/build_submission.py"), "--source-root", str(self.source), "--output", str(self.output)],
            cwd=self.root, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(build.returncode, 0, build.stderr)
        check = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts/check_submission.py"), str(self.output)],
            cwd=self.root, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(check.returncode, 0, check.stderr)
        self.assertIn("CSV", check.stdout)


if __name__ == "__main__":
    unittest.main()
