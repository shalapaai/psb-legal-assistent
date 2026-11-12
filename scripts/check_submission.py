"""Validate a flat ZIP; optionally run batch with a clean runtime and loopback API."""

import argparse
import csv
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import zipfile
import zlib

if __package__:
    from .submission_rules import MAX_BYTES, ROOT, SUBMISSION_FILES, SubmissionError, validate_files
else:
    from submission_rules import MAX_BYTES, ROOT, SUBMISSION_FILES, SubmissionError, validate_files


SUCCESS = "PSB_IMPORTS_AND_HELP_OK"
CHILD = r'''
import importlib
import importlib.metadata
import json
from pathlib import Path
import runpy
import socket
import sys

root = Path(sys.argv[1]).resolve()
pins = json.loads(sys.argv[2])
modules = json.loads(sys.argv[3])
sys.path.insert(0, str(root))

def no_network(*args, **kwargs):
    raise RuntimeError("Network is disabled during packaging smoke")

socket.socket.connect = no_network
socket.socket.connect_ex = no_network
socket.create_connection = no_network
socket.getaddrinfo = no_network
try:
    for name, version in pins.items():
        if importlib.metadata.version(name) != version:
            raise RuntimeError("Install the pinned requirements before checking")
    for name in modules:
        module = importlib.import_module(name)
        if Path(module.__file__).resolve().parent != root:
            raise RuntimeError("Module was imported from outside the archive")
except BaseException:
    sys.exit(1)
sys.argv = [str(root / "solution.py"), "--help"]
try:
    runpy.run_path(str(root / "solution.py"), run_name="__main__")
except SystemExit as exc:
    if exc.code not in (None, 0):
        sys.exit(1)
except BaseException:
    sys.exit(1)
print("PSB_IMPORTS_AND_HELP_OK")
'''


def check_submission(path: Path, *, timeout_seconds: float = 30,
                     python_executable: str | Path = sys.executable) -> tuple[str, ...]:
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise SubmissionError("ZIP отсутствует или превышает предел 128 МБ")
    try:
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            names = [entry.filename for entry in entries]
            if len(names) != len(set(names)) or set(names) != set(SUBMISSION_FILES):
                raise SubmissionError("Нужны только разрешённые уникальные корневые файлы")
            if sum(entry.file_size for entry in entries) > MAX_BYTES:
                raise SubmissionError("Распакованные файлы превышают предел 128 МБ")
            for entry in entries:
                mode = entry.external_attr >> 16
                if stat.S_IFMT(mode) not in {0, stat.S_IFREG} or entry.is_dir() or entry.flag_bits & 1:
                    raise SubmissionError("Ссылки, каталоги и зашифрованные файлы запрещены")
            files = {entry.filename: archive.read(entry) for entry in entries}
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, zlib.error):
        raise SubmissionError("Повреждённый или неподдерживаемый ZIP") from None
    pins = validate_files(files)
    with tempfile.TemporaryDirectory(prefix="psb-submission-") as directory:
        root = Path(directory)
        for name, data in files.items():
            (root / name).write_bytes(data)
        # Do not inherit PYTHONPATH, API credentials, .env or developer proxy settings.
        env = {"PYTHONDONTWRITEBYTECODE": "1"}
        if "SYSTEMROOT" in os.environ:
            env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
        modules = sorted(Path(name).stem for name in names if name.endswith(".py"))
        try:
            result = subprocess.run(
                [str(python_executable), "-I", "-B", "-c", CHILD, str(root), json.dumps(pins), json.dumps(modules)],
                cwd=root, env=env, capture_output=True, text=True, timeout=timeout_seconds,
            )
        except (subprocess.TimeoutExpired, OSError):
            raise SubmissionError("Изолированный smoke не завершился вовремя") from None
        if result.returncode != 0 or SUCCESS not in result.stdout.splitlines():
            raise SubmissionError(
                "Изолированные импорты/--help не прошли: установите pinned requirements "
                "и исключите действия при импорте. Вывод дочернего кода скрыт."
            )
    return tuple(sorted(names))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", nargs="?", type=Path, default=ROOT / "artifacts/submission.zip")
    parser.add_argument('--runtime-python', type=Path,
                        help='Run the full flat batch gate using a clean external venv')
    parser.add_argument('--report', type=Path, help='JSON report for --runtime-python')
    args = parser.parse_args()
    if args.report and not args.runtime_python:
        parser.error('--report requires --runtime-python')
    if args.runtime_python:
        if __package__:
            from .submission_runtime import run_gate
        else:
            from submission_runtime import run_gate
        try:
            report = run_gate(args.archive, args.runtime_python)
        except (OSError, ValueError, csv.Error, subprocess.SubprocessError):
            report = {'task': 'D2-E1', 'passed': False,
                      'error': 'Clean runtime/flat batch gate failed; no platform submission made.',
                      'live_model_called': False, 'legal_quality_evaluated': False,
                      'platform_submission_made': False}
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report['passed'] else 1
    try:
        names = check_submission(args.archive)
    except (OSError, SubmissionError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"OK: {len(names)} корневых файлов; зависимости, секреты, импорты и --help проверены.")
    print("CSV, реальная модель и юридические ответы этим smoke не проверяются.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
