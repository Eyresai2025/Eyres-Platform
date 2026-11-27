"""Dry-run by default; move generated clutter to an external quarantine.
Run only with EYRES closed. No application code or active data is removed.
"""
from __future__ import annotations
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import stat
from datetime import datetime

ROOT = Path(__file__).resolve().parents[1]
SKIP = {'.git', '.venv', 'venv', 'eyres_env', 'ai_env', '.ocr_venv', '.ocr_gpu_venv', 'node_modules', 'captures', 'media', 'runs', 'outputs', 'data', 'dist', 'build', 'logs', 'detectron2_repo'}
CACHE = {'__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache'}
EXPECTED = '4a5efbfb48b4081100544e75e1e2b57f8de3d84f213004b14b85fd4b3748db17'


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as file:
        for block in iter(lambda: file.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def is_link(path):
    return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def candidates(root):
    for directory, dirs, files in os.walk(root, followlinks=False):
        here = Path(directory)
        for name in list(dirs):
            path = here / name
            if name.lower() in SKIP or is_link(path) or (path / 'pyvenv.cfg').is_file() or getattr(path, 'is_junction', lambda: False)():
                dirs.remove(name)
            elif name in CACHE:
                dirs.remove(name)
                yield path
        for name in files:
            path = here / name
            if name.endswith(('.pyc', '.pyo')) and not is_link(path):
                yield path
    backup = root / 'ui/qt6/shell.py.before_ocr.bak'
    if backup.is_file() and not backup.is_symlink() and (root / 'ui/qt6/shell.py').is_file():
        yield backup
    temp = root / 'ocr_engine/models_placeholder.tmp'
    canonical = root / 'services/ocr/engine/models/craft_mlt_25k.pth'
    if temp.is_file() and canonical.is_file() and not temp.is_symlink() and not canonical.is_symlink():
        if digest(temp) == digest(canonical) == EXPECTED:
            yield temp


def size(path):
    if path.is_file():
        return path.stat().st_size
    return sum(p.stat().st_size for p in path.rglob('*') if p.is_file() and not p.is_symlink())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Move listed items to a sibling quarantine folder')
    args = parser.parse_args()
    items = sorted(set(candidates(ROOT)))
    print(f'Project: {ROOT}')
    for path in items:
        print(f'{size(path):>12,} bytes  {path.relative_to(ROOT)}')
    print(f'Total: {len(items)} entries, {sum(map(size, items))/1024**2:.2f} MiB')
    if not args.apply:
        print('Preview only. No files changed. Close EYRES before running with --apply.')
        return
    quarantine = ROOT.parent / (ROOT.name + '_cleanup_backup_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
    failures = []
    for path in items:
        try:
            dest = quarantine / path.relative_to(ROOT)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(path), str(dest))
        except OSError as exc:
            failures.append(path)
            print(f'SKIPPED {path}: {exc}')
    print(f'Quarantine: {quarantine}')
    print(f'Moved {len(items)-len(failures)} entries; skipped {len(failures)}. Restore by copying contents back.')
    if failures:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
