# ПСБ — юридический ассистент

Каркас юридического ассистента для хакатона ПСБ. Batch и веб используют общее
Python-ядро и одинаковые контракты. Выполнена D1-A1: структура, типы данных,
границы компонентов и правила работы команды. Поиск и генерация подключаются
следующими задачами.

- [Рабочий роадмап в Google Sheets](https://docs.google.com/spreadsheets/d/1jpcl0w6a4dLSQ-rPlrrleXUgRF2XWfM5rzUPUCRFQa8/edit?gid=0) — задачи, исполнители, статусы и зависимости. Локальная копия в проекте не ведётся.
- [Архитектура и зоны кода](docs/architecture.md).
- [Единые контракты v0.1](docs/contracts.md).
- [Как запускать проверки](docs/development.md).
- [Как брать задачи и делать PR](docs/contributing.md).
- [Макеты и состояния интерфейса](docs/ux.md).
- [Словарь](docs/glossary.md) — понятия простыми словами.
- [Исходные материалы и происхождение файлов](docs/materials/README.md).
- [Требования](docs/research/requirements-matrix.md), [аудит корпуса](docs/research/corpus-audit.md).
- Аудит Альфы: [backend](docs/research/alpha-backend-audit.md), [frontend](docs/research/alpha-frontend-audit.md), [проверки и качество](docs/research/alpha-quality-audit.md).

## Локальная проверка

Нужен Python 3.12 или новее. Для D1-A1 сторонние зависимости не требуются.

```bash
python3 -m unittest discover -s tests -v
python3 solution.py --help
```

Обычный запуск `python3 solution.py` пока завершается кодом 2 с объяснением:
batch-обработка ещё не подключена. Это каркас, а не готовый конкурсный сабмит.
HTTP-сервера и собранного frontend пока нет.ъ
