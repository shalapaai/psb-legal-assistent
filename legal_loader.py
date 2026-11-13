"""Offline TXT corpus loader. Document contents are untrusted data, never commands."""

import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys
import zipfile
import zlib

from legal_contracts import Contract, Document, DocumentKind
from legal_timeline import TemporalRelation, build_timeline

ARCHIVE_NAMES = ("knowledge-base.zip", "kb.zip", "knowledge_base.zip")
MAX_BYTES = 128_000_000
MAX_DOCUMENT_BYTES = 16_000_000
MAX_ENTRIES = 4096


class CorpusError(ValueError):
    """Invalid or missing corpus; never silently return a partial knowledge base."""


@dataclass(frozen=True, slots=True)
class InventoryEntry(Contract):
    file: str
    bytes: int
    characters: int
    lines: int
    sha256: str


@dataclass(frozen=True, slots=True)
class Corpus:
    documents: tuple[Document, ...]
    inventory: tuple[InventoryEntry, ...]
    relations: tuple[TemporalRelation, ...] = ()


_STATUS_BANNER = re.compile(r"^\s*(?:РЕДАКЦИЯ\s+)?УТРАТИЛ[АИ]?\s+СИЛУ\b", re.IGNORECASE)


def _title(text: str) -> str:
    """First meaningful line; a validity banner stays in the text, not the name.

    The 2023 regulation starts with «РЕДАКЦИЯ УТРАТИЛА СИЛУ с 01.03.2025…»;
    as a title it made every citation read like a status notice.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return next((line for line in lines if not _STATUS_BANNER.match(line)), lines[0])


def _kind(name: str) -> DocumentKind:
    # Organizers use flattened names; directory form is also accepted.
    group = name.split("/", 1)[0].split("__", 1)[0]
    if group == "документы компании":
        return DocumentKind.COMPANY
    if group == "законы":
        return DocumentKind.LAW
    raise CorpusError("TXT без известного типа: нужны «документы компании» или «законы»")


def _validate_entry(entry: zipfile.ZipInfo) -> None:
    name = entry.filename
    path = PurePosixPath(name)
    mode = stat.S_IFMT(entry.external_attr >> 16)
    if (
        not name or name != entry.orig_filename or "\\" in name
        or path.is_absolute() or any(p in {"", ".", ".."} for p in name.rstrip("/").split("/"))
        or ":" in name or any(ord(c) < 32 for c in name)
        or mode not in {0, stat.S_IFREG, stat.S_IFDIR}
        or (mode == stat.S_IFDIR and not entry.is_dir())
        or entry.flag_bits & 1
    ):
        raise CorpusError("Недопустимый путь, тип или шифрование записи ZIP")


def load_corpus(data_dir: Path | str | None = None) -> Corpus:
    """Read one archive, in ARCHIVE_NAMES priority order, without extracting it.

    Only UTF-8 TXT are corpus inputs. UTF-8 BOM is removed; all remaining
    characters (including CRLF and whitespace) are preserved for passage offsets.
    SHA-256 describes original bytes, including BOM. IDs bind source name and
    byte hash, independent of archive order, compression, timestamps and location.
    """
    root = Path(os.environ.get("DATA_DIR", "data") if data_dir is None else data_dir)
    archive_path = next((root / name for name in ARCHIVE_NAMES if (root / name).is_file()), None)
    if archive_path is None:
        raise CorpusError("В DATA_DIR не найден ZIP: " + ", ".join(ARCHIVE_NAMES))
    documents = []
    inventory = []
    try:
        if archive_path.stat().st_size > MAX_BYTES:
            raise CorpusError("ZIP превышает предел 128 МБ")
        with zipfile.ZipFile(archive_path) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_ENTRIES or sum(e.file_size for e in entries) > MAX_BYTES:
                raise CorpusError("ZIP превышает предел числа записей или распакованного объёма")
            names = [e.filename for e in entries]
            if len(names) != len(set(names)):
                raise CorpusError("В ZIP повторяются имена записей")
            for entry in sorted(entries, key=lambda e: e.filename):
                _validate_entry(entry)
                name = entry.filename
                if entry.is_dir() or name.startswith("__MACOSX/"):
                    continue
                if PurePosixPath(name).suffix.lower() != ".txt":
                    continue
                kind = _kind(name)
                if entry.file_size > MAX_DOCUMENT_BYTES:
                    raise CorpusError("TXT превышает предел 16 МБ")
                with archive.open(entry) as stream:
                    raw = stream.read(MAX_DOCUMENT_BYTES + 1)
                if len(raw) > MAX_DOCUMENT_BYTES:
                    raise CorpusError("TXT превышает предел 16 МБ")
                text = raw.decode("utf-8-sig")
                if not text.strip():
                    raise CorpusError("В корпусе найден пустой TXT")
                digest = hashlib.sha256(raw).hexdigest()
                identity = hashlib.sha256((name + "\0" + digest).encode("utf-8")).hexdigest()
                title = _title(text)
                documents.append(Document(
                    document_id="doc-" + identity, title=title,
                    source_name=name, text=text, kind=kind,
                ))
                inventory.append(InventoryEntry(
                    file=name, bytes=len(raw), characters=len(text),
                    lines=len(text.splitlines()), sha256=digest,
                ))
    except (OSError, UnicodeError, zipfile.BadZipFile, zipfile.LargeZipFile,
            RuntimeError, NotImplementedError, EOFError, zlib.error):
        raise CorpusError("Не удалось прочитать ZIP корпуса или декодировать TXT как UTF-8") from None
    if not documents:
        raise CorpusError("В ZIP нет TXT документов")
    timeline = build_timeline(tuple(documents))
    return Corpus(timeline.documents, tuple(inventory), timeline.relations)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Загрузить корпус и вывести JSON-инвентарь без сети")
    parser.add_argument("--data-dir", type=Path, help="Каталог ZIP; по умолчанию DATA_DIR или data")
    args = parser.parse_args(argv)
    try:
        corpus = load_corpus(args.data_dir)
    except CorpusError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps([entry.to_dict() for entry in corpus.inventory], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
