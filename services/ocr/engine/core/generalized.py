"""Opt-in generalized OCR profile. Uses the isolated recognition runtime and shared CRAFT detector.

No tyre labels, ROI coordinates, or vocabulary are hard-coded.
"""
from __future__ import annotations
import json
import shutil
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from .pipeline import OCRPipeline, PROFILE, sha256
from .st_apo_restich import run_restitch

ORIENTATIONS = (0, 90, 180, 270)


def rotated(img, angle):
    return {0: lambda x: x, 90: lambda x: cv2.rotate(x, cv2.ROTATE_90_CLOCKWISE),
            180: lambda x: cv2.rotate(x, cv2.ROTATE_180),
            270: lambda x: cv2.rotate(x, cv2.ROTATE_90_COUNTERCLOCKWISE)}[angle](img)


def starts(length, tile, overlap):
    if length <= tile:
        return [0]
    step = tile - overlap
    positions = list(range(0, length - tile + 1, step))
    last = length - tile
    if positions[-1] != last:
        positions.append(last)
    return positions


def box_iou(a, b):
    x1 = max(a[0], b[0]); y1 = max(a[1], b[1])
    x2 = min(a[2], b[2]); y2 = min(a[3], b[3])
    overlap = max(0, x2 - x1) * max(0, y2 - y1)
    if not overlap: return 0.0
    aa = (a[2] - a[0]) * (a[3] - a[1]); bb = (b[2] - b[0]) * (b[3] - b[1])
    return overlap / max(1, aa + bb - overlap)




def unrotate_points(points, angle, width, height):
    """Map polygon from right-angle rotated image back to original ROI pixels."""
    pts = np.asarray(points, dtype=np.float32).copy()
    x, y = pts[..., 0].copy(), pts[..., 1].copy()
    if angle == 90:
        pts[..., 0], pts[..., 1] = y, height - x
    elif angle == 180:
        pts[..., 0], pts[..., 1] = width - x, height - y
    elif angle == 270:
        pts[..., 0], pts[..., 1] = width - y, x
    return pts


def padded_crop(rgb, box, padding_frac=0.12, minimum_padding=6):
    """Preserve edge characters when extracting detected text (no image enhancement)."""
    h, w = rgb.shape[:2]
    x, y, bw, bh = cv2.boundingRect(np.asarray(box, dtype=np.int32))
    px = max(minimum_padding, round(bw * padding_frac))
    py = max(minimum_padding, round(bh * padding_frac))
    a, b, c, d = max(0, x-px), max(0, y-py), min(w, x+bw+px), min(h, y+bh+py)
    return rgb[b:d, a:c]



def rectify_text_polygon(rgb, polygon, padding_fraction=0.10):
    """Perspective-rectify a four-corner CRAFT quadrilateral.

    The outer ROI and original image coordinates remain unchanged. This is a
    recognition-only crop, and its result is checked against the legacy crop.
    """
    pts = np.asarray(polygon, dtype=np.float32)
    if pts.shape != (4, 2) or not np.isfinite(pts).all():
        return None
    # Deterministic corner order: top-left, top-right, bottom-right, bottom-left.
    sums = pts.sum(axis=1)
    diffs = np.diff(pts, axis=1).reshape(-1)
    ids = [int(np.argmin(sums)), int(np.argmin(diffs)),
           int(np.argmax(sums)), int(np.argmax(diffs))]
    if len(set(ids)) != 4:
        return None
    q = pts[ids]
    top = np.linalg.norm(q[1] - q[0]); bottom = np.linalg.norm(q[2] - q[3])
    left = np.linalg.norm(q[3] - q[0]); right = np.linalg.norm(q[2] - q[1])
    width = int(round(max(top, bottom)))
    height = int(round(max(left, right)))
    if width < 8 or height < 8 or width * height > 8_000_000:
        return None
    dest = np.array([[0, 0], [width-1, 0], [width-1, height-1], [0, height-1]], dtype=np.float32)
    matrix = cv2.getPerspectiveTransform(q, dest)
    crop = cv2.warpPerspective(rgb, matrix, (width, height),
                               flags=cv2.INTER_LINEAR,
                               borderMode=cv2.BORDER_REPLICATE)
    # This padding is AFTER rectification, so no first/last character is clipped.
    pad_x = max(4, int(round(width * padding_fraction)))
    pad_y = max(4, int(round(height * padding_fraction)))
    return cv2.copyMakeBorder(crop, pad_y, pad_y, pad_x, pad_x,
                              cv2.BORDER_REPLICATE)


def compare_crop_readings(legacy, rectified):
    """Do not change a single symbol silently; prefer agreement, otherwise review."""
    a = str(legacy.get('text') or '').strip()
    b = str(rectified.get('text') or '').strip()
    if not b:
        legacy['crop_crosscheck'] = {'status': 'no_rectified_reading', 'text': b}
        return legacy
    if a == b:
        legacy['crop_crosscheck'] = {'status': 'agrees', 'text': b}
        return legacy
    legacy['review_required'] = True
    reason = 'Perspective-rectified and original crops disagree'
    legacy['review_reason'] = (legacy.get('review_reason', '') + '; ' + reason).strip('; ')
    legacy['crop_crosscheck'] = {'status': 'disagrees', 'text': b,
                                  'original_text': a}
    return legacy

def candidate_rank(item):
    """Stable heuristic; raw score retained in JSON, never displayed in GUI."""
    text = item.get('text', '').strip()
    if not text:
        return -1
    score = float(item.get('confidence', 0.0))
    # Favor sufficiently legible multi-character readings over single glyphs,
    # without treating confidence as proof of correctness.
    return score * (0.7 + 0.3 * min(len(text), 12) / 12)

def region_bounds(item):
    poly = item.get('polygon')
    if not poly:
        return None
    p = np.asarray(poly, dtype=float)
    return (float(p[:, 0].min()), float(p[:, 1].min()),
            float(p[:, 0].max()), float(p[:, 1].max()))


def containment(a, b):
    if a is None or b is None:
        return 0.0
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    overlap = max(0, x2-x1) * max(0, y2-y1)
    smaller = min(max(0, a[2]-a[0]) * max(0, a[3]-a[1]),
                  max(0, b[2]-b[0]) * max(0, b[3]-b[1]))
    return overlap / smaller if smaller else 0.0


def suppress_repeated_readings(readings):
    """Hide overlapping duplicate/fragments, retaining all candidates in JSON.

    Don't suppress identical text in different image regions or spatially
    distinct characters. A complete ROI candidate is evaluated separately.
    """
    for r in readings:
        r.setdefault('display', True)
    for roi_id in sorted({r.get('roi_id') for r in readings}):
        entries = [r for r in readings if r.get('roi_id') == roi_id
                   and r.get('text') and r.get('display', True)
                   and r.get('source') != 'Complete ROI recognition']
        # Prefer more complete readings in near-identical locations.
        entries.sort(key=lambda r: (-len(r['text'].strip()), -candidate_rank(r),
                                    str(r.get('crop', ''))))
        kept = []
        for item in entries:
            txt = item['text'].strip().casefold()
            bounds = region_bounds(item)
            duplicate = False
            for previous in kept:
                other = previous['text'].strip().casefold()
                vicinity = containment(bounds, region_bounds(previous))
                # Spatial overlap AND matching/sub-string output: prevents
                # erroneously removing characters that form distinct words.
                if vicinity >= 0.60 and (txt == other or txt in other):
                    duplicate = True
                    break
            if duplicate:
                item['display'] = False
                item['suppression_reason'] = 'Overlapping duplicate/fragment'
            else:
                kept.append(item)
    return readings


def payload_from_json(path):
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict): return {}, data
    item = data.get('res', data)
    return item if isinstance(item, dict) else {}, data


class GeneralizedOCRPipeline(OCRPipeline):
    # Secondary model is a cross-check, never an automatic correction.
    SECONDARY_NAME = 'PP-OCRv5_server_rec'

    def __init__(self, root, log=print):
        super().__init__(root, log=log)
        self.secondary_ocr = None
        self.secondary_error = None
        self.secondary_attempted = False

    def close(self):
        super().close()
        self.secondary_ocr = None
        self.secondary_error = None
        self.secondary_attempted = False

    def load_secondary(self):
        if self.secondary_attempted:
            return self.secondary_ocr
        self.secondary_attempted = True
        try:
            self.log('Loading secondary recognition model (first run may download weights)...')
            self.secondary_ocr = self.recognition.model(self.SECONDARY_NAME)
            self.log('Secondary recognition model loaded.')
        except Exception as exc:
            self.secondary_error = str(exc)
            self.log('Secondary model unavailable; keeping primary reading for manual review: ' + str(exc))
        return self.secondary_ocr

    @staticmethod
    def recognize_secondary(model, trial):
        """Use PaddleOCR's result JSON interface without changing primary-model files."""
        results = model.predict(input=trial)
        if not results:
            return {'text': '', 'confidence': 0.0}
        record = results[0].record
        fields = record.get('res', record)
        return {'text': str(fields.get('rec_text') or '').strip(),
                'confidence': float(fields.get('rec_score') or 0.0)}

    def detect_tiled(self, rgb, tile_size=1600, overlap=160, tiled=True):
        h, w = rgb.shape[:2]
        if not tiled or (w <= tile_size and h <= tile_size):
            return self.detect(rgb)
        detections = []
        for top in starts(h, tile_size, overlap):
            for left in starts(w, tile_size, overlap):
                tile = rgb[top: min(h, top + tile_size), left: min(w, left + tile_size)]
                for box in self.detect(tile):
                    shifted = np.asarray(box, dtype=np.float32) + np.array([left, top], dtype=np.float32)
                    x, y, bw, bh = cv2.boundingRect(shifted.astype(np.int32))
                    detections.append((x, y, x + bw, y + bh, shifted))
        # Deterministic overlap suppression for duplicate tile detections.
        # Boxes that merely touch stay separate. Highest-area boxes first.
        detections.sort(key=lambda b: (-(b[2]-b[0]) * (b[3]-b[1]), b[1], b[0]))
        selected = []
        for d in detections:
            if all(box_iou(d[:4], other[:4]) < 0.50 for other in selected):
                selected.append(d)
        return [d[4] for d in sorted(selected, key=lambda b: (b[1] // 35, b[1], b[0]))]

    def detect_rotated(self, rgb, tiled=True):
        """Detect on 0/90/180/270 degree views; merge duplicate original-coordinate regions."""
        h, w = rgb.shape[:2]
        proposals = []
        for angle in ORIENTATIONS:
            trial = rotated(rgb, angle)
            for polygon in self.detect_tiled(trial, tiled=tiled):
                original = unrotate_points(polygon, angle, w, h)
                original[:, 0] = np.clip(original[:, 0], 0, w)
                original[:, 1] = np.clip(original[:, 1], 0, h)
                x, y, bw, bh = cv2.boundingRect(original.astype(np.int32))
                if bw < PROFILE['min_box_w'] or bh < PROFILE['min_box_h']:
                    continue
                proposals.append((x, y, x+bw, y+bh, original, angle))
        proposals.sort(key=lambda r: (-(r[2]-r[0])*(r[3]-r[1]), r[1], r[0], r[5]))
        merged = []
        for proposal in proposals:
            if all(box_iou(proposal[:4], prev[:4]) < 0.45 and
                   containment(proposal[:4], prev[:4]) < 0.88 for prev in merged):
                merged.append(proposal)
        return [(p[4], p[5]) for p in sorted(merged, key=lambda r:(r[1]//35,r[1],r[0],r[5]))]

    def recognize_orientations(self, crop_path, output_json, output_image, enabled=True):
        """Recognize original and luminance-enhanced crops deterministically.

        The primary OCR text is NEVER spell-corrected, concatenated from guesses,
        or replaced with a dictionary word. Variants supply disagreement evidence.
        """
        from .verification import assess_candidates, normalize_candidate

        bgr = cv2.imread(str(crop_path), cv2.IMREAD_COLOR)
        if bgr is None:
            raise OSError(f'Cannot read crop: {crop_path}')
        # Original V9 input stays the primary recognition input.
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
        l, aa, bb = cv2.split(lab)
        contrast = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(l)
        enhanced = cv2.cvtColor(cv2.merge((contrast, aa, bb)), cv2.COLOR_LAB2BGR)
        candidates = []
        trials = [(angle, variant, rotated(array, angle))
                  for angle in (ORIENTATIONS if enabled else (0,))
                  for variant, array in (('original', bgr), ('clahe', enhanced))]
        # Preserve all variants and angles; one batched call instead of 8 requests.
        results = self.ocr.predict(input=[array for _, _, array in trials])
        if len(results) != len(trials):
            raise RuntimeError('Primary OCR batch returned an unexpected result count')
        for (angle, variant, _), res in zip(trials, results):
            fields = res.record.get('res', res.record)
            raw_text = fields.get('rec_text', '')
            text = raw_text.strip() if isinstance(raw_text, str) else str(raw_text or '').strip()
            try:
                score = float(fields.get('rec_score', 0.0))
            except (ValueError, TypeError):
                score = 0.0
            candidates.append({'angle': angle, 'variant': variant, 'text': text,
                               'confidence': score, 'result': res})
        if not candidates:
            return {'text': '', 'confidence': 0., 'orientation': None,
                    'candidates': [], 'review_required': True,
                    'review_reason': 'No readable text'}
        # Preserve the V9-like score/length ranking among ORIGINAL candidates.
        originals = [c for c in candidates if c['variant'] == 'original' and c['text']]
        pool = originals or [c for c in candidates if c['text']]
        if not pool:
            return {'text': '', 'confidence': 0., 'orientation': None,
                    'candidates': [normalize_candidate(c) for c in candidates],
                    'review_required': True, 'review_reason': 'No readable text'}

        def rank(c):
            return c['confidence'] * (0.80 + 0.20 * min(len(c['text']), 8) / 8)
        primary = max(pool, key=lambda c: (rank(c), -c['angle']))
        decision = assess_candidates([normalize_candidate(c) for c in candidates],
                                     primary['angle'], primary['text'], rank(primary))
        # Independent server-model cross-check of the SAME crop and orientation.
        # No dictionary replacements, no automatic model-switching.
        cross_check = {'model': self.SECONDARY_NAME, 'status': 'unavailable',
                       'text': '', 'confidence': None}
        secondary = self.load_secondary()
        if secondary is not None:
            try:
                original_rotated = rotated(bgr, primary['angle'])
                secondary_read = self.recognize_secondary(secondary, original_rotated)
                cross_check.update(secondary_read)
                cross_check['status'] = 'compared' if secondary_read['text'] else 'no_text'
            except Exception as exc:
                cross_check['status'] = 'error'
                cross_check['error'] = str(exc)
        else:
            cross_check['error'] = self.secondary_error or 'Model not loaded'
        if cross_check['status'] == 'compared' and cross_check['text'] != primary['text']:
            decision['review_required'] = True
            reason = 'Primary and secondary OCR models disagree'
            decision['reason'] = (decision['reason'] + '; ' + reason).strip('; ')
        if cross_check['status'] != 'compared':
            decision['review_required'] = True
            reason = 'Independent model cross-check unavailable'
            decision['reason'] = (decision['reason'] + '; ' + reason).strip('; ')
        primary['result'].save_to_json(save_path=str(output_json))
        primary['result'].save_to_img(save_path=str(output_image))
        return {'text': primary['text'], 'confidence': primary['confidence'],
                'orientation': primary['angle'],
                'candidates': [normalize_candidate(c) for c in candidates],
                'review_required': decision['review_required'],
                'review_reason': decision['reason'],
                'verification': decision['verification'],
                'cross_check': cross_check, 'primary_model': PROFILE['ocr_model']}

    def run(self, image_path: Path, rois: list, output_root: Path,
            keep_exif=True, save_debug=True, auto_rotate=True, tiled=True):
        total_start = time.perf_counter()
        self.load()
        self.recognition.devices_used.clear()
        image_path, output_root = Path(image_path), Path(output_root)
        with Image.open(image_path) as inp:
            # For ordinary PNG/line-scan images avoid a second full image copy.
            orientation = inp.getexif().get(274, 1) if keep_exif else 1
            image = ImageOps.exif_transpose(inp) if orientation != 1 else inp
            rgb = np.asarray(image if image.mode in ('L', 'RGB') else image.convert('RGB'))
        decode_s = time.perf_counter() - total_start
        height, width = rgb.shape[:2]
        def rgb_crop(x1, y1, x2, y2):
            crop = rgb[y1:y2, x1:x2]
            return cv2.cvtColor(crop, cv2.COLOR_GRAY2RGB) if crop.ndim == 2 else crop
        if not rois:
            rois = [(0, 0, width, height)]
        output_root.mkdir(parents=True, exist_ok=True)
        for sub in ('cropped_boxes', 'sample_result', 'stitched'):
            shutil.rmtree(output_root / sub, ignore_errors=True)
            (output_root / sub).mkdir()
        crops_dir = output_root / 'cropped_boxes'
        (crops_dir / 'output').mkdir()
        all_boxes = []; used = []; crop_total = 0; roi_records = []
        t0 = time.perf_counter()
        for roi_id, coords in enumerate(rois, 1):
            x1, y1, x2, y2 = map(int, coords)
            x1, x2 = sorted((max(0, min(width, x1)), max(0, min(width, x2))))
            y1, y2 = sorted((max(0, min(height, y1)), max(0, min(height, y2))))
            if x2 <= x1 or y2 <= y1: continue
            used.append([x1, y1, x2, y2]); name = f'roi_{roi_id:02}'
            roi_rgb = rgb_crop(x1, y1, x2, y2)
            Image.fromarray(roi_rgb).save(output_root / (name + '.jpg'))
            detected = self.detect_rotated(roi_rgb, tiled=tiled) if auto_rotate else [(b, 0) for b in self.detect_tiled(roi_rgb, tiled=tiled)]
            roi_records.append({'id': roi_id, 'name': name, 'coordinates': [x1, y1, x2, y2],
                                'detected': 0})
            self.log(f'ROI {roi_id}: CRAFT detected {len(detected)} text region candidates')
            drawing = cv2.cvtColor(roi_rgb, cv2.COLOR_RGB2BGR)
            mapping = {'image': name + '.jpg', 'crops': []}
            for index, (box, detection_angle) in enumerate(detected, 1):
                box = np.asarray(box, dtype=np.float32).astype(np.int32)
                bx, by, bw, bh = cv2.boundingRect(box)
                if bw < PROFILE['min_box_w'] or bh < PROFILE['min_box_h']: continue
                a, b, c, d = max(0, bx), max(0, by), min(drawing.shape[1], bx+bw), min(drawing.shape[0], by+bh)
                if c <= a or d <= b: continue
                crop_name = f'{name}_box{index:03}.jpg'
                padded = padded_crop(roi_rgb, box)
                cv2.imwrite(str(crops_dir / crop_name), cv2.cvtColor(padded, cv2.COLOR_RGB2BGR))
                # An independent rectified crop is used only as recognition evidence.
                # It never changes the CRAFT polygon or original crop.
                rectified = rectify_text_polygon(roi_rgb, box)
                if rectified is not None:
                    cv2.imwrite(str(crops_dir / 'output' / f'{Path(crop_name).stem}_rectified.png'),
                                cv2.cvtColor(rectified, cv2.COLOR_RGB2BGR))
                mapping['crops'].append({'file': crop_name, 'box': box.tolist(), 'index': index, 'detection_angle': detection_angle})
                all_boxes.append({'crop': crop_name, 'polygon': (box + np.array([x1,y1])).tolist()})
                crop_total += 1
                roi_records[-1]['detected'] += 1
                if save_debug:
                    cv2.polylines(drawing, [box.reshape(-1, 1, 2)], True, (0, 255, 0), 2)
                    cv2.putText(drawing, str(index), (bx, max(0,by-5)), cv2.FONT_HERSHEY_SIMPLEX, 0.6,(0,0,255), 1)
            if save_debug:
                cv2.imwrite(str(output_root / 'sample_result' / f'{name}_result.jpg'), drawing)
            (crops_dir / f'{name}_mapping.json').write_text(json.dumps(mapping, indent=2), encoding='utf-8')
        craft_s = time.perf_counter() - t0
        t1 = time.perf_counter()
        readings = []
        coords_by_crop = {b['crop']: b['polygon'] for b in all_boxes}
        for crop_file in sorted(crops_dir.iterdir()):
            if crop_file.suffix.lower() not in ('.jpg', '.jpeg', '.png'): continue
            reading = self.recognize_orientations(crop_file,
                crops_dir / 'output' / f'{crop_file.stem}_ocr.json',
                crops_dir / 'output' / f'{crop_file.stem}_ocr.jpg', enabled=auto_rotate)
            # Independently read the perspective-straightened version.
            # Never overwrite the original reading when even one character differs.
            rect_path = crops_dir / 'output' / f'{crop_file.stem}_rectified.png'
            if rect_path.is_file():
                rect_reading = self.recognize_orientations(
                    rect_path,
                    crops_dir / 'output' / f'{crop_file.stem}_rectified_ocr.json',
                    crops_dir / 'output' / f'{crop_file.stem}_rectified_ocr.jpg',
                    enabled=auto_rotate)
                compare_crop_readings(reading, rect_reading)
                reading['rectified_candidates'] = rect_reading.get('candidates', [])
                # Cross-check material stays on disk but not in the main OCR list.
            reading['crop'] = crop_file.name
            reading['roi_id'] = int(crop_file.stem.split('_')[1])
            reading['source'] = 'CRAFT detected text region'
            reading['polygon'] = coords_by_crop.get(crop_file.name)
            readings.append(reading)
        # Try a union reading for a compact group of fragmentary detections.
        # This does not replace CRAFT or PaddleOCR and is only a candidate:
        # all original detections are retained for repeatability comparisons.
        for roi in roi_records:
            rid = roi['id']
            candidates = [r for r in readings if r.get('roi_id') == rid and r.get('text')]
            if not (2 <= len(candidates) <= 12):
                continue
            bounds = [region_bounds(r) for r in candidates]
            bounds = [b for b in bounds if b is not None]
            if len(bounds) < 2:
                continue
            ux1 = int(min(b[0] for b in bounds)); uy1 = int(min(b[1] for b in bounds))
            ux2 = int(max(b[2] for b in bounds)); uy2 = int(max(b[3] for b in bounds))
            rx1, ry1, rx2, ry2 = roi['coordinates']
            uw, uh = ux2-ux1, uy2-uy1
            # Only group compact regions. Widely spaced independent words
            # should stay separate rather than concatenate unrelated labels.
            total_area = sum((b[2]-b[0])*(b[3]-b[1]) for b in bounds)
            if uw < 15 or uh < 15 or uw > 1800 or uh > 1800:
                continue
            if (uw * uh) > 3.5 * total_area:
                continue
            pad = max(6, round(max(uw, uh) * 0.04))
            ax, ay = max(rx1, ux1-pad), max(ry1, uy1-pad)
            bx, by = min(rx2, ux2+pad), min(ry2, uy2+pad)
            if bx <= ax or by <= ay:
                continue
            fragment = rgb_crop(ax, ay, bx, by)
            group_img = output_root / (roi['name'] + '_group.jpg')
            cv2.imwrite(str(group_img), cv2.cvtColor(fragment, cv2.COLOR_RGB2BGR))
            group = self.recognize_orientations(
                group_img, crops_dir / 'output' / (roi['name'] + '_group_ocr.json'),
                crops_dir / 'output' / (roi['name'] + '_group_ocr.jpg'), enabled=auto_rotate)
            group.update(roi_id=rid, source='Grouped text region', crop=group_img.name,
                         polygon=[[ax,ay],[bx,ay],[bx,by],[ax,by]])
            best = max(candidates, key=candidate_rank)
            if (group.get('text') and len(group['text'].strip()) >= 3 and
                candidate_rank(group) > candidate_rank(best) + 0.045):
                group['display'] = True
                # A grouped hypothesis is not proof; note disagreement for review.
                if any(c.get('text', '').strip() != group['text'].strip() for c in candidates):
                    group['review_required'] = True
                    group['review_reason'] = 'Grouped text differs from detected fragments'
                # Only hide source fragments actually within union region.
                for c in candidates:
                    c['display'] = False
                    c['suppression_reason'] = 'Preferred grouped recognition'
            else:
                group['display'] = False
            readings.append(group)

        # Compare complete-ROI recognition with region-based results for bounded ROIs.
        # Do not feed gigantic whole images to the recognition-only network.
        # Store candidates in the sidecar JSON for inspection but expose only the
        # selected complete-ROI reading when it looks better than fragments.
        for roi in roi_records:
            rx1, ry1, rx2, ry2 = roi['coordinates']
            roi_w, roi_h = rx2-rx1, ry2-ry1
            if roi_w > 2000 or roi_h > 2000:
                continue
            detected_reads = [r for r in readings if r['roi_id'] == roi['id'] and r.get('text') and r.get('display', True)]
            direct_img = output_root / (roi['name'] + '.jpg')
            direct = self.recognize_orientations(
                direct_img, crops_dir / 'output' / (roi['name'] + '_direct_ocr.json'),
                crops_dir / 'output' / (roi['name'] + '_direct_ocr.jpg'), enabled=auto_rotate)
            direct.update(roi_id=roi['id'], source='Complete ROI recognition', crop=direct_img.name,
                          polygon=[[rx1,ry1],[rx2,ry1],[rx2,ry2],[rx1,ry2]])
            if direct.get('text'):
                best_detected = max(detected_reads, key=candidate_rank, default=None)
                if best_detected is None or candidate_rank(direct) > candidate_rank(best_detected) + 0.035:
                    # Keep original detected reads in output JSON for diagnostics,
                    # but suppress competing fragments in the user-facing reading.
                    for record in detected_reads:
                        record['display'] = False
                    direct['display'] = True
                    if any(r.get('text', '').strip() != direct['text'].strip() for r in detected_reads):
                        direct['review_required'] = True
                        direct['review_reason'] = 'Full ROI differs from detected text'
                else:
                    direct['display'] = False
                readings.append(direct)
        suppress_repeated_readings(readings)
        ocr_s = time.perf_counter() - t1
        t2 = time.perf_counter()
        if crop_total:
            run_restitch(str(output_root))  # original supplied grouping logic
        stitch_s = time.perf_counter() - t2
        # JSON suitable for processing without reconstructing Excel strings.
        (output_root / 'readings.json').write_text(json.dumps(readings, indent=2, ensure_ascii=False), encoding='utf-8')
        if save_debug:
            annotated = cv2.cvtColor(rgb, cv2.COLOR_GRAY2BGR if rgb.ndim == 2 else cv2.COLOR_RGB2BGR)
            for r in readings:
                if not r.get('display', True) or not r.get('text'): continue
                poly = r['polygon']
                if not poly: continue
                p = np.asarray(poly, dtype=np.int32)
                cv2.polylines(annotated, [p.reshape((-1,1,2))], True, (0,255,0), 2)
                x, y = np.min(p[:,0]), np.min(p[:,1])
                # Avoid changing OCR data when drawing Unicode-unsupported OpenCV text.
                display = r['text'].encode('ascii', errors='replace').decode('ascii')[:45]
                cv2.putText(annotated, display, (max(0,int(x)), max(15,int(y)-5)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0,0,255), 2)
            cv2.imwrite(str(output_root / 'annotated_full_image.jpg'), annotated)
        meta = dict(input_image=str(image_path.resolve()), input_sha256=sha256(image_path),
                    craft_sha256=sha256(self.model_path), rois=used, profile={**PROFILE, 'mode':'generalized_v2',
                    'auto_rotate':auto_rotate,'tile_large_images':tiled,'tile_size':1600,'tile_overlap':160, 'complete_roi_comparison': True, 'rotated_detection':auto_rotate, 'crop_padding_fraction':0.12, 'readings_postprocess': 'dedup_and_group_v9', 'verification': 'two_model_and_rectified_crop_crosscheck_v12',
                    'secondary_model':self.SECONDARY_NAME, 'ocr_device':self.recognition.device, 'recognition_batch_size_max':8},
                    craft_device=str(self.device), paddle_device=self.recognition.device,
                    paddle_devices_used=sorted(self.recognition.devices_used), keep_exif=keep_exif,
                    elapsed_seconds={'decode':decode_s, 'craft':craft_s, 'ocr':ocr_s, 'stitch':stitch_s, 'total_before_manifest':time.perf_counter()-total_start}, crops=crop_total, roi_details=roi_records)
        (output_root / 'run_manifest.json').write_text(json.dumps(meta,indent=2), encoding='utf-8')
        return meta
