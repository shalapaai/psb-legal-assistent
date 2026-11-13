"""Cold batch profiles through the real solution.py and an externally configured API.

No embedded answers or provider stub. Controlled mode requires a loopback service
started separately. Each run copies the flat runtime into a fresh directory.
"""

import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def seed_questions(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.reader(stream, strict=True)
        if next(reader, None) != ['id', 'question']:
            raise ValueError('Expected id,question input')
        rows = list(reader)
    if (not rows or any(len(row) != 2 or not row[0].strip() or not row[1].strip() for row in rows)
            or len({row[0] for row in rows}) != len(rows)):
        raise ValueError('Invalid benchmark seed questions')
    return tuple(row[1] for row in rows)


def write_workload(path, questions, n, run_id):
    if type(n) is not int or n <= 0 or not questions:
        raise ValueError('Positive N and nonempty seeds required')
    ids = tuple(f'{run_id}-{i:06}' for i in range(n))
    with Path(path).open('w', encoding='utf-8', newline='') as stream:
        writer = csv.writer(stream, lineterminator='\n')
        writer.writerow(['id', 'question'])
        # Preserve the entire CSV question, including serialized dialogue.
        writer.writerows((request_id, questions[i % len(questions)]) for i, request_id in enumerate(ids))
    return ids


def process_group_rss(text, group_id):
    """ps fields: pid, ppid, pgid, rss KiB; never request process arguments."""
    selected = []
    for line in text.splitlines():
        fields = line.split()
        if len(fields) != 4:
            continue
        try:
            pid, _, pgid, rss = map(int, fields)
        except ValueError:
            continue
        if pgid == group_id and rss >= 0:
            selected.append((pid, rss * 1024))
    return sum(rss for _, rss in selected), len(selected)


def sample_rss(group_id):
    result = subprocess.run(['ps', '-axo', 'pid=,ppid=,pgid=,rss='],
                            capture_output=True, text=True, timeout=2, check=False)
    if result.returncode:
        raise OSError('Process-group RSS sampling unavailable')
    return process_group_rss(result.stdout, group_id)


def child_environment(settings):
    # Only the intended runtime settings, not a copy of all account credentials.
    env = {name: os.environ[name] for name in ('PATH', 'SYSTEMROOT', 'TMPDIR', 'TEMP') if name in os.environ}
    env.update({'PYTHONIOENCODING': 'utf-8', 'PYTHONDONTWRITEBYTECODE': '1',
                'LLM_BASE_URL': settings.base_url, 'LLM_API_KEY': settings.api_key, 'LLM_MODEL': settings.model})
    mapping = {'TEMPERATURE': 'temperature', 'MAX_TOKENS': 'max_tokens', 'MAX_WORKERS': 'max_workers',
               'TOP_K': 'top_k', 'CHUNKER': 'chunker', 'LLM_TIMEOUT_SECONDS': 'timeout_seconds',
               'LLM_CONNECT_TIMEOUT_SECONDS': 'connect_timeout_seconds',
               'LLM_OPERATION_TIMEOUT_SECONDS': 'operation_timeout_seconds', 'LLM_MAX_RETRIES': 'max_retries',
               'LLM_RETRY_BASE_SECONDS': 'retry_base_seconds', 'LLM_MAX_RETRY_DELAY_SECONDS': 'max_retry_delay_seconds'}
    env.update({name: str(getattr(settings, attribute)) for name, attribute in mapping.items()})
    for name, attribute in (('EMB_MODEL', 'embedding_model'), ('RERANKER_MODEL', 'reranker_model'),
                            ('RERANKER_TOP_N', 'reranker_top_n')):
        value = getattr(settings, attribute)
        if value is not None:
            env[name] = str(value)
    return env


def check_csv(path, expected_ids):
    try:
        with Path(path).open(encoding='utf-8', newline='') as stream:
            reader = csv.DictReader(stream)
            columns = reader.fieldnames
            rows = list(reader)
        complete = (columns == ['id', 'answer'] and [r['id'] for r in rows] == list(expected_ids)
                    and all(set(r) == {'id', 'answer'} and r['answer'] and r['answer'].strip()
                            and len(r['answer']) <= 10_000 for r in rows))
        return {'complete': bool(complete), 'rows': len(rows), 'sha256': digest(path)}
    except (OSError, UnicodeError, csv.Error, KeyError, TypeError):
        return {'complete': False, 'rows': None, 'sha256': None}


def batch_metrics(telemetry, expected_ids):
    requests = telemetry.get('requests', [])
    statuses = Counter(row.get('final_status') for row in requests)
    complete = ([r.get('request_id') for r in requests] == list(expected_ids)
                and all(r.get('csv_checkpointed') for r in requests))
    successful = (complete and telemetry.get('batch_status') == 'completed'
                  and all(r.get('engine_status') in {
                      'answered', 'partial', 'clarification', 'insufficient_evidence', 'refused_illegal', 'out_of_scope'}
                          and r.get('final_status') == r.get('engine_status') for r in requests))
    totals = telemetry.get('totals', {})
    phases = Counter()
    for row in requests:
        phases.update(row.get('phases', {}))
    return {'processed_without_technical_errors': bool(successful), 'status_counts': dict(statuses),
            'batch_status': telemetry.get('batch_status'), 'phases': dict(phases),
            'calls_started': totals.get('calls_started'), 'calls_completed': totals.get('calls_completed'),
            'calls_failed': totals.get('calls_failed'), 'http_attempts': totals.get('http_attempts_started'),
            'known_usage': totals.get('known_usage'), 'usage_is_partial': totals.get('usage_is_partial'),
            'mean_calls_per_question': totals.get('calls_started', 0) / len(expected_ids) if expected_ids else None,
            'max_calls_per_question': max((r.get('calls_started', 0) for r in requests), default=None),
            'stages_seconds': telemetry.get('stages_seconds', {}),
            'python_runtime': telemetry.get('runtime'), 'configuration_sha256': telemetry.get('configuration_sha256'),
            'corpus_sha256': telemetry.get('corpus_sha256'),
            'runtime_sha256': telemetry.get('runtime_files_sha256')}


def run_profile(*, runtime_root, python, questions, archive, settings, n, run_id, mode,
                timeout_seconds, sample_interval, revision, artifacts_dir=None):
    from scripts.submission_rules import SUBMISSION_FILES

    with tempfile.TemporaryDirectory(prefix='psb-cold-batch-') as directory:
        root = Path(directory)
        code, data = root / 'runtime', root / 'data'
        code.mkdir()
        data.mkdir()
        for name in SUBMISSION_FILES:
            shutil.copyfile(Path(runtime_root) / name, code / name)
        shutil.copyfile(archive, data / 'knowledge-base.zip')
        expected_ids = write_workload(data / 'questions.csv', questions, n, run_id)
        output, telemetry_path = root / 'submission.csv', root / 'batch-report.json'
        command = [str(python), '-B', str(code / 'solution.py'), '--data-dir', str(data),
                   '--output', str(output), '--report', str(telemetry_path), '--timeout-seconds', str(timeout_seconds),
                   '--run-mode', 'synthetic' if mode == 'controlled' else 'live', '--revision', revision]
        start = time.monotonic()
        process = subprocess.Popen(command, cwd=root, env=child_environment(settings),
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        peak, samples, max_processes, sampling_failures = None, 0, 0, 0
        watchdog = False
        try:
            while process.poll() is None:
                try:
                    rss, count = sample_rss(process.pid)
                    if count:
                        peak = max(peak or 0, rss)
                        max_processes = max(max_processes, count)
                        samples += 1
                except (OSError, subprocess.SubprocessError):
                    sampling_failures += 1
                if time.monotonic() - start > timeout_seconds + 10:
                    watchdog = True
                    break
                time.sleep(sample_interval)
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=2)
            process.wait()
        wall = time.monotonic() - start
        try:
            telemetry = json.loads(telemetry_path.read_text())
        except (OSError, ValueError):
            telemetry = {}
        csv_result = check_csv(output, expected_ids)
        metrics = batch_metrics(telemetry, expected_ids)
        stages = metrics['stages_seconds']
        measured_calls = metrics['http_attempts']
        mean_http = stages.get('http_attempts', 0) / measured_calls if measured_calls else None
        result = {'n': n, 'run_id': run_id, 'mode': mode, 'exit_code': process.returncode,
                  'watchdog_expired': watchdog, 'wall_seconds': wall, 'csv': csv_result, **metrics,
                  'workload_sha256': digest(data / 'questions.csv'),
                  'seed_cycles': n / len(questions), 'balanced_seed_mix': n % len(questions) == 0,
                  'peak_ram_bytes': peak,
                  'ram_measurement': {'mode': 'sampled_process_group_rss_sum', 'requested_interval_seconds': sample_interval,
                                      'samples': samples, 'failed_samples': sampling_failures,
                                      'max_processes': max_processes, 'includes': 'solution supervisor, batch worker, resource tracker',
                                      'excludes': 'benchmark runner and external API service',
                                      'limitation': 'May miss short peaks; shared resident pages can be counted more than once.'},
                  'index_seconds': stages.get('index'),
                  'load_chunk_index_seconds': sum(stages.get(name, 0) for name in ('load_corpus', 'chunk', 'index')),
                  'mean_http_attempt_seconds': mean_http,
                  'processing_headroom_at_1170_seconds': 1170 - wall,
                  'observed_ram_below_16GB': peak < 16_000_000_000 if peak is not None else None,
                  'seconds_per_question': wall / n,
                  'benchmark_passed': bool(process.returncode == 0 and not watchdog and csv_result['complete']
                                           and metrics['processed_without_technical_errors'] and peak is not None
                                           and sampling_failures == 0)}
        if artifacts_dir is not None:
            destination = Path(artifacts_dir) / run_id
            destination.mkdir(parents=True, exist_ok=False)
            for path in (output, telemetry_path):
                if path.is_file():
                    shutil.copyfile(path, destination / path.name)
            result['local_artifacts'] = str(destination.resolve())
        return result


def benchmark(*, questions_path, archive, output, mode, settings, sizes=(18, 72, 288),
              timeout_seconds=180, sample_interval=0.05, python=sys.executable,
              controlled_delay_ms=None, controller_source=None, artifacts_dir=None):
    from legal_observability import configuration_fingerprint
    from scripts.submission_rules import SUBMISSION_FILES

    if os.name != 'posix':
        raise ValueError('This process-group profiler requires POSIX')
    if mode not in {'controlled', 'live'} or not sizes or any(type(n) is not int or n <= 0 for n in sizes):
        raise ValueError('Invalid benchmark mode or sizes')
    if len(set(sizes)) != len(sizes):
        raise ValueError('Duplicate workload sizes')
    if not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= 1170:
        raise ValueError('Invalid batch time budget')
    if not math.isfinite(sample_interval) or not 0.01 <= sample_interval <= 1:
        raise ValueError('Invalid RSS interval')
    if mode == 'controlled' and (urlsplit(settings.base_url).hostname not in {'127.0.0.1', 'localhost', '::1'}
            or controlled_delay_ms is None or not math.isfinite(controlled_delay_ms) or controlled_delay_ms < 0):
        raise ValueError('Controlled mode needs a declared delay and a loopback service')
    questions = seed_questions(questions_path)
    if not Path(archive).is_file() or Path(output).suffix.lower() != '.json':
        raise ValueError('Expected an existing corpus archive and JSON output')
    if Path(output).resolve() in {Path(questions_path).resolve(), Path(archive).resolve()}:
        raise ValueError('Output must be separate from inputs')
    revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    report = {'task': 'D3-E3', 'schema_version': '1.0', 'mode': mode, 'mode_source': 'caller_declared',
              'live_model_called': mode == 'live', 'provider_identity_verified': False,
              'legal_quality_evaluated': False, 'source_commit': revision,
              'runtime_sha256': {name: digest(ROOT / name) for name in SUBMISSION_FILES},
              'benchmark_sha256': digest(__file__), 'questions_sha256': digest(questions_path),
              'corpus_archive_sha256': digest(archive), 'seed_questions': len(questions),
              'configuration_sha256': configuration_fingerprint(settings),
              'parameters': {'top_k': settings.top_k, 'max_workers': settings.max_workers,
                             'temperature': settings.temperature, 'max_tokens': settings.max_tokens,
                             'max_retries': settings.max_retries, 'batch_timeout_seconds': timeout_seconds},
              'host': {'system': platform.system(), 'release': platform.release(),
                       'machine': platform.machine(), 'logical_cpus': os.cpu_count()},
              'target_limits': {'wall_seconds': 1200, 'processing_seconds': 1170,
                                'finalization_reserve_seconds': 30, 'cpus': 8, 'ram_bytes_decimal': 16_000_000_000},
              'controlled_api': {'declared_delay_ms': controlled_delay_ms,
                                 'delay_source': 'caller_declared; observed HTTP timing reported separately',
                                 'controller_sha256': digest(controller_source) if controller_source else None},
              'cold_definition': 'Fresh interpreter, supervisor and worker; copied flat runtime without bytecode/index caches. '
                                 'OS filesystem/page caches are not flushed.',
              'runs': [], 'started_at_utc': datetime.now(timezone.utc).isoformat()}
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    prefix = uuid.uuid4().hex[:10]
    for index, n in enumerate(sorted(sizes), 1):
        result = run_profile(runtime_root=ROOT, python=python, questions=questions, archive=archive,
                             settings=settings, n=n, run_id=f'cold-{prefix}-{index:02}-n{n}', mode=mode,
                             timeout_seconds=timeout_seconds, sample_interval=sample_interval,
                             revision=revision, artifacts_dir=artifacts_dir)
        report['runs'].append(result)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        print(json.dumps({key: result[key] for key in ('n', 'wall_seconds', 'peak_ram_bytes',
              'calls_completed', 'benchmark_passed')}, ensure_ascii=False), flush=True)
    completed = [r for r in report['runs'] if r['benchmark_passed']]
    report['summary'] = {'all_profiles_passed': len(completed) == len(sizes),
                         'largest_measured_complete_n': max((r['n'] for r in completed), default=None),
                         'unknown_hidden_n': True, 'unbounded_capacity_guaranteed': False,
                         'scaling_between_measured_points': [
                             {'from_n': left['n'], 'to_n': right['n'],
                              'incremental_seconds_per_question': (right['wall_seconds'] - left['wall_seconds']) / (right['n'] - left['n'])}
                             for left, right in zip(completed, completed[1:])]}
    report['limitations'] = [
        'Controlled service latency and completions do not measure DeepSeek inference time or legal quality.',
        'Repeated public seed questions are a scaling workload, not a hidden or independent quality set.',
        'Local hardware and sampled RSS are not an enforced 8-CPU/16-GB platform run.',
        'Telemetry and RSS sampling add overhead. Atomic full CSV/report writes can scale nonlinearly with N.',
        'Longer answers, larger contexts, retries and up to four model calls can exhaust the time budget sooner.',
        'Measured headroom at these N is not a guarantee for an unknown hidden N or API latency.',
    ]
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    return report


def main(argv=None):
    from legal_config import ConfigurationError, Settings

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--questions', type=Path, required=True)
    parser.add_argument('--corpus-archive', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--mode', choices=('controlled', 'live'), required=True)
    parser.add_argument('--sizes', nargs='+', type=int, default=[18, 72, 288])
    parser.add_argument('--timeout-seconds', type=float, default=180)
    parser.add_argument('--sample-interval', type=float, default=0.05)
    parser.add_argument('--controlled-delay-ms', type=float)
    parser.add_argument('--controller-source', type=Path)
    parser.add_argument('--artifacts-dir', type=Path)
    parser.add_argument('--python', default=sys.executable)
    args = parser.parse_args(argv)
    try:
        report = benchmark(questions_path=args.questions, archive=args.corpus_archive, output=args.output,
                           mode=args.mode, settings=Settings.from_env(), sizes=tuple(args.sizes),
                           timeout_seconds=args.timeout_seconds, sample_interval=args.sample_interval,
                           python=args.python, controlled_delay_ms=args.controlled_delay_ms,
                           controller_source=args.controller_source, artifacts_dir=args.artifacts_dir)
    except (OSError, ValueError, ConfigurationError, subprocess.SubprocessError):
        parser.exit(2, 'Замер не завершён: проверьте входы, настройки API, доступ к ps и пути результатов.\n')
    return int(not report['summary']['all_profiles_passed'])


if __name__ == '__main__':
    raise SystemExit(main())
