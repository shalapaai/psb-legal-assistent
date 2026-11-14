"""Shared packaging policy; this tool is never included in the submission."""

import ast
from collections.abc import Mapping
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
ALLOWED_REQUIREMENTS = ROOT / "docs/materials/allowed-requirements.txt"
MAX_BYTES = 128_000_000
# Explicit inventory: adding a new runtime module requires a reviewed edit here.
SUBMISSION_FILES = (
    "solution.py", "legal_contracts.py", "legal_engine.py", "legal_observability.py", "legal_embeddings.py",
    "legal_config.py", "legal_client.py", "legal_loader.py", "legal_chunks.py", "legal_cache.py",
    "legal_search.py", "legal_generation.py", "legal_render.py", "legal_prose.py",
    "legal_validate.py", "legal_critic.py", "legal_batch.py", "legal_entities.py", "legal_timeline.py", "legal_retrieval.py", "legal_history.py", "legal_policy.py", "legal_rerank.py",
    "requirements.txt",
)
IMPORT_NAMES = {
    "python-multipart": {"multipart", "python_multipart"},
    "python-dotenv": {"dotenv"}, "faiss-cpu": {"faiss"},
    "scikit-learn": {"sklearn"}, "python-docx": {"docx"},
    "beautifulsoup4": {"bs4"}, "pyyaml": {"yaml"},
}
FORBIDDEN_IMPORTS = {"app", "web", "frontend", "fastapi", "sqlalchemy", "redis"}
SENSITIVE_NAME = re.compile(
    r"(?:^|_)(?:api_?key|password|secret|access_token|auth_token|authorization)(?:$|_)", re.I
)
SECRET_PATTERN = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|"
    r"github_pat_[A-Za-z0-9_]{20,}|-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----)"
)


class SubmissionError(ValueError):
    pass


def requirements(text: str, allowed_path: Path = ALLOWED_REQUIREMENTS) -> dict[str, str]:
    allowed = {
        line.strip() for line in allowed_path.read_text(encoding="utf-8-sig").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    pins = {}
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line not in allowed or not re.fullmatch(r"[A-Za-z0-9_.-]+==[A-Za-z0-9.!+_-]+", line):
            raise SubmissionError(f"requirements.txt:{number}: нужна разрешённая точная версия")
        name, version = line.split("==")
        name = re.sub(r"[-_.]+", "-", name).lower()
        if name in pins:
            raise SubmissionError(f"requirements.txt:{number}: зависимость повторяется")
        pins[name] = version
    return pins


def _target_name(target: ast.AST) -> str:
    if isinstance(target, ast.Name):
        return target.id
    if isinstance(target, ast.Attribute):
        return target.attr
    if isinstance(target, ast.Subscript) and isinstance(target.slice, ast.Constant):
        return str(target.slice.value)
    return ""


def _credential_literal(name: str, value: ast.AST | None) -> bool:
    return bool(
        SENSITIVE_NAME.search(name)
        and isinstance(value, ast.Constant)
        and isinstance(value.value, str)
        and value.value
    )


def validate_files(files: Mapping[str, bytes]) -> dict[str, str]:
    if set(files) != set(SUBMISSION_FILES):
        raise SubmissionError("Архив должен содержать только явный список корневых runtime-файлов")
    if sum(map(len, files.values())) > MAX_BYTES:
        raise SubmissionError("Распакованное содержимое превышает безопасный предел 128 МБ")
    try:
        text = {name: raw.decode("utf-8-sig") for name, raw in files.items()}
    except UnicodeError:
        raise SubmissionError("Файлы сабмита должны быть текстом UTF-8") from None
    pins = requirements(text["requirements.txt"])
    declared = set()
    for name in pins:
        declared.update(IMPORT_NAMES.get(name, {name.replace("-", "_")}))
    local = {Path(name).stem for name in SUBMISSION_FILES if name.endswith(".py")}
    allowed_imports = sys.stdlib_module_names | local | declared
    for name, source in text.items():
        if SECRET_PATTERN.search(source):
            raise SubmissionError(f"{name}: обнаружен шаблон секрета; значение не выводится")
        if not name.endswith(".py"):
            continue
        try:
            tree = ast.parse(source, filename=name)
        except (SyntaxError, ValueError, RecursionError):
            raise SubmissionError(f"{name}: исходный код не прошёл синтаксическую проверку") from None
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    raise SubmissionError(f"{name}:{node.lineno}: относительные пакетные импорты запрещены")
                imports = [node.module or ""]
            else:
                imports = []
            for module in imports:
                root = module.split(".")[0]
                if root in FORBIDDEN_IMPORTS or root not in allowed_imports:
                    raise SubmissionError(f"{name}:{node.lineno}: импорт вне плоского ядра/зависимостей")
                if root in local and "." in module:
                    raise SubmissionError(f"{name}:{node.lineno}: локальный модуль должен быть корневым файлом")
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if any(_credential_literal(_target_name(target), node.value) for target in targets):
                    raise SubmissionError(f"{name}:{node.lineno}: строковый секрет в исходном коде")
            if isinstance(node, ast.keyword) and _credential_literal(node.arg or "", node.value):
                raise SubmissionError(f"{name}:{node.lineno}: строковый секрет в аргументе")
            if isinstance(node, ast.arguments):
                args = node.posonlyargs + node.args
                pairs = list(zip(args[len(args) - len(node.defaults):], node.defaults))
                pairs += list(zip(node.kwonlyargs, node.kw_defaults))
                if any(_credential_literal(arg.arg, default) for arg, default in pairs):
                    raise SubmissionError(f"{name}: строковый секрет в значении по умолчанию")
            if isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values):
                    if (
                        isinstance(key, ast.Constant) and isinstance(key.value, str)
                        and _credential_literal(key.value, value)
                    ):
                        raise SubmissionError(f"{name}:{node.lineno}: строковый секрет в словаре")
    return pins
