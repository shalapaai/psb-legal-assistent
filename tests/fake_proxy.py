"""Scripted HTTP proxy for development only; never included in runtime ZIP."""

from collections import deque
import json

import httpx


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.delays = []

    def __call__(self):
        return self.now

    def sleep(self, delay):
        self.delays.append(delay)
        self.now += delay


class FakeProxy:
    """Consume response steps; exhaustion is an error, never a real HTTP fallback.

    Steps: success, empty, 401, 429, 500, 502, 503. No credentials, request
    headers, prompts or provider bodies are retained in diagnostics.
    """

    def __init__(self, steps, *, text='Тестовый ответ, не результат модели'):
        if not steps or any(s not in {'success', 'empty', 401, 429, 500, 502, 503}
                            for s in steps):
            raise ValueError('Нужен непустой сценарий подменного API')
        self.steps = deque(steps)
        self.text = text
        self.calls = 0
        self.clock = FakeClock()
        self.transport = httpx.MockTransport(self.handle)

    def handle(self, request):
        if request.method != 'POST' or request.url.path != '/v1/chat/completions':
            raise AssertionError('Неожиданный маршрут подменного API')
        if not self.steps:
            raise AssertionError('Исчерпан сценарий подменного API')
        self.calls += 1
        step = self.steps.popleft()
        if isinstance(step, int):
            return httpx.Response(step, json={'error': 'synthetic failure'},
                                  headers={'Retry-After': '1'} if step == 429 else {})
        payload = json.loads(request.content)
        text = self.text
        if payload['messages'][0]['content'].startswith('ПРОВЕРКА ВЫВОДОВ'):
            text = json.dumps({'supported': [True] * len(json.loads(payload['messages'][1]['content'])['claims'])})
        return httpx.Response(200, json={
            'choices': [{'message': {'content': '' if step == 'empty' else text},
                         'finish_reason': 'stop'}],
            'usage': {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15},
        })
