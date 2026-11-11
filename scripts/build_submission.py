"""Build a deterministic flat technical submission ZIP from an explicit inventory."""

import argparse
from pathlib import Path
import os
import stat
import sys
import tempfile
import zipfile

if __package__:
    from .submission_rules import MAX_BYTES, ROOT, SUBMISSION_FILES, SubmissionError, validate_files
else:
    from submission_rules import MAX_BYTES, ROOT, SUBMISSION_FILES, SubmissionError, validate_files


def build_submission(source_root: Path, output: Path) -> Path:
    if output.suffix.lower() != ".zip":
        raise SubmissionError("Выходной файл должен иметь расширение .zip")
    files = {}
    for name in SUBMISSION_FILES:
        path = source_root / name
        if path.is_symlink() or not path.is_file():
            raise SubmissionError(f"Отсутствует обычный корневой файл {name}")
        if path.stat().st_size > MAX_BYTES:
            raise SubmissionError(f"{name}: превышен предел размера")
        files[name] = path.read_bytes()
    validate_files(files)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".tmp", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for name in sorted(files):
                info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = (stat.S_IFREG | 0o644) << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(info, files[name], compresslevel=9)
        if temporary.stat().st_size > MAX_BYTES:
            raise SubmissionError("ZIP превышает предел 128 МБ")
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/submission.zip")
    args = parser.parse_args()
    try:
        path = build_submission(args.source_root, args.output)
    except SubmissionError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, zipfile.BadZipFile):
        # No raw source, requirements line or provider secret in diagnostics.
        print("Не удалось собрать ZIP. Проверьте список файлов, зависимости и отсутствие секретов.", file=sys.stderr)
        return 1
    print(f"Создан {path}: {len(SUBMISSION_FILES)} корневых файлов, {path.stat().st_size} байт")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
