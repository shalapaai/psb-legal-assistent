"""Freeze runtime files from one Git commit and prepare an unsubmitted candidate."""

import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from zoneinfo import ZoneInfo

if __package__:
    from .build_submission import build_submission
    from .check_submission import check_submission
    from .submission_rules import ROOT, SUBMISSION_FILES
else:
    from build_submission import build_submission
    from check_submission import check_submission
    from submission_rules import ROOT, SUBMISSION_FILES


def git(*args: str) -> bytes:
    return subprocess.check_output(['git', '-C', str(ROOT), *args], stderr=subprocess.DEVNULL)


def prepare_submission(revision: str, output_root: Path) -> Path:
    commit = git('rev-parse', '--verify', '--end-of-options', revision + '^{commit}').decode().strip()
    destination = output_root / commit
    if destination.exists():
        raise ValueError('Каталог кандидата уже существует; существующий ZIP не перезаписывается.')
    with tempfile.TemporaryDirectory(prefix='psb-release-') as directory:
        source = Path(directory)
        for name in SUBMISSION_FILES:
            (source / name).write_bytes(git('show', commit + ':' + name))
        package = build_submission(source, source / 'submission.zip')
        checked = check_submission(package)
        digest = hashlib.sha256(package.read_bytes()).hexdigest()
        manifest = {
            'task': 'D2-A3', 'status': 'prepared_not_submitted', 'source_commit': commit,
            'prepared_at_msk': datetime.now(ZoneInfo('Europe/Moscow')).isoformat(timespec='seconds'),
            'artifact': 'submission.zip', 'artifact_sha256': digest,
            'artifact_bytes': package.stat().st_size, 'files': list(checked),
            'checks': {'flat_zip_and_isolated_imports': 'passed'},
            'platform_quota': 'not_checked', 'platform_submission_id': None,
            'platform_result': None, 'live_model_called': False,
        }
        output_root.mkdir(parents=True, exist_ok=True)
        destination.mkdir()
        shutil.copyfile(package, destination / 'submission.zip')
        (destination / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
        (destination / 'submission.zip.sha256').write_text(digest + '  submission.zip\n')
    return destination


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--commit', default='HEAD')
    parser.add_argument('--output-root', type=Path, default=ROOT / 'artifacts/submission')
    args = parser.parse_args()
    try:
        destination = prepare_submission(args.commit, args.output_root)
    except (ValueError, OSError, subprocess.CalledProcessError):
        parser.exit(1, 'Не удалось подготовить кандидат: проверьте commit, зависимости и каталог результата.\n')
    print(destination)
    print('Кандидат не отправлен. Квота и результат платформы не проверены.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
