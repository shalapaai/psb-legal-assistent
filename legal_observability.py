"""Opt-in, text-free batch telemetry; no credentials, prompts or answers in reports."""

from datetime import datetime, timezone
import hashlib
from importlib.metadata import PackageNotFoundError, version
import json
import os
from pathlib import Path
import re
import tempfile
import time
import sys


def fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    allow_nan=False, separators=(',', ':')).encode()).hexdigest()


def configuration_fingerprint(settings) -> str:
    # Never hash credentials: a digest of a low-entropy secret is still sensitive.
    names = ('model', 'temperature', 'max_tokens', 'max_workers', 'top_k', 'chunker',
             'embedding_model', 'reranker_model', 'reranker_top_n', 'timeout_seconds',
             'connect_timeout_seconds', 'operation_timeout_seconds', 'max_retries',
             'retry_base_seconds', 'max_retry_delay_seconds')
    return fingerprint({name: getattr(settings, name) for name in names})


def corpus_fingerprint(corpus) -> str:
    return fingerprint(sorted((entry.file, entry.sha256) for entry in corpus.inventory))


class ObservedClient:
    def __init__(self, client, emit):
        self.client, self.emit = client, emit

    @staticmethod
    def _error_kind(error) -> str:
        from legal_client import AuthenticationError, DeadlineExceeded, ProtocolError, RequestError
        from legal_config import ConfigurationError

        return ('authentication' if isinstance(error, AuthenticationError) else
                'protocol' if isinstance(error, ProtocolError) else
                'deadline' if isinstance(error, DeadlineExceeded) else
                'transient' if isinstance(error, RequestError) and error.retryable else
                'request' if isinstance(error, RequestError) else
                'configuration' if isinstance(error, ConfigurationError) else 'internal')

    def generate(self, messages, *, max_tokens=None, deadline=None):
        """Prose path: timed like complete(); the lenient call reports no usage."""
        self.emit({'kind': 'call_start', 'phase': 'generation'})
        started = time.monotonic()
        try:
            text = self.client.generate(messages, max_tokens=max_tokens, deadline=deadline)
        except Exception as error:
            self.emit({'kind': 'call_end', 'success': False, 'seconds': time.monotonic() - started,
                       'usage': None, 'error_kind': self._error_kind(error)})
            raise
        self.emit({'kind': 'call_end', 'success': True, 'seconds': time.monotonic() - started,
                   'usage': None})
        return text

    def complete(self, messages, *, deadline=None):
        from legal_generation import VERIFY_PROMPT
        from legal_policy import REPAIR_POLICY

        system = messages[0]['content'] if messages else ''
        phase = 'verification' if system == VERIFY_PROMPT else 'repair' if system.endswith(REPAIR_POLICY) else 'generation'
        self.emit({'kind': 'call_start', 'phase': phase})
        started = time.monotonic()
        try:
            result = self.client.complete(messages, deadline=deadline)
        except Exception as error:
            self.emit({'kind': 'call_end', 'success': False, 'seconds': time.monotonic() - started,
                       'usage': None, 'error_kind': self._error_kind(error)})
            raise
        usage = getattr(result, 'usage', None)
        self.emit({'kind': 'call_end', 'success': True, 'seconds': time.monotonic() - started,
                   'usage': None if usage is None else {
                       name: getattr(usage, name) for name in
                       ('prompt_tokens', 'completion_tokens', 'total_tokens')}})
        return result


class RunReport:
    def __init__(self, path, *, output, mode, revision, started, timeout_seconds=1170):
        if mode not in {'unverified', 'synthetic', 'live'}:
            raise ValueError('Unknown run mode')
        if revision is not None and not re.fullmatch(r'[0-9a-fA-F]{40}|[0-9a-fA-F]{64}', revision):
            raise ValueError('Revision must be a full Git hash')
        self.path = Path(path)
        if self.path.suffix.lower() != '.json' or self.path.resolve() == Path(output).resolve():
            raise ValueError('Report must be a separate JSON file')
        from legal_generation import SYSTEM_PROMPT, VERIFY_PROMPT
        from legal_policy import REPAIR_POLICY

        root = Path(__file__).resolve().parent
        sources = sorted(root.glob('legal_*.py')) + [root / 'solution.py', root / 'requirements.txt']
        hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sources if p.is_file()}
        packages = {}
        for name in ('httpx', 'httpcore', 'h11', 'anyio', 'certifi', 'idna', 'typing_extensions', 'sniffio'):
            try:
                packages[name] = version(name)
            except PackageNotFoundError:
                pass
        self.started = started
        self.request_starts = {}
        self.saved = False
        self.outcome = 'completed'
        self.data = {'schema_version': '1.0', 'mode': mode, 'mode_source': 'caller_declared',
                     'revision': revision, 'revision_source': 'caller_declared_not_git_verified',
                     'code_sha256': fingerprint(hashes), 'runtime_files_sha256': hashes,
                     'batch_parameters': {'timeout_seconds': timeout_seconds,
                                          'finalization_reserve_seconds': 30},
                     'runtime': {'python': sys.version.split()[0], 'packages': packages},
                     'prompt_sha256': {k: fingerprint(v) for k, v in {
                         'generation': SYSTEM_PROMPT, 'verification': VERIFY_PROMPT,
                         'repair': REPAIR_POLICY}.items()},
                     'corpus_sha256': None, 'configuration_sha256': None,
                     'started_at_utc': datetime.now(timezone.utc).isoformat(),
                     'batch_status': 'running', 'stages_seconds': {}, 'requests': [],
                     'timing_semantics': 'Call/HTTP durations sum overlapping requests, not wall time; retry delays are scheduled backoff.',
                     'cost_rub': None, 'cost_reason': 'tariff_not_provided',
                     'legal_quality_evaluated': False}

    def queries(self, queries):
        self.data['requests'] = [{'request_id': q.request_id, 'final_status': 'pending',
            'engine_status': None, 'csv_checkpointed': False, 'answer_seconds': None,
            'calls_started': 0, 'calls_completed': 0, 'calls_failed': 0,
            'phases': {'generation': 0, 'verification': 0, 'repair': 0},
            'http_attempts_started': 0, 'http_attempts_completed': 0,
            'http_status_counts': {}, 'api_error_counts': {}, 'retry_waits': 0, 'retry_delay_seconds': 0,
            'usage_reports': 0, 'missing_usage': 0, 'known_usage': None}
            for q in queries]
        self.by_id = {r['request_id']: r for r in self.data['requests']}

    def stage(self, name, seconds):
        stages = self.data['stages_seconds']
        stages[name] = round(stages.get(name, 0) + seconds, 6)

    def event(self, event):
        kind = event['kind']
        if kind == 'stage':
            self.stage(event['name'], event['seconds'])
        elif kind == 'prepared':
            for key in ('corpus_sha256', 'documents', 'passages'):
                self.data[key] = event[key]
            if 'max_workers' in event:
                self.data['batch_parameters']['max_workers'] = event['max_workers']
            self.data['settings_sha256'] = event['configuration_sha256']
            self.data['configuration_sha256'] = fingerprint({
                'settings_sha256': event['configuration_sha256'],
                'batch_parameters': self.data['batch_parameters']})
        else:
            row = self.by_id.get(event.get('request_id'))
            if row is None:
                return
            if kind == 'request_start':
                self.request_starts[row['request_id']] = time.monotonic()
            elif kind == 'request_done':
                row.update(answer_seconds=round(event['seconds'], 6), engine_status=event['status'])
            elif kind == 'http_start':
                row['http_attempts_started'] += 1
            elif kind == 'http_end':
                row['http_attempts_completed'] += 1
                self.stage('http_attempts', event['seconds'])
                status = 'transport_error' if event.get('transport_failed') else str(event.get('status_code'))
                if event.get('transport_failed') or event.get('status_code') is not None:
                    row['http_status_counts'][status] = row['http_status_counts'].get(status, 0) + 1
            elif kind == 'retry_wait':
                row['retry_waits'] += 1
                row['retry_delay_seconds'] += event['delay_seconds']
            elif kind == 'call_start':
                row['calls_started'] += 1
                row['phases'][event['phase']] += 1
            elif kind == 'call_end':
                row['calls_completed'] += 1
                row['calls_failed'] += int(not event['success'])
                error_kind = event.get('error_kind')
                if error_kind:
                    row['api_error_counts'][error_kind] = row['api_error_counts'].get(error_kind, 0) + 1
                self.stage('model_calls', event['seconds'])
                usage = event['usage']
                if usage is None:
                    row['missing_usage'] += 1
                else:
                    row['usage_reports'] += 1
                    row['known_usage'] = {k: (row['known_usage'] or {}).get(k, 0) + v for k, v in usage.items()}
        self.save()

    def checkpoint(self, index):
        row = self.data['requests'][index]
        row.update(csv_checkpointed=True, final_status=row['engine_status'] or 'technical_error')
        self.save()

    def finish(self, outcome):
        self.data['batch_status'] = outcome
        for row in self.data['requests']:
            if row['final_status'] == 'pending':
                row['final_status'] = 'deadline_exceeded' if outcome == 'deadline_exceeded' else 'technical_error'
                if row['request_id'] in self.request_starts:
                    row['answer_seconds'] = round(time.monotonic() - self.request_starts[row['request_id']], 6)
        self.data['elapsed_seconds'] = round(time.monotonic() - self.started, 6)
        rows = self.data['requests']
        totals = {key: sum(r[key] for r in rows) for key in (
            'calls_started', 'calls_completed', 'calls_failed', 'http_attempts_started',
            'http_attempts_completed', 'usage_reports', 'missing_usage', 'retry_waits', 'retry_delay_seconds')}
        for name in ('http_status_counts', 'api_error_counts'):
            totals[name] = {key: sum(r[name].get(key, 0) for r in rows) for key in {k for r in rows for k in r[name]}}
        totals['known_usage'] = None if not totals['usage_reports'] else {
            key: sum((r['known_usage'] or {}).get(key, 0) for r in rows)
            for key in ('prompt_tokens', 'completion_tokens', 'total_tokens')}
        totals['usage_is_partial'] = bool(totals['missing_usage'] or totals['calls_failed']
                                         or totals['calls_started'] != totals['calls_completed']
                                         or totals['http_attempts_started'] != totals['calls_started'])
        self.data['totals'] = totals
        self.save()

    def save(self):
        temporary = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.path.parent,
                                             delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(self.data, stream, ensure_ascii=False, allow_nan=False, indent=2)
                stream.write('\n')
            os.replace(temporary, self.path)
            self.saved = True
        except OSError:
            self.saved = False
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
