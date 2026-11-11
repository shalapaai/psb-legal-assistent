# HTTP API D2-A2

Тонкий FastAPI-адаптер использует тот же RetrievalEngine и контракт v0.2,
что solution.py. База, фрагменты, индекс и один ProxyClient создаются один раз
при запуске процесса; клиент закрывается при остановке. История каждого запроса
передаётся явно, сервер её не накапливает. БД и самостоятельный запуск модели не нужны.

## Одна команда

Из корня, при установленном Docker Compose и доступном Docker daemon:

```bash
docker compose up --build
```

- Чат: http://127.0.0.1:8000/
- Swagger с примером запроса: http://127.0.0.1:8000/docs
- Состояние сервиса: http://127.0.0.1:8000/api/health

Compose читает переменные из локального .env или оболочки. Для ответов нужны
LLM_BASE_URL, LLM_API_KEY и LLM_MODEL (поддержаны алиасы из .env.example).
Значения предоставляет организатор; адрес должен быть доступен из контейнера.
127.0.0.1 внутри контейнера указывает на сам контейнер, а не на прокси хоста.
Ключ не передаётся frontend и не встраивается в образ. VITE_* не предназначены для ключей.

Без настроек модели приложение всё равно открывается и выдаёт документы;
вопрос получает 503 и Answer со статусом technical_error. Health при этом
содержит answer_service_configured=false. Подмены подготовленными ответами нет.

По умолчанию монтируется только docs/materials/knowledge-base.zip, read-only.
Другой архив: CORPUS_ZIP=/путь/к/архиву.zip. Другой порт: WEB_PORT=8001.
DATA_DIR внутри контейнера фиксирован как /app/data. Исходники корпуса,
.env, tests/eval и виртуальное окружение не включены в образ. Образ запускается
не от root, с read-only файловой системой и временным /tmp.
Остановка: Ctrl+C, затем `docker compose down`.

## Контракт

| Метод и путь | Результат |
| --- | --- |
| POST /api/questions | Query → Answer v0.2; 200 для содержательных исходов, 503 для technical_error |
| GET /api/documents | Список метаданных Document без text |
| GET /api/documents/{document_id} | Полный Document, включая исходный text |
| GET /api/documents/{document_id}/original | Тот же исходный текст в text/plain UTF-8 |
| GET /api/passages/{passage_id} | Passage с document_id, locator и символьными offsets |
| GET /api/health | Число документов/фрагментов и готовность сервиса ответа |

```bash
curl http://127.0.0.1:8000/api/documents
curl http://127.0.0.1:8000/api/questions \
  -H 'Content-Type: application/json' \
  -d '{"request_id":"web-001","question":"Какая арендная плата по А-08/2024?","history":[],"event_date":null,"document_ids":[]}'
```

Query сохраняет request_id как строку, history принимает только user/assistant,
event_date — ISO YYYY-MM-DD либо null. Необязательные поля получают значения
общего контракта. document_ids ограничивает поиск известными документами;
логика ограничения находится в общем движке и доступна batch-коду.
Неизвестные поля и дубли JSON отклоняются, типы не преобразуются молча.

Ошибки транспорта API имеют форму {"detail":"Безопасное сообщение"}:
415 — неверный Content-Type, 413 — больше 128 000 байт, 422 — неверный Query или
неизвестный document_id, 404 — неизвестный документ/фрагмент/маршрут.
Для валидного Query ошибка движка возвращается как 503 с полным Answer C1.
Сырые запросы, ключи и сообщения провайдера в ошибку не включаются.
Перед выдачей проверяются request_id и основания по доверенному реестру.
Существование цитаты не доказывает правовую корректность вывода.

ID разрешаются только через загруженный реестр. API не принимает путь к файлу,
не скачивает документы по URL и не даёт читать произвольные файлы. Отдельной
загрузки/удаления документов и авторизации в этой задаче нет. Сервис публикуется
на loopback; история чата хранится в памяти страницы, не в БД.

## Запуск без Docker

Из корня проекта:

```bash
.venv/bin/python -m pip install -r web/api/requirements.txt
npm --prefix frontend ci
VITE_API_MODE=live npm --prefix frontend run build
DATA_DIR=docs/materials .venv/bin/python -m uvicorn web.api.main:app --host 127.0.0.1 --port 8000
```

URL тот же: http://127.0.0.1:8000/. Если настройки записаны в .env,
экспортируй их в окружение перед запуском, как описано в docs/development.md:
сервис сам .env не читает. Фронтенд и API обслуживаются одним сервером.
Для HMR можно отдельно запустить `VITE_API_MODE=live npm --prefix frontend run dev`;
Vite перенаправит /api на 127.0.0.1:8000. Режим fixtures остаётся доступен
для автономной разработки через обычный npm run dev.

Web-зависимости закреплены в web/api/requirements.txt; они входят в dev-среду,
но не в requirements.txt и плоский ZIP платформы. Ядро не импортирует FastAPI.

## Автономная проверка стека

```bash
docker compose -f compose.yaml -f tests/compose.smoke.yaml up --build --wait -d
```

Это отдельный тестовый запуск: модель заменена HTTP-прокси из tests/http_proxy.py,
который возвращает исходный passage в структурированном JSON. Реальная модель
не вызывается. После просмотра останови оба контейнера:

```bash
docker compose -f compose.yaml -f tests/compose.smoke.yaml down
```

API-тесты: `.venv/bin/python -m unittest tests.test_api -v`.
Browser-тесты проверяют live HTTP-контракт с перехватом запросов и отсутствие
отката к фикстурам; полный прогон — `cd frontend`, `npm test`.

Приёмка D2-A2: 175 Python-тестов, Ruff, сборка/проверка плоского ZIP и 37
браузерных тестов прошли. Dockerfile собран rootless Podman; Compose v5.7.1
через совместимый сокет поднял контейнеры и дождался healthy. Проверены HTTP,
оригинал, фрагмент, живой путь браузер → API → общий движок → тестовый HTTP-прокси
и точная подсветка полного документа. Прямой Docker daemon локально недоступен;
GitHub job с Docker добавлен, но до push не запускался. Живой LLM и качество
юридических ответов этим прогоном не подтверждены.
