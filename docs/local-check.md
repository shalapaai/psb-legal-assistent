# Быстрый автономный прогон: D1-E3

```bash
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python scripts/check_local.py --output artifacts/local-check.json
```

Установка зависимостей может требовать сеть; сам прогон работает автономно и не
требует ключей, `.env`, организаторского API или запущенного веба. Он использует
явно заданный синтетический ключ и `fixture-not-deepseek`, не читая настройки
из окружения. Можно запускать скрипт по абсолютному пути из другой папки.
Отчёт выводится в stdout; --output дополнительно сохраняет JSON. Код выхода 0 —
все сценарии прошли, 1 — хотя бы одна проверка не прошла. --help показывает параметры.
Без --output файл не создаётся. artifacts/ исключён из Git.

## Что именно проверяется

Путь: синтетический Query/Document/Passage → legal_engine.answer → настоящий
ProxyClient → httpx.MockTransport → структурированный Answer → renderer/CSV-row.
Контекст выбирается заранее: автоматический поиск, batch CSV и web не запускаются.
Используется общий пример tests/fixtures/answers.json, а не размеченные ответы
из юридического development-набора. Runtime-модули не импортируют тестовый прокси.

| Сценарий | Ответ подменного HTTP API | Ожидаемое поведение |
| --- | --- | --- |
| success | 200 с корректным JSON-черновиком внутри chat/completions | answered, два вызова (черновик + проверка), утверждения совпадают с фикстурой, источники проверяются по оригиналу |
| empty | 200 с пустым content | technical_error, один вызов |
| unauthorized | 401 | technical_error, один вызов без повторов |
| rate_limit_recovery | 429 с Retry-After: 1, затем успех | answered, три вызова включая проверку, виртуальная пауза ровно 1 секунда |
| server_error_recovery | 503, затем успех | answered, три вызова включая проверку |
| server_error_exhausted | 500, 502, 503 | technical_error после трёх вызовов: первая попытка + два повтора |

Повторы выполняет клиент, а не подменный прокси. FakeClock заменяет ожидания:
настоящего sleep нет. Базовая задержка в этом быстром harness равна нулю; тесты
существующего клиента отдельно проверяют backoff, jitter, deadline и Retry-After.
Счётчики и исчерпание сценария проверяются, поэтому техническая ошибка сама по
себе не считается достаточным доказательством ожидаемого отказа API.

## Как использовать подмену в новых тестах

```python
from legal_client import ProxyClient
from legal_config import Settings
from tests.fake_proxy import FakeProxy

fake = FakeProxy([429, 'success'], text='Синтетический текст')
settings = Settings.from_env({
    'LLM_BASE_URL': 'https://offline.invalid/v1',
    'LLM_API_KEY': 'synthetic-local-only',
    'LLM_MODEL': 'fixture-not-deepseek',
    'LLM_RETRY_BASE_SECONDS': '0',
})
with ProxyClient(settings, transport=fake.transport,
                 clock=fake.clock, sleep=fake.clock.sleep) as client:
    completion = client.complete([{'role': 'user', 'content': 'Тест'}])
assert fake.calls == 2
```

Для движка передать в text JSON по пяти полям генератора, а не произвольную
строку. Сценарий — конечная очередь: исчерпание или неверный маршрут дают ошибку,
никогда не переключают клиента на сеть. Сейчас подмена поддерживает только
POST /v1/chat/completions; embeddings/rerank уже проверяются отдельными
MockTransport-тестами клиента и здесь не имитируются.

Harness дополнительно блокирует socket connect/connect_ex/create_connection на
время прогона. Это второй предохранитель от случайного HTTP-выхода, а не песочница
для недоверенного кода. Прокси не хранит Authorization, prompts или сырые ответы
для диагностики. Отчёт содержит только сценарии, статусы, счётчики и флаги области
проверки; случайные исключения не печатаются с потенциально секретным содержимым.

## Как читать результат

В JSON всегда явно записано:

- mode: fixture;
- network: disabled;
- real_deepseek_called: false;
- legal_quality_evaluated: false.

Успех доказывает воспроизводимый технический путь на синтетических данных.
Он не подтверждает рабочие ключи/URL/model ID организаторов, поведение настоящего
прокси, юридическую правильность DeepSeek, качество поиска, полный CSV, веб,
20-минутный бюджет или допуск платформы. Живой smoke выполняется отдельно после
получения доступа по [открытым вопросам](open-questions.md), а юридический eval —
по [инструкции набора](../eval/README.md). Не менять fixture-флаги на live ради отчёта.

## Проверки самого harness

```bash
.venv/bin/python -m unittest tests.test_client tests.test_local_check -v
```

Проверяются повторяемость отчёта, выходной код при неуспехе, запуск из другой cwd,
игнорирование реальных env-настроек и отсутствие контрольного секрета в отчёте.
Новые проверки входят в обычный unittest discover и существующий CI. tests/,
scripts/ и JSON-отчёт не входят в runtime ZIP; явный список runtime не изменён.

## Дополнительная проверка D2-E1

Для полного запуска перенесённого ZIP в чистом окружении используйте
[submission-gate.md](submission-gate.md). Обычный `check_submission.py` без
`--runtime-python` проверяет только упаковку и импорты, без batch.
