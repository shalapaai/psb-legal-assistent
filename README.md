# ПСБ — юридический ассистент

Каркас юридического ассистента для хакатона ПСБ. Batch и веб используют общее
Python-ядро и одинаковые контракты. Готовы каркас D1-A1 и конфигурация/клиент
прокси D1-A2, технический ZIP и минимальный CI D1-A3. D2-A1 соединяет
чтение CSV, BM25-поиск и общий движок с проверкой оснований. Загрузчик D1-B1 читает локальную
базу знаний и формирует инвентарь без сети. D1-C1 закрепляет семь состояний
ответа и контракты доказательств v0.2. D1-C2 добавляет генерацию по явно
отобранным фрагментам и общий текстовый вывод с основаниями.

- [Рабочий роадмап в Google Sheets](https://docs.google.com/spreadsheets/d/1jpcl0w6a4dLSQ-rPlrrleXUgRF2XWfM5rzUPUCRFQa8/edit?gid=0) — задачи, исполнители, статусы и зависимости. Локальная копия в проекте не ведётся.
- [Архитектура и зоны кода](docs/architecture.md).
- [Единые контракты v0.2 и состояния ответа](docs/contracts.md).
- [Генерация по контексту и вывод ответа](docs/generation.md).
- [Проверка черновиков и оснований](docs/validation.md).
- [Смысловые границы юридических выводов D3-C1](docs/legal-boundaries.md).
- [Настройки, прокси и ограничения доступа](docs/proxy.md).
- [Проверка доступа к API и внешние блокеры D3-A1](docs/api-connection.md).
- [Технический отчёт batch: время, вызовы, usage и версии D3-A3](docs/observability.md).
- [Эксперимент embeddings и сохранение BM25 D3-B2](docs/embeddings.md).
- [Сравнение гибридного поиска и выбор BM25 D3-B3](docs/decisions/search.md).
- [Ответы для сабмита: путь prose и почему скор был 0.125](docs/prose-answers.md).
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
Полный путь проверен с подменным API; живой прокси и лимит всего batch ещё не проверены.
D2-A2 добавляет HTTP API и запуск собранного чата через `docker compose up --build`.
Адрес: http://127.0.0.1:8000/. [Настройка и API](web/api/README.md).
Для автономной работы на фикстурах доступны [команды frontend](frontend/README.md).
