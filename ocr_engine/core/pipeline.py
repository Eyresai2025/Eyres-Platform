"""CRAFT + PaddleOCR + original restitch pipeline, with a fixed compatibility profile."""
from __future__ import annotations
import hashlib
import json
import os
import random
import shutil
import time
from collections import OrderedDict
from pathlib import Path

# These must be set before importing model libraries.
os.environ.setdefault('PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK', 'True')
os.environ.setdefault('CUBLAS_WORKSPACE_CONFIG', ':4096:8')

import cv2
import numpy as np
from PIL import Image, ImageOps

from core import craft_utils, imgproc
from core.craft import CRAFT
from core.st_apo_restich import run_restitch

PROFILE = dict(text_threshold=0.55, low_text=0.25, link_threshold=0.4,
               canvas_size=1600, mag_ratio=1.8, poly=False,
               min_box_w=20, min_box_h=20,
               ocr_model='en_PP-OCRv5_mobile_rec', ocr_device='cpu',
               roi_jpeg_quality=95, output_profile='st_app_compatible_v1')
IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.bmp', '.tif', '.tiff', '.webp'}


def repeatable_mode():
    random.seed(0)
    np.random.seed(0)
    cv2.setNumThreads(1)
    import torch
    torch.manual_seed(0)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(0)
    torch.backends.cudnn.benchmark = False
    torch.backends.cudnn.deterministic = True
    # Deterministic CUDA algorithms may not be available for all operations.
    # warn_only avoids silently changing the model or inference device.
    torch.use_deterministic_algorithms(True, warn_only=True)


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def sort_boxes_reading_order(boxes, vertical_thresh=30):
    annotated = []
    for box in boxes:
        x, y, w, h = cv2.boundingRect(box)
        annotated.append((x, y, box))
    annotated.sort(key=lambda b: b[1])
    rows, current = [], []
    for item in annotated:
        if not current:
            current.append(item)
        elif abs(item[1] - current[0][1]) <= vertical_thresh:
            current.append(item)
        else:
            rows.append(current)
            current = [item]
    if current:
        rows.append(current)
    out = []
    for row in rows:
        row.sort(key=lambda b: b[0])
        out.extend(x[2] for x in row)
    return out


class OCRPipeline:
    def __init__(self, root: Path, log=print):
        self.root = Path(root)
        self.log = log
        self.net = None
        self.ocr = None
        self.device = None
        self.model_path = self.root / 'models' / 'craft_mlt_25k.pth'

    def load(self):
        if self.net is not None:
            return
        if not self.model_path.is_file():
            raise FileNotFoundError('CRAFT weights missing: ' + str(self.model_path) +
                                    '\nCopy your original craft_mlt_25k.pth into models/.')
        import torch
        import paddle
        from paddleocr import TextRecognition
        repeatable_mode()
        self.device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
        self.log(f'CRAFT device: {self.device}; PaddleOCR device: cpu')
        net = CRAFT()
        state = torch.load(str(self.model_path), map_location=self.device, weights_only=True)
        state = OrderedDict((k[7:] if k.startswith('module.') else k, v)
                            for k, v in state.items())
        net.load_state_dict(state)
        self.net = net.to(self.device).eval()
        paddle.set_device('cpu')
        self.ocr = TextRecognition(model_name=PROFILE['ocr_model'], device='cpu')
        self.log('OCR models loaded.')

    def detect(self, rgb):
        import torch
        from torch.autograd import Variable
        resized, ratio, _ = imgproc.resize_aspect_ratio(
            rgb, PROFILE['canvas_size'], interpolation=cv2.INTER_LINEAR,
            mag_ratio=PROFILE['mag_ratio'])
        x = imgproc.normalizeMeanVariance(resized)
        x = Variable(torch.from_numpy(x).permute(2, 0, 1).unsqueeze(0)).to(self.device)
        with torch.inference_mode():
            y, _ = self.net(x)
        textmap = y[0, :, :, 0].detach().cpu().numpy()
        linkmap = y[0, :, :, 1].detach().cpu().numpy()
        boxes, _ = craft_utils.getDetBoxes(
            textmap, linkmap, PROFILE['text_threshold'], PROFILE['link_threshold'],
            PROFILE['low_text'], PROFILE['poly'])
        boxes = craft_utils.adjustResultCoordinates(boxes, 1 / ratio, 1 / ratio)
        return sort_boxes_reading_order(boxes)

    def run(self, image_path: Path, rois: list[tuple[int, int, int, int]], output_root: Path,
            keep_exif=True, save_debug=True):
        """Each ROI is (x1,y1,x2,y2) in ORIGINAL oriented image pixels.

        Output layout retains the naming/encoding/grouping structure of st_app.py.
        """
        self.load()
        image_path, output_root = Path(image_path), Path(output_root)
        with Image.open(image_path) as inp:
            image = ImageOps.exif_transpose(inp) if keep_exif else inp.copy()
            rgb = np.asarray(image.convert('RGB'))
        height, width = rgb.shape[:2]
        if not rois:
            rois = [(0, 0, width, height)]

        # Isolate each run: no stale JSON/crops may influence stitching.
        output_root.mkdir(parents=True, exist_ok=True)
        for sub in ('cropped_boxes', 'sample_result', 'stitched'):
            shutil.rmtree(output_root / sub, ignore_errors=True)
            (output_root / sub).mkdir()
        crops_dir = output_root / 'cropped_boxes'
        (crops_dir / 'output').mkdir()
        saved_crops = 0
        t0 = time.perf_counter()
        used = []
        for roi_id, (x1, y1, x2, y2) in enumerate(rois, 1):
            x1, x2 = sorted((max(0, min(width, int(x1))), max(0, min(width, int(x2)))))
            y1, y2 = sorted((max(0, min(height, int(y1))), max(0, min(height, int(y2)))))
            if x2 <= x1 or y2 <= y1:
                continue
            used.append([x1, y1, x2, y2])
            roi_rgb = rgb[y1:y2, x1:x2]
            name = f'roi_{roi_id:02}'
            Image.fromarray(roi_rgb).save(output_root / f'{name}.jpg')
            boxes = self.detect(roi_rgb)
            roi_bgr = cv2.cvtColor(roi_rgb, cv2.COLOR_RGB2BGR)
            mapping = {'image': f'{name}.jpg', 'crops': []}
            for index, box in enumerate(boxes, 1):
                box = np.asarray(box).astype(np.int32)
                bx, by, bw, bh = cv2.boundingRect(box)
                if bw < PROFILE['min_box_w'] or bh < PROFILE['min_box_h']:
                    continue
                a, b = max(bx, 0), max(by, 0)
                c, d = min(bx + bw, roi_bgr.shape[1]), min(by + bh, roi_bgr.shape[0])
                if c <= a or d <= b:
                    continue
                crop_name = f'{name}_box{index:03}.jpg'
                cv2.imwrite(str(crops_dir / crop_name), roi_bgr[b:d, a:c])
                mapping['crops'].append({'file': crop_name, 'box': box.tolist(), 'index': index})
                saved_crops += 1
                if save_debug:
                    cv2.polylines(roi_bgr, [box.reshape(-1, 1, 2)], True, (0, 255, 0), 2)
                    cv2.putText(roi_bgr, str(index), (bx, max(0, by - 5)),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255), 2)
            if save_debug:
                cv2.imwrite(str(output_root / 'sample_result' / f'{name}_result.jpg'), roi_bgr)
            with open(crops_dir / f'{name}_mapping.json', 'w', encoding='utf-8') as f:
                json.dump(mapping, f, indent=4)
        craft_s = time.perf_counter() - t0
        t1 = time.perf_counter()
        for crop_file in sorted(crops_dir.iterdir()):
            if crop_file.suffix.lower() not in ('.jpg', '.jpeg', '.png'):
                continue
            results = self.ocr.predict(input=str(crop_file))
            if results:
                res = results[0]
                res.save_to_img(save_path=str(crops_dir / 'output' / f'{crop_file.stem}_ocr.jpg'))
                res.save_to_json(save_path=str(crops_dir / 'output' / f'{crop_file.stem}_ocr.json'))
        ocr_s = time.perf_counter() - t1
        t2 = time.perf_counter()
        if saved_crops:
            run_restitch(str(output_root))  # UNMODIFIED supplied restitch implementation
        restitch_s = time.perf_counter() - t2
        meta = dict(input_image=str(image_path.resolve()), input_sha256=sha256(image_path),
                    craft_sha256=sha256(self.model_path), rois=used, profile=PROFILE,
                    craft_device=str(self.device), keep_exif=keep_exif,
                    elapsed_seconds={'craft': craft_s, 'ocr': ocr_s, 'stitch': restitch_s},
                    crops=saved_crops)
        with open(output_root / 'run_manifest.json', 'w', encoding='utf-8') as f:
            json.dump(meta, f, indent=2)
        return meta
