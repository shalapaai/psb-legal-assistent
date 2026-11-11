"""Root batch entry point. CSV processing is implemented in D2-A1."""

import argparse
import sys

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="ПСБ: каркас batch-входа. Чтение DATA_DIR и запись submission.csv — D2-A1."
    )
    parser.parse_args(argv)
    print(
        "Решение пока не готово к сабмиту: чтение вопросов и общий движок "
        "ещё не подключены к batch-входу (D2-A1).",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
