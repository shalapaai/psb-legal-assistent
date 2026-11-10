#!/usr/bin/env python3
"""Export tasks to Markdown, BOM CSV and a single-sheet Excel workbook.

CSV/Markdown use stdlib. Excel additionally needs xlsxwriter in the local environment;
this is a planning utility, not a dependency of the PSB competition submission.
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path
import sys
import textwrap

from check_roadmap import LANES, PEOPLE, ROOT, STATUSES, load_tasks, text_value, validate_tasks


HEADERS = [
    "День", "Поток", "ID", "Задача", "Приоритет", "Часы", "Кто взял", "Статус",
    "Зависимости", "Можно брать", "Что сделать", "Результат", "Как принять",
    "Где работать", "Требования", "Кто проверяет", "Комментарий", "Доказательство / PR",
]
LANE_TITLES = {
    "A": "Выпуск и интеграция", "B": "Документы и поиск", "C": "Ответ и достоверность",
    "D": "Интерфейс", "E": "Качество и защита",
}
def available(task: dict, by_id: dict[str, dict]) -> str:
    if task["status"] != "Свободна":
        return "—"
    return "Да" if all(by_id[dep]["status"] == "Готово" for dep in task["dependencies"]) else "Нет"


def row_values(task: dict, by_id: dict[str, dict]) -> list:
    return [
        task["day"], task["lane"], task["id"], task["title"], task["priority"], task["hours"],
        task["owner"], task["status"], ", ".join(task["dependencies"]), available(task, by_id),
        text_value(task["steps"]), task["result"], text_value(task["acceptance"]), task["path"],
        ", ".join(task["requirements"]), task["reviewer"], task["comment"], task["evidence"],
    ]


def markdown_text(value: object) -> str:
    return str(value).replace("\r\n", "\n").strip()


def export_text(tasks: list[dict], out_dir: Path) -> None:
    by_id = {task["id"]: task for task in tasks}
    with (out_dir / "tasks.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream, delimiter=";")
        writer.writerow(HEADERS)
        for task in tasks:
            # Prevent spreadsheet software from executing prose beginning with =,+,-,@.
            values = row_values(task, by_id)
            writer.writerow(["'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v for v in values])
    lines = [
        "# Задачи ПСБ на 7 дней", "",
        "Источник: `tasks.json`. Этот файл и CSV автоматически создаются `scripts/export_roadmap.py`.", "",
        "Задачи участники выбирают сами. Готовность ниже рассчитана по текущим статусам JSON; в Excel она пересчитывается формулами.", "",
    ]
    for day in range(1, 8):
        lines += [f"## День {day}", ""]
        for lane in LANES:
            selected = [t for t in tasks if t["day"] == day and t["lane"] == lane]
            lines += [f"### {lane} — {LANE_TITLES[lane]}", ""]
            for task in selected:
                lines += [
                    f"#### {task['id']} · {task['title']}", "",
                    f"**{task['priority']} · {task['hours']:g} ч · {task['status']} · можно брать: {available(task, by_id)}**", "",
                    f"Зависимости: {', '.join(task['dependencies']) or 'нет'}. Исполнитель: {task['owner'] or 'выбирается командой'}. Проверяет: {task['reviewer'] or 'выбирается при взятии' }.", "",
                    "Что сделать:", "", markdown_text(text_value(task["steps"])), "",
                    "Результат: " + markdown_text(task["result"]), "",
                    "Приёмка: " + markdown_text(text_value(task["acceptance"])), "",
                    "Где работать: " + markdown_text(task["path"]), "",
                    "Требования: " + (", ".join(task["requirements"]) or "организация работы"), "",
                ]
                if task["comment"]:
                    lines += ["Комментарий: " + markdown_text(task["comment"]), ""]
                if task["evidence"]:
                    lines += ["Доказательство / PR: " + markdown_text(task["evidence"]), ""]
    (out_dir / "tasks.md").write_text("\n".join(lines), encoding="utf-8")


def export_excel(tasks: list[dict], out_dir: Path) -> Path:
    try:
        import xlsxwriter
    except ImportError as error:
        raise RuntimeError("Для XLSX нужен локальный xlsxwriter; CSV/Markdown можно создать с --skip-xlsx") from error

    path = out_dir / "ПСБ-роадмап-7-дней.xlsx"
    workbook = xlsxwriter.Workbook(path, {"strings_to_formulas": False, "strings_to_urls": False})
    workbook.set_properties({"title": "ПСБ — юридический ассистент: 7 дней", "subject": "Самостоятельный выбор задач для команды из пяти участников", "author": "Команда ПСБ", "comments": "Создано из docs/roadmap/tasks.json"})
    workbook.set_calc_mode("auto")
    navy, orange, pale, gray = "#172B4D", "#F36F21", "#EFF4FA", "#637187"
    title = workbook.add_format({"bold": True, "font_size": 20, "font_color": navy, "valign": "vcenter"})
    subtitle = workbook.add_format({"font_color": gray, "text_wrap": True, "valign": "top"})
    head = workbook.add_format({"bold": True, "bg_color": navy, "font_color": "white", "text_wrap": True, "valign": "vcenter", "border": 0})
    body = workbook.add_format({"text_wrap": True, "valign": "top", "font_size": 10})
    edit = workbook.add_format({"text_wrap": True, "valign": "top", "bg_color": "#FFF5DE", "font_size": 10})
    number = workbook.add_format({"num_format": "0.0#", "valign": "top", "font_size": 10})
    section = workbook.add_format({"bold": True, "font_color": navy, "bg_color": pale, "text_wrap": True, "valign": "top"})
    green = workbook.add_format({"bg_color": "#DDF2E2", "font_color": "#176738", "text_wrap": True, "valign": "top"})
    yellow = workbook.add_format({"bg_color": "#FFF0C2", "font_color": "#7E5C00", "text_wrap": True, "valign": "top"})
    red = workbook.add_format({"bg_color": "#FDE1DF", "font_color": "#9A2424", "text_wrap": True, "valign": "top"})
    blue = workbook.add_format({"bg_color": "#DCEBFF", "font_color": "#184D8D", "text_wrap": True, "valign": "top"})
    muted = workbook.add_format({"bg_color": "#EDF0F4", "font_color": gray, "text_wrap": True, "valign": "top"})

    def sheet(name: str, heading: str, description: str, columns: int = 6):
        page = workbook.add_worksheet(name)
        page.hide_gridlines(2)
        page.set_zoom(85)
        page.merge_range(0, 0, 0, columns - 1, heading, title)
        page.set_row(0, 36)
        page.merge_range(1, 0, 1, columns - 1, description, subtitle)
        page.set_row(1, 42)
        page.freeze_panes(4, 0)
        page.set_landscape()
        page.fit_to_pages(1, 0)
        page.set_paper(9)
        page.repeat_rows(0, 3)
        page.set_footer("&LПСБ · 7 дней&RСтраница &P из &N")
        return page

    def table(page, headers: list[str], rows: list[list], widths: list[float], row_height: int = 70):
        for col, width in enumerate(widths):
            page.set_column(col, col, width, body)
        page.write_row(3, 0, headers, head)
        page.set_row(3, 32)
        for row, values in enumerate(rows, 4):
            page.set_row(row, row_height)
            page.write_row(row, 0, values, body)
        if rows:
            page.autofilter(3, 0, len(rows) + 3, len(headers) - 1)

    by_id = {task["id"]: task for task in tasks}
    main = sheet("Роадмап", "ПСБ · роадмап на 7 дней", "Выберите «Можно брать = Да», укажите себя и поставьте «В работе». Тёплым фоном выделены поля для заполнения. Зависимости и сводка пересчитываются автоматически.", len(HEADERS))
    widths = [8, 9, 13, 45, 12, 9, 17, 19, 24, 16, 67, 46, 67, 38, 26, 19, 40, 42]
    table(main, HEADERS, [row_values(t, by_id) for t in tasks], widths, 116)
    main.freeze_panes(4, 4)
    main.set_tab_color(orange)
    first, last = 4, len(tasks) + 3
    dependency_ids = f"$C${first + 1}:$C${last + 1}"
    dependency_statuses = f"$H${first + 1}:$H${last + 1}"
    own_status = "INDEX($H:$H,ROW())"
    id_range = dependency_ids
    hour_range = f"$F${first + 1}:$F${last + 1}"
    priority_range = f"$E${first + 1}:$E${last + 1}"
    ready_range = f"$J${first + 1}:$J${last + 1}"
    planned_hours = sum(t["hours"] for t in tasks if t["priority"] != "P2")
    done_count = sum(t["status"] == "Готово" for t in tasks)
    ready_count = sum(available(t, by_id) == "Да" for t in tasks)
    planned_sum = f'SUMIF({priority_range},"P0",{hour_range})+SUMIF({priority_range},"P1",{hour_range})'
    summaries = [
        (0, 2, f'="Задач: "&COUNTA({id_range})', f"Задач: {len(tasks)}"),
        (3, 5, f'="План P0/P1: "&({planned_sum})&" ч"', f"План P0/P1: {planned_hours:g} ч"),
        (6, 8, f'="Готово: "&COUNTIF({dependency_statuses},"Готово")', f"Готово: {done_count}"),
        (9, 11, f'="Можно брать: "&COUNTIF({ready_range},"Да")', f"Можно брать: {ready_count}"),
        (12, 14, f'="Резерв модели: "&(210-({planned_sum}))&" ч"', f"Резерв модели: {210-planned_hours:g} ч"),
    ]
    for start, end, formula, cached in summaries:
        main.merge_range(2, start, 2, end, "", section)
        main.write_formula(2, start, formula, section, cached)
    main.merge_range(2, 15, 2, 17, "Модель ёмкости: 5 × 7 × 6 = 210 ч", section)
    main.set_row(2, 26)
    main.write_comment("P3", "Расчётная гипотеза: пять участников, семь дней, шесть полезных часов в день. Фактическая доступность команды неизвестна; резерв — после задач P0/P1.")
    main.write_comment("B4", "\n".join(f"{lane} — {name}" for lane, name in LANE_TITLES.items()))
    main.write_comment("E4", "P0 — обязательный объём; P1 — целевые улучшения; P2 — необязательные идеи при запасе времени.")
    for row, task in enumerate(tasks, first):
        values = row_values(task, by_id)
        lines = max(sum(max(1, len(textwrap.wrap(part, max(4, int(width) - 3)))) for part in str(value).split("\n")) for value, width in zip(values, widths))
        main.set_row(row, min(409, max(76, lines * 13 + 12)))
        for col in (6, 7, 15, 16, 17):
            main.write(row, col, values[col], edit)
        main.write_number(row, 5, task["hours"], number)
        if task["dependencies"]:
            checks = ",".join(f'COUNTIFS({dependency_ids},"{dep}",{dependency_statuses},"Готово")=1' for dep in task["dependencies"])
            formula = f'=IF({own_status}<>"Свободна","—",IF(AND({checks}),"Да","Нет"))'
        else:
            formula = f'=IF({own_status}="Свободна","Да","—")'
        main.write_formula(row, 9, formula, body, available(task, by_id))
    for col in (6, 15):
        main.data_validation(first, col, last, col, {"validate": "list", "source": list(PEOPLE), "ignore_blank": True, "input_title": "Участник команды", "input_message": "Выберите участника; назначение делает сама команда.", "error_title": "Выберите имя из списка", "error_message": "Паша, Настя, Ярослав, Максим или Никита", "error_type": "stop"})
    main.data_validation(first, 7, last, 7, {"validate": "list", "source": list(STATUSES), "error_type": "stop", "error_message": "Выберите статус из списка."})
    for value, fmt in (("P0", red), ("P1", yellow), ("P2", muted)):
        main.conditional_format(first, 4, last, 4, {"type": "cell", "criteria": "equal to", "value": f'"{value}"', "format": fmt})
    for value, fmt in (("Свободна", muted), ("В работе", blue), ("На проверке", yellow), ("Готово", green), ("Блокер", red), ("Отложена", muted)):
        main.conditional_format(first, 7, last, 7, {"type": "cell", "criteria": "equal to", "value": f'"{value}"', "format": fmt})
    for value, fmt in (("Да", green), ("Нет", yellow), ("—", muted)):
        main.conditional_format(first, 9, last, 9, {"type": "cell", "criteria": "equal to", "value": f'"{value}"', "format": fmt})

    workbook.close()
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks", type=Path, default=ROOT / "docs/roadmap/tasks.json")
    parser.add_argument("--out-dir", type=Path, default=ROOT / "docs/roadmap")
    parser.add_argument("--skip-xlsx", action="store_true", help="создать только CSV и Markdown, без сторонних библиотек")
    args = parser.parse_args()
    try:
        tasks = load_tasks(args.tasks)
        errors = validate_tasks(tasks)
        if errors:
            raise ValueError("; ".join(errors))
        args.out_dir.mkdir(parents=True, exist_ok=True)
        export_text(tasks, args.out_dir)
        if not args.skip_xlsx:
            export_excel(tasks, args.out_dir)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Экспорт не завершён: {error}", file=sys.stderr)
        return 1
    print(f"Создано в {args.out_dir}: tasks.md, tasks.csv" + ("" if args.skip_xlsx else ", ПСБ-роадмап-7-дней.xlsx"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
