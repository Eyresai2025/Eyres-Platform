"""Paddle-only process; GPU or CPU selected explicitly by the parent."""
from __future__ import annotations
import json
import os
from pathlib import Path
import sys
import time
import traceback

os.environ.setdefault('PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK', 'True')


def import_runtime(device):
    import paddle
    from paddleocr import TextRecognition
    if device.startswith('gpu') and (not paddle.is_compiled_with_cuda() or not paddle.device.cuda.device_count()):
        raise RuntimeError('Paddle GPU unavailable in this interpreter')
    paddle.set_device(device)
    return paddle, TextRecognition


def main():
    if len(sys.argv) != 2:
        raise SystemExit('Usage: paddle_worker.py DIRECTORY or --check')
    device = os.environ.get('EYRES_PADDLE_DEVICE', 'cpu')
    if sys.argv[1] == '--check':
        paddle, _ = import_runtime(device)
        paddle.utils.run_check()
        print(f'Paddle {device} runtime OK: {paddle.__version__}', flush=True)
        return
    root = Path(sys.argv[1])
    models = {}
    runtime = None
    shutdown = root / 'shutdown.request'
    while root.is_dir() and not shutdown.exists():
        for request in sorted(root.glob('*/request.json')):
            if shutdown.exists():
                return
            job = request.parent
            response = job / 'response.json'
            if response.exists():
                continue

            claimed = request.with_name("request.processing")

            try:
                request.replace(claimed)
            except (FileNotFoundError, PermissionError):
                continue

            try:
                for attempt in range(20):
                    try:
                        data = json.loads(
                            claimed.read_text(encoding="utf-8")
                        )
                        break
                    except PermissionError:
                        if attempt == 19:
                            raise
                        time.sleep(0.05)
                if runtime is None:
                    runtime = import_runtime(device)
                name = data['model']
                if name not in models:
                    models[name] = runtime[1](model_name=name, device=device, enable_mkldnn=False)
                payload = {'ok': True, 'device': device}
                if data['operation'] == 'predict':
                    import numpy as np
                    with np.load(job / 'input.npz', allow_pickle=False) as archive:
                        arrays = [archive[f'arr_{i}'] for i in range(data['count'])]
                    results = list(models[name].predict(input=arrays, batch_size=data['batch_size']))
                    if len(results) != len(arrays):
                        raise RuntimeError(f'Expected {len(arrays)} results, got {len(results)}')
                    records = []
                    for i, result in enumerate(results):
                        try:
                            record = result.json
                            if isinstance(record, str):
                                record = json.loads(record)
                            if not isinstance(record, dict):
                                raise TypeError('Unexpected result JSON type')
                            json.dumps(record, allow_nan=False)
                        except (AttributeError, TypeError, ValueError):
                            path = job / f'result_{i}.json'
                            result.save_to_json(save_path=str(path))
                            record = json.loads(path.read_text(encoding='utf-8'))
                        records.append(record)
                    payload['results'] = records
                elif data['operation'] != 'load':
                    raise ValueError('Unknown operation')
            except Exception:
                payload = {'ok': False, 'error': traceback.format_exc()}
            temp = job / 'response.tmp'
            try:
                temp.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
                temp.replace(response)
            except FileNotFoundError:
                # Parent may have timed out/cleaned up the completed job.
                if job.is_dir():
                    raise
        time.sleep(.005)


if __name__ == '__main__':
    main()
