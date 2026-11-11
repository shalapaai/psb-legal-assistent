# Разработка и проверки

Нужен Python 3.12+, рекомендуемая версия указана в `.python-version`.
Общие типы и каркас используют стандартную библиотеку. Клиент D1-A2 требует
`httpx==0.28.1` из разрешённого набора зависимостей.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python solution.py --help
```

Проверки D1-A3:

```bash
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m ruff check .
.venv/bin/python scripts/build_submission.py
.venv/bin/python scripts/check_submission.py artifacts/submission.zip
```

Технический gate и состав пакета описаны в [submission.md](submission.md).
Ruff — dev-зависимость, его нет в ZIP и requirements платформы.

Загрузчик D1-B1 запускается отдельно без ключей и внешней инфраструктуры:

```bash
.venv/bin/python -m legal_loader --data-dir docs/materials
```

Формат результата и правила загрузки описаны в [corpus.md](corpus.md).

Пакеты устанавливает разработчик/платформа при подготовке среды, а не solution.py.
Новые прямые зависимости — только с фиксированными версиями из
`docs/materials/allowed-requirements.txt`.

Запуск solution.py читает questions.csv и ZIP базы из DATA_DIR, выполняет поиск
и вызывает общий движок, затем записывает submission.csv. Для непустого набора
нужны настройки прокси из окружения; подробности — [batch.md](batch.md).
React-интерфейс доступен на фикстурах или через HTTP API D2-A2.
`docker compose up --build` запускает собранный чат и API на 127.0.0.1:8000;
[настройка и запуск без Docker](../web/api/README.md).

## Окружение

`.env.example` документирует имена переменных; реальные ключи не коммитятся.
Settings.from_env() читает только окружение процесса, не `.env`.
Разработчик при необходимости заполняет локальный игнорируемый `.env` и явно
экспортирует его в оболочку, например в bash:

```bash
set -a
. ./.env
set +a
```

Это не требуется для тестов. Алиасы, ограничения, ошибки и неизвестные условия
доступа описаны в [proxy.md](proxy.md).

## Что проверяется

Контракты: общий JSON, неизменяемый контекст, точные offsets на кириллице,
связь цитаты с оригиналом, отклонение неизвестных/дублирующихся оснований,
запрет system в истории, лимит ответа и автономные импорты.

D1-C1: семь состояний, обязательные пробел/вопрос/причина, отсутствие
декоративных источников, validate_for по доверенному реестру, идентичность
запроса и единый ответ для CSV/web. Все исходы показаны в синтетическом
tests/fixtures/answers.json; примеры не используются как база или ответы LLM.

Клиент: алиасы env, модель из окружения, общий URL/ключ трёх endpoints,
параметры генерации, индексы embeddings/rerank, граница MAX_WORKERS,
отсутствие повторов 401/403/redirect, ограниченные повторы 429/5xx/таймаутов,
Retry-After, бюджет времени, повреждённые ответы и безопасная диагностика.
Используется httpx.MockTransport, настоящих ключей и запросов к моделям нет.

Упаковка: точный список файлов, зависимости, воспроизводимость, небезопасные
ZIP-пути/ссылки/дубли, явные секреты, изолированные импорты без ключей и сети,
таймаут зависшего импорта и запуск инструментов из посторонней папки.

Загрузчик: все 21 TXT сверяются с готовым инвентарём, включая исходные SHA-256;
проверяются алиасы DATA_DIR, сохранность текста и смещений, устойчивость ID,
ошибочные архивы и запуск реального корпуса из собранного ZIP без сети и checkout.

С D2-A1 на Python 3.12.15 с httpx 0.28.1 пройдены
**165 тестов**, Ruff, сборка и изолированная проверка ZIP. Каркас D1-A1 также
проверялся на Python 3.14.10. Живой организаторский прокси не проверен;
зелёные unit-тесты не являются оценкой юридического качества модели.

D1-C2: шесть исходов модели и технические ошибки, строгий JSON, ссылки только
на выбранные фрагменты, история и документы в сообщении данных, неизменность
исходного текста, единый renderer, лимит длины, MockTransport и передача deadline.
Эти проверки не доказывают смысловую корректность юридических выводов.

## Следующие компоненты

```python
from legal_config import Settings
from legal_client import ProxyClient

settings = Settings.from_env()
with ProxyClient(settings) as client:
    # Передать client в генерацию с выбранным контекстом; один клиент на весь batch.
    pass
```

Новые компоненты используют общие Query/Answer, Document/Passage из
legal_contracts.py. Собственных копий схем в API не создаём.

## Набор юридических проверок D1-E2

[eval/README.md](../eval/README.md) описывает 18 сверенных demo и 36 новых
development-кейсов. tests/test_eval_cases.py проверяет источники, hashes, offsets
и границы разметки; tests/test_runtime_separation.py — исключение меток и образцов
из runtime. Существование цитаты не доказывает смысловую правильность вывода.
Живой юридический прогон не выполнялся; reserve появится отдельно в D4-E1.

## Автономный harness D1-E3

```bash
.venv/bin/python scripts/check_local.py --output artifacts/local-check.json
```

Шесть сценариев подменного API проходят через ProxyClient и движок с заранее
выбранным синтетическим контекстом. Ключи/сеть не нужны; модель не вызывалась.
Поля отчёта явно отделяют fixture от живого DeepSeek и юридического качества.
Подмена, ограничения и повторное использование описаны в [local-check.md](local-check.md).

## Валидатор D1-C3

`legal_validate.validate_draft` проверяет строгий JSON и ссылки на выбранный
контекст перед renderer. `validate_answer` проверяет существование оснований
и дословность цитат уже созданного Answer. Неверный черновик в генераторе
превращается в technical_error без сырого текста модели.
[Контракт и ограничения](validation.md), тесты: `tests/test_validation.py`.
Автономный harness D1-E3 после подключения валидатора также прошёл все 6 сценариев.

## Интерфейс D1-D2

Node.js 22.12+; отдельные зависимости в frontend/package-lock.json.
Из корня: `cd frontend`, `npm ci`, `npm run dev`.
URL: http://127.0.0.1:5173/. Python-сервер на 8000 React-приложение не запускает.
Сборка: `npm run build`. Браузерные проверки: `npx playwright install chromium`,
`npm test`. Они не требуют живого API или ключей; подробнее —
[frontend/README.md](../frontend/README.md).

## Batch D2-A1

[batch.md](batch.md) описывает DATA_DIR → submission.csv. Проверки:
`.venv/bin/python -m unittest tests.test_batch -v`. Извлечённый ZIP запускается
с синтетическим корпусом и MockTransport, без tests/eval в каталоге запуска.
Это техническая интеграция, не живой API, юридический eval или измерение ресурсов.
