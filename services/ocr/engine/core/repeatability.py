"""Compare two completed runs without depending on run-specific elapsed times or paths."""
from pathlib import Path
import json
import hashlib


def sha_file(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(1024*1024), b''):
            h.update(block)
    return h.hexdigest()


def compare_runs(first: Path, second: Path):
    first, second = Path(first), Path(second)
    for p in (first, second):
        if not (p / 'run_manifest.json').is_file():
            raise FileNotFoundError(f'Missing run_manifest.json: {p}')
    a = json.loads((first / 'run_manifest.json').read_text(encoding='utf-8'))
    b = json.loads((second / 'run_manifest.json').read_text(encoding='utf-8'))
    keys = ['input_sha256', 'craft_sha256', 'rois', 'profile', 'craft_device', 'keep_exif', 'crops']
    config_differences = [key for key in keys if a.get(key) != b.get(key)]

    def snapshots(folder):
        records = {}
        # Compare all meaningful outputs except timing and display images (JPEG text
        # overlay appearance can be tested separately with the exact digest below).
        for p in sorted(folder.rglob('*')):
            if not p.is_file() or p.name == 'run_manifest.json':
                continue
            rel = p.relative_to(folder).as_posix()
            if p.name.endswith('_ocr.json'):
                data = json.loads(p.read_text(encoding='utf-8'))
                # Native save_to_json usually includes variable input path metadata.
                # Keep all recognized content, but normalize source paths.
                def normalize(o):
                    if isinstance(o, dict):
                        return {k: normalize(v) for k, v in o.items()
                                if k not in ('input_path', 'save_path', 'image_path')}
                    if isinstance(o, list): return [normalize(v) for v in o]
                    return o
                records[rel] = normalize(data)
            elif p.suffix.lower() == '.json':
                records[rel] = json.loads(p.read_text(encoding='utf-8'))
            elif p.suffix.lower() == '.xlsx':
                import openpyxl
                wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
                records[rel] = [[list(row) for row in sheet.values] for sheet in wb.worksheets]
                wb.close()
            else:
                records[rel] = sha_file(p)
        return records

    one, two = snapshots(first), snapshots(second)
    changed = [name for name in sorted(one.keys() | two.keys()) if one.get(name) != two.get(name)]
    return {'match': not config_differences and not changed,
            'config_differences': config_differences, 'different_outputs': changed,
            'files_a': len(one), 'files_b': len(two)}
