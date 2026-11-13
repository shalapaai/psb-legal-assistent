"""Proxy contract and failure tests. No real credentials or remote requests."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import json
from pathlib import Path
from threading import Lock
import time
import traceback
import unittest

import httpx

from legal_client import (
    AuthenticationError, DeadlineExceeded, ProtocolError, ProxyClient, RequestError,
)
from legal_config import ConfigurationError, Settings


FAKE_KEY = "test-only-not-a-real-key"
ENV = {
    "LLM_BASE_URL": "http://proxy.invalid:8080/v1/",
    "LLM_API_KEY": FAKE_KEY,
    "LLM_MODEL": "platform-generation-id",
    "EMB_MODEL": "platform-embedding-id",
    "RERANKER_MODEL": "platform-reranker-id",
}
MESSAGES = [{"role": "system", "content": "Правила"}, {"role": "user", "content": " Вопрос "}]


def completion():
    return {
        "choices": [{"message": {"content": "Ответ по источникам"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10},
    }


class Clock:
    def __init__(self):
        self.now = 0.0
        self.delays = []

    def __call__(self):
        return self.now

    def sleep(self, delay):
        self.delays.append(delay)
        self.now += delay


class ConfigTests(unittest.TestCase):
    def test_documented_alias_precedence_and_blank_fallback(self):
        env = ENV | {
            "OPENAI_BASE_URL": "https://other.invalid", "BASE_URL": "https://last.invalid",
            "OPENAI_API_KEY": "other-fake", "OPENAI_MODEL": "second", "GEN_MODEL": "third",
        }
        settings = Settings.from_env(env)
        self.assertEqual(settings.model, "platform-generation-id")
        self.assertEqual(settings.base_url, "http://proxy.invalid:8080/v1")
        self.assertEqual(settings.api_key, FAKE_KEY)
        settings = Settings.from_env(env | {"LLM_BASE_URL": " ", "LLM_API_KEY": "", "LLM_MODEL": "LLM_MODEL"})
        self.assertEqual((settings.base_url, settings.api_key, settings.model), ("https://other.invalid", "other-fake", "second"))
        settings = Settings.from_env(env | {"LLM_BASE_URL": "", "OPENAI_BASE_URL": "", "LLM_MODEL": "", "OPENAI_MODEL": ""})
        self.assertEqual((settings.base_url, settings.model), ("https://last.invalid", "third"))

    def test_required_fields_have_no_guessed_model_or_key(self):
        for field in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
            with self.subTest(field=field), self.assertRaises(ConfigurationError):
                Settings.from_env(ENV | {field: ""})
        settings = Settings.from_env({k: v for k, v in ENV.items() if k not in {"EMB_MODEL", "RERANKER_MODEL"}})
        self.assertIsNone(settings.embedding_model)
        self.assertIsNone(settings.reranker_model)

    def test_runtime_and_retrieval_parameters_are_read(self):
        settings = Settings.from_env(ENV | {
            "DATA_DIR": "inputs", "TEMPERATURE": "0.2", "MAX_TOKENS": "400",
            "MAX_WORKERS": "3", "TOP_K": "12", "CHUNKER": "legal",
            "RERANKER_TOP_N": "4", "LLM_MAX_RETRIES": "0", "LLM_TIMEOUT_SECONDS": "7",
        })
        self.assertEqual(settings.data_dir, Path("inputs"))
        self.assertEqual((settings.temperature, settings.max_tokens, settings.max_workers), (0.2, 400, 3))
        self.assertEqual((settings.top_k, settings.chunker, settings.reranker_top_n), (12, "legal", 4))
        self.assertEqual((settings.max_retries, settings.timeout_seconds), (0, 7))

    def test_invalid_numbers_are_rejected_without_echoing_values(self):
        invalid = {
            "TEMPERATURE": ["NaN", "inf", "-1", "2.1", FAKE_KEY],
            "MAX_WORKERS": ["0", "1.5", "-1"], "MAX_TOKENS": ["0"],
            "TOP_K": ["-1"], "RERANKER_TOP_N": ["0"],
            "LLM_MAX_RETRIES": ["-1", "6"], "LLM_TIMEOUT_SECONDS": ["0", "nan"],
            "LLM_CONNECT_TIMEOUT_SECONDS": ["-1"], "LLM_OPERATION_TIMEOUT_SECONDS": ["inf"],
            "LLM_RETRY_BASE_SECONDS": ["-1"], "LLM_MAX_RETRY_DELAY_SECONDS": ["0"],
        }
        for field, values in invalid.items():
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(ConfigurationError) as caught:
                    Settings.from_env(ENV | {field: value})
                self.assertNotIn(FAKE_KEY, str(caught.exception))

    def test_direct_construction_cannot_bypass_validation(self):
        settings = Settings.from_env(ENV)
        for changes in ({"max_workers": 0}, {"temperature": float("nan")}, {"max_retries": True}):
            with self.subTest(changes=changes), self.assertRaises(ConfigurationError):
                replace(settings, **changes)

    def test_bad_urls_and_header_injection_are_rejected(self):
        for url in ("", "ftp://proxy.invalid", "https://user:pass@proxy.invalid", "http://@proxy.invalid", "https://proxy.invalid?q=x", "http://proxy.invalid/#x", "http://proxy.invalid:bad", "http://bad host"):
            with self.subTest(url=url), self.assertRaises(ConfigurationError):
                Settings.from_env(ENV | {"LLM_BASE_URL": url})
        with self.assertRaises(ConfigurationError):
            Settings.from_env(ENV | {"LLM_API_KEY": "fake\nInjected: value"})

    def test_key_is_not_in_repr_or_env_example(self):
        self.assertNotIn(FAKE_KEY, repr(Settings.from_env(ENV)))
        text = (Path(__file__).resolve().parents[1] / ".env.example").read_text()
        self.assertNotIn(FAKE_KEY, text)
        self.assertIn("LLM_API_KEY=\n", text)


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.settings = replace(Settings.from_env(ENV), retry_base_seconds=0)
        self.requests = []

    def client(self, handler, settings=None):
        def capture(request):
            self.requests.append(request)
            return handler(request)
        client = ProxyClient(
            settings or self.settings, transport=httpx.MockTransport(capture),
            clock=self.clock, sleep=self.clock.sleep,
        )
        self.addCleanup(client.close)
        return client

    def test_generation_uses_env_model_authorization_and_limits(self):
        settings = replace(self.settings, temperature=0.3, max_tokens=333)
        result = self.client(lambda r: httpx.Response(200, json=completion()), settings).complete(MESSAGES)
        self.assertEqual(result.text, "Ответ по источникам")
        self.assertEqual(result.usage.total_tokens, 10)
        self.assertEqual(result.model, settings.model)
        request = self.requests[0]
        self.assertEqual(str(request.url), settings.base_url + "/chat/completions")
        self.assertEqual(request.headers["Authorization"], "Bearer " + FAKE_KEY)
        body = json.loads(request.content)
        self.assertEqual(body["model"], "platform-generation-id")
        self.assertEqual((body["temperature"], body["max_tokens"], body["stream"]), (0.3, 333, False))
        self.assertEqual(body["messages"], MESSAGES)
        # Prompts with full company context need more than 30 s to read.
        self.assertEqual(request.extensions["timeout"]["read"], 90)
        self.assertEqual(request.extensions["timeout"]["connect"], 5)

    def test_lenient_generation_accepts_a_length_cut_and_missing_usage(self):
        body = {"choices": [{"message": {"content": "Обрезанный, но полезный ответ"},
                             "finish_reason": "length"}]}
        client = self.client(lambda r: httpx.Response(200, json=body))
        self.assertEqual(client.generate(MESSAGES, max_tokens=2048), "Обрезанный, но полезный ответ")
        self.assertEqual(json.loads(self.requests[-1].content)["max_tokens"], 2048)
        with self.assertRaises(ProtocolError):
            client.complete(MESSAGES)  # The strict path still refuses it.

    def test_lenient_generation_still_rejects_an_empty_reply(self):
        for content in ("", "   ", None):
            with self.subTest(content=content):
                body = {"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}
                with self.assertRaises(ProtocolError):
                    self.client(lambda r: httpx.Response(200, json=body)).generate(MESSAGES)

    def test_embeddings_restore_batch_order_and_same_proxy_key(self):
        data = {"data": [{"index": 1, "embedding": [3, 4]}, {"index": 0, "embedding": [1, 2]}]}
        result = self.client(lambda r: httpx.Response(200, json=data)).embeddings(["Первый", "Второй"])
        self.assertEqual(result, [[1.0, 2.0], [3.0, 4.0]])
        request = self.requests[0]
        self.assertEqual(request.url.path, "/v1/embeddings")
        self.assertEqual(request.headers["Authorization"], "Bearer " + FAKE_KEY)
        self.assertEqual(json.loads(request.content)["model"], ENV["EMB_MODEL"])

    def test_rerank_preserves_order_full_text_and_clamps_top_n(self):
        documents = ["x" * 3000, "Второй документ"]
        data = {"results": [{"index": 1, "relevance_score": 0.8}, {"index": 0, "relevance_score": 0.4}]}
        hits = self.client(lambda r: httpx.Response(200, json=data)).rerank("Вопрос", documents, top_n=10)
        self.assertEqual([h.index for h in hits], [1, 0])
        request = self.requests[0]
        body = json.loads(request.content)
        self.assertEqual(request.url.path, "/v1/rerank")
        self.assertEqual(request.headers["Authorization"], "Bearer " + FAKE_KEY)
        self.assertEqual((body["model"], body["top_n"], body["documents"]), (ENV["RERANKER_MODEL"], 2, documents))

    def test_rerank_accepts_starter_data_shape_without_scores(self):
        hits = self.client(lambda r: httpx.Response(200, json={"data": [{"index": 0}]})).rerank("Вопрос", ["Текст"])
        self.assertEqual((hits[0].index, hits[0].score), (0, None))

    def test_authentication_errors_are_not_retried_or_echoed(self):
        for code in (401, 403):
            self.requests.clear()
            client = self.client(lambda r: httpx.Response(code, text=FAKE_KEY))
            with self.assertRaises(AuthenticationError) as caught:
                client.complete(MESSAGES)
            self.assertEqual(len(self.requests), 1)
            self.assertNotIn(FAKE_KEY, "".join(traceback.format_exception(caught.exception)))

    def test_other_client_errors_and_redirects_are_not_retried(self):
        for code in (400, 404, 422, 307):
            self.requests.clear()
            client = self.client(lambda r: httpx.Response(code, headers={"Location": "https://other.invalid"}))
            with self.assertRaises(RequestError) as caught:
                client.complete(MESSAGES)
            self.assertEqual((len(self.requests), caught.exception.status_code), (1, code))
            self.assertFalse(caught.exception.retryable)

    def test_retryable_statuses_have_a_strict_attempt_limit(self):
        for code in (408, 429, 500, 502, 503, 504, 599):
            self.requests.clear()
            client = self.client(lambda r: httpx.Response(code, text=FAKE_KEY))
            with self.assertRaises(RequestError) as caught:
                client.complete(MESSAGES)
            self.assertEqual(len(self.requests), 3)
            self.assertTrue(caught.exception.retryable)
            self.assertNotIn(FAKE_KEY, str(caught.exception))

    def test_transient_failure_can_recover(self):
        replies = iter([httpx.Response(503), httpx.Response(200, json=completion())])
        result = self.client(lambda r: next(replies)).complete(MESSAGES)
        self.assertEqual(result.text, "Ответ по источникам")
        self.assertEqual(len(self.requests), 2)

    def test_transport_failures_are_bounded_and_do_not_leak_keys(self):
        for kind in (httpx.ConnectError, httpx.ReadTimeout):
            self.requests.clear()
            def handler(request):
                raise kind("Provider echoed " + FAKE_KEY, request=request)
            with self.assertRaises(RequestError) as caught:
                self.client(handler).complete(MESSAGES)
            self.assertEqual(len(self.requests), 3)
            self.assertNotIn(FAKE_KEY, "".join(traceback.format_exception(caught.exception)))

    def test_retry_after_is_honored_when_it_fits_budget(self):
        replies = iter([httpx.Response(429, headers={"Retry-After": "2"}), httpx.Response(200, json=completion())])
        self.client(lambda r: next(replies)).complete(MESSAGES)
        self.assertEqual(self.clock.delays, [2])

    def test_long_retry_after_aborts_instead_of_retrying_early(self):
        future = format_datetime(datetime.now(timezone.utc) + timedelta(days=1))
        for value in ("120", future):
            self.requests.clear()
            with self.assertRaises(RequestError):
                self.client(lambda r: httpx.Response(429, headers={"Retry-After": value})).complete(MESSAGES)
            self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.clock.delays, [])

    def test_backoff_is_bounded_and_nonzero(self):
        settings = replace(self.settings, retry_base_seconds=0.5)
        with self.assertRaises(RequestError):
            self.client(lambda r: httpx.Response(503), settings).complete(MESSAGES)
        self.assertEqual(len(self.clock.delays), 2)
        self.assertTrue(0.5 <= self.clock.delays[0] <= 0.625)
        self.assertTrue(1 <= self.clock.delays[1] <= 1.25)

    def test_exhausted_deadline_sends_no_request(self):
        with self.assertRaises(DeadlineExceeded):
            self.client(lambda r: httpx.Response(200, json=completion())).complete(MESSAGES, deadline=0)
        self.assertEqual(self.requests, [])

    def test_retry_cannot_exceed_remaining_time(self):
        client = self.client(lambda r: httpx.Response(429, headers={"Retry-After": "2"}))
        with self.assertRaises(DeadlineExceeded):
            client.complete(MESSAGES, deadline=1)
        self.assertEqual((len(self.requests), self.clock.delays), (1, []))

    def test_late_response_is_not_accepted_and_timeout_is_shortened(self):
        def handler(request):
            self.assertEqual(request.extensions["timeout"]["read"], 1)
            self.clock.now = 2
            return httpx.Response(200, json=completion())
        with self.assertRaises(DeadlineExceeded):
            self.client(handler).complete(MESSAGES, deadline=1)

    def test_malformed_or_incomplete_generation_is_not_retried(self):
        variants = [
            httpx.Response(200, text=FAKE_KEY), httpx.Response(200, json=[]),
            httpx.Response(200, json={"choices": []}),
            httpx.Response(200, json={"choices": [{"message": {"content": " "}, "finish_reason": "stop"}]}),
            httpx.Response(200, json={"choices": [{"message": {"content": "Обрезан"}, "finish_reason": "length"}]}),
            httpx.Response(200, json=completion() | {"usage": {"prompt_tokens": True, "completion_tokens": 1, "total_tokens": 2}}),
        ]
        for response in variants:
            self.requests.clear()
            with self.assertRaises(ProtocolError) as caught:
                self.client(lambda r: response).complete(MESSAGES)
            self.assertEqual(len(self.requests), 1)
            self.assertNotIn(FAKE_KEY, "".join(traceback.format_exception(caught.exception)))

    def test_usage_is_optional_for_compatible_proxy(self):
        data = completion()
        del data["usage"]
        result = self.client(lambda r: httpx.Response(200, json=data)).complete(MESSAGES)
        self.assertIsNone(result.usage)

    def test_invalid_embedding_batches_are_rejected(self):
        variants = [[], [{"index": 0, "embedding": []}], [{"index": 0, "embedding": ["NaN"]}],
                    [{"index": True, "embedding": [1]}], [{"index": 0, "embedding": [True]}],
                    [{"index": 2, "embedding": [1]}]]
        for items in variants:
            with self.subTest(items=items), self.assertRaises(ProtocolError):
                self.client(lambda r: httpx.Response(200, json={"data": items})).embeddings(["Текст"])
        for items in ([{"index": 0, "embedding": [1]}, {"index": 0, "embedding": [2]}],
                      [{"index": 0, "embedding": [1]}, {"index": 1, "embedding": [1, 2]}]):
            with self.assertRaises(ProtocolError):
                self.client(lambda r: httpx.Response(200, json={"data": items})).embeddings(["A", "B"])

    def test_invalid_rerank_indices_are_rejected(self):
        for items in ([], [{"index": -1}], [{"index": 2}], [{"index": True}], [{"index": 0}, {"index": 0}]):
            with self.subTest(items=items), self.assertRaises(ProtocolError):
                self.client(lambda r: httpx.Response(200, json={"results": items})).rerank("Вопрос", ["A", "B"])

    def test_missing_optional_model_fails_before_network(self):
        settings = replace(self.settings, embedding_model=None, reranker_model=None)
        client = self.client(lambda r: self.fail("Unexpected network call"), settings)
        with self.assertRaises(ConfigurationError):
            client.embeddings(["Текст"])
        with self.assertRaises(ConfigurationError):
            client.rerank("Вопрос", ["Текст"])
        self.assertEqual(self.requests, [])

    def test_bad_input_is_rejected_before_network(self):
        client = self.client(lambda r: self.fail("Unexpected network call"))
        for messages in ([], "Вопрос", [{"role": [], "content": "x"}], [{"role": "user", "content": ""}]):
            with self.subTest(messages=messages), self.assertRaises(ConfigurationError):
                client.complete(messages)
        for texts in ([], "Текст", [" "]):
            with self.assertRaises(ConfigurationError):
                client.embeddings(texts)
        self.assertEqual(self.requests, [])

    def test_max_workers_limits_simultaneous_proxy_calls(self):
        active = 0
        peak = 0
        lock = Lock()
        def handler(request):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            try:
                time.sleep(0.02)
                return httpx.Response(200, json=completion())
            finally:
                with lock:
                    active -= 1
        # Real time here; other tests use a virtual clock to avoid real waits.
        with ProxyClient(self.settings, transport=httpx.MockTransport(handler)) as client:
            with ThreadPoolExecutor(max_workers=6) as pool:
                results = list(pool.map(lambda _: client.complete(MESSAGES), range(6)))
        self.assertEqual(len(results), 6)
        self.assertLessEqual(peak, self.settings.max_workers)




class ScriptedProxyTests(unittest.TestCase):
    def test_reusable_failure_scenarios_and_retry_counts(self):
        from tests.fake_proxy import FakeProxy

        for steps, error, calls in [
            (['empty'], ProtocolError, 1), ([401], AuthenticationError, 1),
            ([429, 429, 429], RequestError, 3),
            ([500, 502, 503], RequestError, 3),
        ]:
            with self.subTest(steps=steps):
                fake = FakeProxy(steps)
                settings = Settings.from_env(ENV | {'LLM_RETRY_BASE_SECONDS': '0'})
                with ProxyClient(settings, transport=fake.transport, clock=fake.clock,
                                 sleep=fake.clock.sleep) as client:
                    with self.assertRaises(error):
                        client.complete(MESSAGES)
                self.assertEqual(fake.calls, calls)
                self.assertFalse(fake.steps)

    def test_reusable_proxy_recovers_without_real_sleep(self):
        from tests.fake_proxy import FakeProxy

        for step in (429, 500, 502, 503):
            with self.subTest(step=step):
                fake = FakeProxy([step, 'success'], text='Синтетический ответ')
                settings = Settings.from_env(ENV | {'LLM_RETRY_BASE_SECONDS': '0'})
                with ProxyClient(settings, transport=fake.transport, clock=fake.clock,
                                 sleep=fake.clock.sleep) as client:
                    self.assertEqual(client.complete(MESSAGES).text, 'Синтетический ответ')
                self.assertEqual(fake.calls, 2)
                self.assertEqual(fake.clock.delays, [1.0] if step == 429 else [])


if __name__ == "__main__":
    unittest.main()
