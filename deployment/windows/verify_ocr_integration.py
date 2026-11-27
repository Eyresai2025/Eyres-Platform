"""Source deployment checks and optional real model smoke test."""
from __future__ import annotations
import argparse
import ast
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', action='store_true', help='Check actual isolated Paddle installation and platform imports.')
    parser.add_argument('--smoke', action='store_true', help='Run real detection and recognition on a synthetic image; first run may download models.')
    parser.add_argument('--image', type=Path, help='Run real OCR on a supplied image instead of the synthetic image.')
    parser.add_argument('--roi', nargs=4, type=int, metavar=('X1', 'Y1', 'X2', 'Y2'), help='ROI in source image pixels.')
    args = parser.parse_args()
    paths = ['pages/ocr/page_qt6.py', 'services/ocr/worker.py', 'services/ocr/engine/core/generalized.py',
             'services/ocr/engine/core/pipeline.py', 'services/ocr/engine/core/paddle_worker.py',
             'services/ocr/engine/core/paddle_bridge.py', 'services/ocr/engine/core/craft_detector.py']
    for filename in paths:
        ast.parse((ROOT / filename).read_text(encoding='utf-8'))
    print('[PASS] Active OCR source syntax')
    shell = (ROOT / 'ui/qt6/shell.py').read_text(encoding='utf-8-sig')
    assert '"ocr": ("pages.ocr.page_qt6", "OCRStudioPageQt6", "ocr_page")' in shell
    print('[PASS] OCR shell registration')
    model = ROOT / 'services/ocr/engine/models/craft_mlt_25k.pth'
    h = hashlib.sha256()
    with model.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    assert h.hexdigest() == '4a5efbfb48b4081100544e75e1e2b57f8de3d84f213004b14b85fd4b3748db17'
    print('[PASS] CRAFT model checksum')
    if args.runtime or args.smoke or args.image:
        import torch
        import torchvision
        import openpyxl
        from PyQt6 import QtCore
        from services.ocr.engine.core.paddle_bridge import recognition_python, worker_environment
        python = recognition_python()
        subprocess.run([str(python), '-I', str(ROOT / 'services/ocr/engine/core/paddle_worker.py'), '--check'],
                       env=worker_environment(python), check=True, timeout=180)
        print(f'[PASS] Platform torch {torch.__version__}; Qt {QtCore.QT_VERSION_STR}; isolated Paddle runtime')
    if args.smoke or args.image:
        import cv2
        import numpy as np
        from services.ocr.engine.core.generalized import GeneralizedOCRPipeline
        from services.ocr.results import read_run_results, write_candidate_workbook
        with tempfile.TemporaryDirectory(prefix='eyres_ocr_smoke_') as temp:
            directory = Path(temp)
            image = args.image.resolve() if args.image else directory / 'sample.png'
            if not args.image:
                im = np.full((130, 500, 3), 255, np.uint8)
                cv2.putText(im, '195/60', (20, 95), cv2.FONT_HERSHEY_SIMPLEX, 2.6, (0, 0, 0), 4)
                cv2.imwrite(str(image), im)
            pipeline = GeneralizedOCRPipeline(model.parent.parent)
            try:
                meta = pipeline.run(image, [tuple(args.roi)] if args.roi else [], directory / 'output', auto_rotate=bool(args.image), save_debug=False)
                result = read_run_results(directory / 'output', meta)
                result['image_name'] = image.name
                write_candidate_workbook(directory / 'output', result)
                print('Readings:', [(r['text'], r['confidence']) for r in result['readings']])
                if not result['readings']:
                    raise RuntimeError('Pipeline returned no readable text. Check input and model logs.')
                print('[PASS] Real OCR produced candidate readings and an Excel workbook; accuracy must be visually verified.')
            finally:
                pipeline.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
