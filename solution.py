"""Root platform entry point: DATA_DIR inputs to UTF-8 submission.csv in cwd."""

import argparse
import os
from pathlib import Path
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='ПСБ: questions.csv + база знаний → submission.csv')
    parser.add_argument('--data-dir', type=Path, help='Каталог входов; по умолчанию DATA_DIR или data')
    parser.add_argument('--output', type=Path, default=Path('submission.csv'), help='Выходной CSV в cwd')
    args = parser.parse_args(argv)
    from legal_batch import run_batch

    data_dir = args.data_dir or Path(os.environ.get('DATA_DIR') or 'data')
    try:
        count = run_batch(data_dir, args.output)
    except Exception:
        # Configuration, input and infrastructure failures must not leak values.
        print('Batch не выполнен: проверьте questions.csv, архив базы, env и доступ к выходному каталогу.',
              file=sys.stderr)
        return 2
    print(f'CSV записан: {count} ответов.', file=sys.stderr)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
