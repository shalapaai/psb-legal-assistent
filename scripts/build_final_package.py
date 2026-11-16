"""Build the final-project bundle, distinct from the flat scoring submission."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/final/psb-final-project.zip')
    args = parser.parse_args()
    tracked = subprocess.check_output(['git', 'ls-files', '-z'], cwd=ROOT).decode().split('\0')
    names = {name for name in tracked if name}
    names.update({'docs/final-delivery.md', 'scripts/build_final_package.py'})
    payload = {}
    for name in sorted(names):
        path = ROOT / name
        if not path.is_file():
            continue
        if path.is_symlink() or any(p in {'.git', '.venv', 'node_modules', 'artifacts'} for p in path.relative_to(ROOT).parts):
            raise ValueError(f'Unexpected source file: {name}')
        if path.name.startswith('.env') and path.name != '.env.example':
            raise ValueError('Working environment files cannot be packaged')
        payload[name] = path.read_bytes()
    payload['final-checks.json'] = (ROOT / 'artifacts/final/final-checks.json').read_bytes()
    for name in ('psb-presentation-final.pdf', 'psb-presentation-final.pptx'):
        payload['presentation/' + name] = (ROOT / 'artifacts/final' / name).read_bytes()
    for name in ('README.md', 'Dockerfile', 'compose.yaml', '.dockerignore', '.env.example',
                 'frontend/package-lock.json', 'docs/materials/knowledge-base.zip'):
        if name not in payload:
            raise ValueError(f'Required file missing: {name}')
    if not payload['presentation/psb-presentation-final.pdf'].startswith(b'%PDF-'):
        raise ValueError('Presentation PDF is invalid')
    # Do not print values. Check known local credentials against every packaged file.
    credentials = {v.encode() for k, v in os.environ.items()
                   if any(word in k.upper() for word in ('API_KEY', 'TOKEN', 'PASSWORD')) and len(v) >= 12}
    local_env = ROOT / '.env'
    if local_env.exists():
        for line in local_env.read_text().splitlines():
            if '=' not in line or line.lstrip().startswith('#'):
                continue
            key, value = line.split('=', 1)
            value = value.strip().strip('\"\'')
            if any(word in key.upper() for word in ('API_KEY', 'TOKEN', 'PASSWORD')) and len(value) >= 12:
                credentials.add(value.encode())
    for name, content in payload.items():
        if any(secret in content for secret in credentials):
            raise ValueError(f'Local credential detected in {name}; bundle not written')
    manifest = {
        'format': 'final-project-not-scoring-submission',
        'source_base_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT).decode().strip(),
        'source_includes_uncommitted_changes': bool(subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT)),
        'files': {name: {'bytes': len(content), 'sha256': hashlib.sha256(content).hexdigest()}
                  for name, content in sorted(payload.items())},
        'excluded': ['.git', '.env', 'node_modules', '.venv', 'build outputs', 'local reports'],
        'external_llm_checked_for_this_bundle': False,
    }
    payload['manifest.json'] = (json.dumps(manifest, ensure_ascii=False, indent=2) + '\n').encode()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(args.output, 'w', ZIP_DEFLATED) as archive:
        for name, content in sorted(payload.items()):
            archive.writestr('psb-legal-assistent/' + name, content)
    with ZipFile(args.output) as archive:
        if archive.testzip() is not None:
            raise ValueError('ZIP integrity check failed')
        for name, expected in manifest['files'].items():
            content = archive.read('psb-legal-assistent/' + name)
            if hashlib.sha256(content).hexdigest() != expected['sha256']:
                raise ValueError('ZIP manifest mismatch')
    digest = hashlib.sha256(args.output.read_bytes()).hexdigest()
    args.output.with_suffix('.sha256').write_text(f'{digest}  {args.output.name}\n')
    print(f'Created {args.output}: {len(payload)} files, {args.output.stat().st_size} bytes')
    print(f'SHA-256: {digest}')


if __name__ == '__main__':
    main()
