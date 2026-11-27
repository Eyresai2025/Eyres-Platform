"""Standalone CRAFT-only compatibility entrypoint."""
import json
import sys
import traceback
from pathlib import Path


def main():
    if len(sys.argv) != 4:
        raise SystemExit('Usage: craft_worker.py IMAGE MODEL OUTPUT_JSON')
    output = Path(sys.argv[3])
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
        import cv2
        import numpy as np
        from services.ocr.engine.core.craft_detector import CraftDetector
        from services.ocr.engine.core.pipeline import PROFILE
        image = cv2.imdecode(np.fromfile(sys.argv[1], dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError('Could not decode image')
        detector = CraftDetector(sys.argv[2], PROFILE)
        boxes = detector.detect(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
        payload = {'ok': True, 'boxes': [box.tolist() for box in boxes], 'device': str(detector.device)}
    except Exception:
        payload = {'ok': False, 'error': traceback.format_exc()}
    output.write_text(json.dumps(payload), encoding='utf-8')
    return 0 if payload['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
