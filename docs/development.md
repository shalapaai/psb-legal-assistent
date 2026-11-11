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

Пакеты устанавливает разработчик/платформа при подготовке среды, а не solution.py.
Новые прямые зависимости — только с фиксированными версиями из
`docs/materials/allowed-requirements.txt`.

Обычный запуск solution.py сообщает о незавершённом batch-входе и завершается
кодом 2 без submission.csv. Технический ZIP и CI готовы; поиск, юридический
конвейер, CSV, Docker и HTTP-сервер реализуются следующими задачами.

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

Клиент: алиасы env, модель из окружения, общий URL/ключ трёх endpoints,
параметры генерации, индексы embeddings/rerank, граница MAX_WORKERS,
отсутствие повторов 401/403/redirect, ограниченные повторы 429/5xx/таймаутов,
Retry-After, бюджет времени, повреждённые ответы и безопасная диагностика.
Используется httpx.MockTransport, настоящих ключей и запросов к моделям нет.

Упаковка: точный список файлов, зависимости, воспроизводимость, небезопасные
ZIP-пути/ссылки/дубли, явные секреты, изолированные импорты без ключей и сети,
таймаут зависшего импорта и запуск инструментов из посторонней папки.

На Python 3.12.15 с httpx 0.28.1 пройдены **63 теста** и Ruff. Каркас D1-A1 также
проверялся на Python 3.14.10. Живой организаторский прокси не проверен;
зелёные unit-тесты не являются оценкой юридического качества модели.

## Следующие компоненты

```python
from legal_config import Settings
from legal_client import ProxyClient

settings = Settings.from_env()
with ProxyClient(settings) as client:
    # Передать client в будущую генерацию/поиск; один клиент на весь batch.
    pass
```

Новые компоненты используют общие Query/Answer, Document/Passage из
legal_contracts.py. Собственных копий схем в API не создаём.
