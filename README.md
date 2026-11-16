# ПСБ — юридический ассистент

Юридический ассистент для хакатона ПСБ с общими Python-модулями загрузки базы,
BM25-поиска и работы с источниками. Конкурсный batch по умолчанию формирует
короткие ответы через `ProseEngine`. Веб вызывает тот же `ProseEngine`, а
`legal_citations.py` связывает ссылки ответа «(п. 3.1 …)», «(ст. 70 ТК РФ)» с
фрагментами базы для просмотрщика оснований. База загружается локально:
21 TXT — 8 документов компании и 13 законодательных выдержек.

- [Рабочий роадмап в Google Sheets](https://docs.google.com/spreadsheets/d/1jpcl0w6a4dLSQ-rPlrrleXUgRF2XWfM5rzUPUCRFQa8/edit?gid=0) — задачи, исполнители, статусы и зависимости. Локальная копия в проекте не ведётся.
- [Архитектура и зоны кода](docs/architecture.md).
- [Корпус, редакции, путь источника в viewer и ограничения поиска](docs/data.md).
- [Единые контракты v0.2 и состояния ответа](docs/contracts.md).
- [Генерация по контексту и вывод ответа](docs/generation.md).
- [Проверка черновиков и оснований](docs/validation.md).
- [Смысловые границы юридических выводов D3-C1](docs/legal-boundaries.md).
- [Настройки, прокси и ограничения доступа](docs/proxy.md).
- [Проверка доступа к API и внешние блокеры D3-A1](docs/api-connection.md).
- [Технический отчёт batch: время, вызовы, usage и версии D3-A3](docs/observability.md).
- [Эксперимент embeddings и сохранение BM25 D3-B2](docs/embeddings.md).
- [Сравнение гибридного поиска и выбор BM25 D3-B3](docs/decisions/search.md).
- [Ответы для сабмита: текущий путь prose и форма ответа](docs/prose-answers.md).
- [Запуск batch и формат CSV](docs/batch.md).
- [Сборка ZIP и CI](docs/submission.md).
- [BM25-поиск и оценка baseline](docs/search.md).
- [Разбиение документов](docs/chunks.md).
- [Загрузчик корпуса и проверка инвентаря](docs/corpus.md).
- [Загрузка источников и точная подсветка](docs/source-api.md).
- [API-клиент чата и контрактные проверки](docs/chat-api.md).
- [Уточнения, частичный ответ и история диалога](docs/dialogue.md).
- [Дата и применимость источника](docs/source-applicability.md).
- [Телефон, клавиатура и длинные документы](docs/ui-checklist.md).
- [Как запустить интерфейс и попробовать поиск](docs/local-preview.md).
- [Юридические проверки: 18 demo и 36 новых кейсов](eval/README.md).
- [Приёмка R01–R42 и журнал сабмитов](docs/acceptance-checklist.md).
- [Риски и открытые вопросы](docs/open-questions.md).
- [Быстрый прогон без сети и ключей](docs/local-check.md).
- [Как запускать проверки](docs/development.md).
- [Как брать задачи и делать PR](docs/contributing.md).
- [Макеты и состояния интерфейса](docs/ux.md).
- [Словарь](docs/glossary.md) — понятия простыми словами.
- [Исходные материалы и происхождение файлов](docs/materials/README.md).
- [Требования](docs/research/requirements-matrix.md), [аудит корпуса](docs/research/corpus-audit.md).
- Аудит Альфы: [backend](docs/research/alpha-backend-audit.md), [frontend](docs/research/alpha-frontend-audit.md), [проверки и качество](docs/research/alpha-quality-audit.md).

## Локальная проверка

Нужен Python 3.12 или новее. Для клиента используется разрешённый `httpx==0.28.1`.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python solution.py --help
```

Технический архив:

```bash
.venv/bin/python scripts/build_submission.py
.venv/bin/python scripts/check_submission.py artifacts/submission.zip
```

Для lint/CI установите requirements-dev.txt. ZIP содержит только корневое
ядро и runtime requirements; данные, ключи и dev-инструменты исключены.

Настройки — в [.env.example](.env.example); приложение само `.env` не загружает.
Ключи и модель передаются через окружение. Тестам реальный ключ не нужен.

Запуск `.venv/bin/python solution.py` читает вопросы и базу из DATA_DIR (или data),
создаёт submission.csv в рабочем каталоге. Для непустого набора нужен прокси из env.
Режимы и границы измерений указаны в [описании корпуса](docs/data.md) и
[записи кандидата выпуска](docs/rc-d5-a3.md). Веб API и собранный чат запускаются
через `docker compose up --build`.
Адрес: http://127.0.0.1:8000/. [Настройка и API](web/api/README.md).
Для автономной работы на фикстурах доступны [команды frontend](frontend/README.md).
