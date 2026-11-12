"""Root platform entry point: DATA_DIR inputs to UTF-8 submission.csv in cwd."""

import argparse
import os
from pathlib import Path
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='ПСБ: questions.csv + база знаний → submission.csv')
    parser.add_argument('--data-dir', type=Path, help='Каталог входов; по умолчанию DATA_DIR или data')
    parser.add_argument('--output', type=Path, default=Path('submission.csv'), help='Выходной CSV в cwd')
    from legal_batch import DEFAULT_BATCH_TIMEOUT_SECONDS, run_batch
    parser.add_argument('--timeout-seconds', type=float, default=DEFAULT_BATCH_TIMEOUT_SECONDS,
                        help='Общий бюджет batch: больше 0, не более 1170 секунд; 30 секунд оставлены на завершение')
    parser.add_argument('--report', type=Path, help='Отдельный JSON технического отчёта; не CSV')
    parser.add_argument('--run-mode', choices=('unverified', 'synthetic', 'live'), default='unverified')
    parser.add_argument('--revision', help='Полный Git hash, явно указанный автором прогона')
    args = parser.parse_args(argv)

    data_dir = args.data_dir or Path(os.environ.get('DATA_DIR') or 'data')
    try:
        count = run_batch(data_dir, args.output, timeout_seconds=args.timeout_seconds,
                          report_path=args.report, run_mode=args.run_mode, revision=args.revision)
    except Exception:
        # Configuration, input and infrastructure failures must not leak values.
        print('Batch не выполнен: проверьте questions.csv, архив базы, env и доступ к выходному каталогу.',
              file=sys.stderr)
        return 2
    print(f'CSV записан: {count} ответов.', file=sys.stderr)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
