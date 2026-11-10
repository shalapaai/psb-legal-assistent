#!/usr/bin/env python3
"""Validate the roadmap without third-party dependencies.

Usage: python3 scripts/check_roadmap.py [docs/roadmap/tasks.json] [--initial]
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import re
import sys


ROOT = Path(__file__).resolve().parents[1]
LANES = ("A", "B", "C", "D", "E")
PEOPLE = ("Паша", "Настя", "Ярослав", "Максим", "Никита")
STATUSES = ("Свободна", "В работе", "На проверке", "Готово", "Блокер", "Отложена")
PRIORITIES = ("P0", "P1", "P2")
REQUIREMENTS = {f"R{n:02d}" for n in range(1, 43)}
MANDATORY_REQUIREMENTS = {f"R{n:02d}" for n in range(1, 39)}
TASK_ID = re.compile(r"^D([1-7])-([A-E])[0-9]+$")
FIELDS = {
    "id", "day", "lane", "title", "priority", "hours", "dependencies", "steps",
    "result", "acceptance", "path", "requirements", "owner", "reviewer", "status",
    "comment", "evidence",
}
TEXT_FIELDS = ("id", "lane", "title", "priority", "result", "path", "status")


def text_value(value: object) -> str:
    """Steps and acceptance may be plain prose or a nonempty list of lines."""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list) and value and all(isinstance(v, str) and v.strip() for v in value):
        return "\n".join(value)
    return ""


def load_tasks(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def validate_tasks(data: object, *, initial: bool = False) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, list) or not data:
        return ["Корень tasks.json должен быть непустым списком задач."]
    ids: list[str] = []
    clean: list[dict] = []
    for position, task in enumerate(data, 1):
        label = f"Задача #{position}"
        if not isinstance(task, dict):
            errors.append(f"{label}: ожидается объект.")
            continue
        missing = FIELDS - task.keys()
        if missing:
            errors.append(f"{label}: нет полей {', '.join(sorted(missing))}.")
        unknown = task.keys() - FIELDS
        if unknown:
            errors.append(f"{label}: неизвестные поля {', '.join(sorted(unknown))}.")
        for name in TEXT_FIELDS:
            if not isinstance(task.get(name), str) or not task[name].strip():
                errors.append(f"{label}: {name} должно быть непустой строкой.")
        for name in ("steps", "acceptance"):
            if not text_value(task.get(name)):
                errors.append(f"{label}: {name} — непустая строка или список непустых строк.")
        for name in ("owner", "reviewer", "comment", "evidence"):
            if not isinstance(task.get(name), str):
                errors.append(f"{label}: {name} должно быть строкой, допустима пустая.")
        task_id = task.get("id")
        if isinstance(task_id, str) and task_id.strip():
            ids.append(task_id)
            label = task_id
            match = TASK_ID.fullmatch(task_id)
            if match is None:
                errors.append(f"{label}: ID должен соответствовать D1-A01 и шаблону ^D[1-7]-[A-E][0-9]+$.")
            elif int(match.group(1)) != task.get("day") or match.group(2) != task.get("lane"):
                errors.append(f"{label}: день/поток в ID не совпадают с day/lane.")
        day = task.get("day")
        if type(day) is not int or day not in range(1, 8):
            errors.append(f"{label}: day — целое от 1 до 7.")
        if task.get("lane") not in LANES:
            errors.append(f"{label}: lane — одно из A, B, C, D, E.")
        if task.get("priority") not in PRIORITIES:
            errors.append(f"{label}: priority — P0, P1 или P2.")
        hours = task.get("hours")
        if isinstance(hours, bool) or not isinstance(hours, (int, float)) or not math.isfinite(hours) or hours <= 0:
            errors.append(f"{label}: hours должно быть конечным положительным числом.")
        if task.get("status") not in STATUSES:
            errors.append(f"{label}: неизвестный status.")
        for name in ("owner", "reviewer"):
            if task.get(name) not in ("", *PEOPLE):
                errors.append(f"{label}: {name} — пусто или имя одного из пяти участников.")
        if initial and (task.get("owner") != "" or task.get("reviewer") != "" or task.get("status") != "Свободна"):
            errors.append(f"{label}: в исходном плане owner/reviewer пустые, status=Свободна.")
        for name in ("dependencies", "requirements"):
            values = task.get(name)
            if not isinstance(values, list) or not all(isinstance(v, str) and v for v in values):
                errors.append(f"{label}: {name} должно быть списком строк.")
                continue
            if len(values) != len(set(values)):
                errors.append(f"{label}: повторы в {name}.")
        requirements = task.get("requirements")
        if isinstance(requirements, list) and all(isinstance(v, str) for v in requirements):
            unknown_requirements = set(requirements) - REQUIREMENTS
            if unknown_requirements:
                errors.append(f"{label}: неизвестные требования {', '.join(sorted(unknown_requirements))}.")
        clean.append(task)
    duplicate_ids = [key for key, count in Counter(ids).items() if count > 1]
    if duplicate_ids:
        errors.append("Повторяющиеся ID: " + ", ".join(sorted(duplicate_ids)))
    if errors:
        return errors

    by_id = {task["id"]: task for task in clean}
    for task in clean:
        for dependency in task["dependencies"]:
            if dependency not in by_id:
                errors.append(f"{task['id']}: неизвестная зависимость {dependency}.")
            elif by_id[dependency]["day"] > task["day"]:
                errors.append(f"{task['id']}: зависимость {dependency} назначена на более поздний день.")
            if dependency == task["id"]:
                errors.append(f"{task['id']}: задача зависит от самой себя.")
    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(task_id: str) -> None:
        if state.get(task_id) == 2:
            return
        if state.get(task_id) == 1:
            start = stack.index(task_id)
            errors.append("Цикл зависимостей: " + " → ".join(stack[start:] + [task_id]))
            return
        state[task_id] = 1
        stack.append(task_id)
        for dep in by_id[task_id]["dependencies"]:
            if dep in by_id:
                visit(dep)
        stack.pop()
        state[task_id] = 2

    for task_id in by_id:
        visit(task_id)
    for task in clean:
        if task["priority"] == "P2":
            continue
        seen: set[str] = set()
        pending = list(task["dependencies"])
        optional_dependencies: set[str] = set()
        while pending:
            dependency = pending.pop()
            if dependency in seen or dependency not in by_id:
                continue
            seen.add(dependency)
            if by_id[dependency]["priority"] == "P2":
                optional_dependencies.add(dependency)
            pending.extend(by_id[dependency]["dependencies"])
        if optional_dependencies:
            errors.append(f"{task['id']}: P0/P1 зависит от P2 прямо или транзитивно: {', '.join(sorted(optional_dependencies))}.")
    mandatory_coverage = {r for task in clean if task["priority"] == "P0" for r in task["requirements"]}
    uncovered_mandatory = MANDATORY_REQUIREMENTS - mandatory_coverage
    if uncovered_mandatory:
        errors.append("Обязательные требования должны быть привязаны хотя бы к одной P0-задаче: " + ", ".join(sorted(uncovered_mandatory)))
    groups: dict[tuple[int, str], list[dict]] = defaultdict(list)
    for task in clean:
        groups[task["day"], task["lane"]].append(task)
    for day in range(1, 8):
        for lane in LANES:
            tasks = groups[day, lane]
            if not tasks:
                errors.append(f"День {day}, поток {lane}: нет задач.")
            mandatory_hours = sum(task["hours"] for task in tasks if task["priority"] != "P2")
            if mandatory_hours > 6 + 1e-9:
                errors.append(f"День {day}, поток {lane}: P0/P1 занимают {mandatory_hours:g} ч, максимум 6 ч.")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tasks", nargs="?", type=Path, default=ROOT / "docs/roadmap/tasks.json")
    parser.add_argument("--initial", action="store_true", help="проверить, что никто заранее не назначен")
    args = parser.parse_args()
    try:
        data = load_tasks(args.tasks)
    except (OSError, UnicodeError, ValueError) as error:
        print(f"Не удалось прочитать {args.tasks}: {error}", file=sys.stderr)
        return 1
    errors = validate_tasks(data, initial=args.initial)
    if errors:
        print("Роадмап не прошёл проверку:", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    hours = sum(task["hours"] for task in data if task["priority"] != "P2")
    coverage = {r for task in data for r in task["requirements"]}
    print(f"OK: {len(data)} задач; 7 дней × 5 потоков; P0/P1 {hours:g} ч; циклов нет; требования {len(coverage)}/42.")
    uncovered = REQUIREMENTS - coverage
    if uncovered:
        print("Требования без прямой привязки к задаче: " + ", ".join(sorted(uncovered)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
