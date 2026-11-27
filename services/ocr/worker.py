from __future__ import annotations

import atexit
import hashlib
import threading
import time
import traceback
from uuid import uuid4
from pathlib import Path
from typing import Any

from PyQt6 import QtCore

from services.ocr.model_store import ensure_craft_model, shared_ocr_dir
from services.ocr.results import read_run_results, write_candidate_workbook


SUPPORTED_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}


def output_dir_for_image(output_root: Path, image_path: Path) -> Path:
    digest = hashlib.sha256(str(image_path.resolve()).encode("utf-8")).hexdigest()[:8]
    return Path(output_root) / f"{image_path.stem}_{digest}_generalized"


# Serialize use of the cached pipeline; a Qt worker is created per inspection.
_pipeline_lock = threading.RLock()
_cached_pipeline = None


def release_ocr_models():
    global _cached_pipeline
    with _pipeline_lock:
        if _cached_pipeline is not None:
            try:
                _cached_pipeline.close()
            finally:
                _cached_pipeline = None


atexit.register(release_ocr_models)


class OCRWorker(QtCore.QThread):
    log_message = QtCore.pyqtSignal(str)
    progress_changed = QtCore.pyqtSignal(int, int, str)
    image_completed = QtCore.pyqtSignal(object)
    finished_summary = QtCore.pyqtSignal(object)
    failed = QtCore.pyqtSignal(str)

    def __init__(
        self,
        jobs: list[dict[str, Any]],
        output_root: Path,
        settings: dict[str, Any],
        parent=None,
    ):
        super().__init__(parent)
        self.jobs = list(jobs)
        self.output_root = Path(output_root)
        self.settings = dict(settings)

    def run(self):
        global _cached_pipeline
        _pipeline_lock.acquire()
        processed = 0
        skipped = 0
        cancelled = False
        pipeline = None
        try:

            self.output_root.mkdir(parents=True, exist_ok=True)
            self.progress_changed.emit(0, len(self.jobs), "Preparing OCR models…")
            start = time.perf_counter()
            if _cached_pipeline is None:
                ensure_craft_model(allow_download=True, log=self.log_message.emit)
                from services.ocr.engine.core.generalized import GeneralizedOCRPipeline
                pipeline = GeneralizedOCRPipeline(shared_ocr_dir(), log=self.log_message.emit)
                _cached_pipeline = pipeline
                pipeline.load()
            else:
                pipeline = _cached_pipeline
                pipeline.log = self.log_message.emit
                pipeline.recognition.log = self.log_message.emit
                pipeline.net.log = self.log_message.emit
                self.log_message.emit('Reusing loaded OCR models.')
            self.log_message.emit(f'OCR ready: CRAFT {pipeline.device}, Paddle {pipeline.recognition.device} ({time.perf_counter()-start:.2f}s setup).')
            run_root = self.output_root / ("run_" + uuid4().hex[:12])

            for index, job in enumerate(self.jobs, start=1):
                if self.isInterruptionRequested():
                    cancelled = True
                    break

                image_path = Path(job["path"])
                rois = list(job.get("rois") or [])
                if not self.settings.get("whole_image", False) and not rois:
                    skipped += 1
                    self.log_message.emit(f"SKIPPED: no ROI selected for {image_path.name}")
                    self.progress_changed.emit(index, len(self.jobs), f"Skipped {image_path.name}: no ROI")
                    continue

                self.log_message.emit(f"[{index}/{len(self.jobs)}] Processing {image_path.name}")
                output_dir = output_dir_for_image(run_root, image_path)
                image_start = time.perf_counter()
                meta = pipeline.run(
                    image_path,
                    [] if self.settings.get("whole_image", False) else rois,
                    output_dir,
                    keep_exif=True,
                    save_debug=bool(self.settings.get("save_debug", True)),
                    auto_rotate=bool(self.settings.get("auto_rotate", True)),
                    tiled=bool(self.settings.get("tile_large", True)),
                )
                result = read_run_results(output_dir, meta)
                result["image_path"] = str(image_path.resolve())
                result["image_name"] = image_path.name
                result["workbook_path"] = str(write_candidate_workbook(output_dir, result))
                timings = meta.get("elapsed_seconds", {})
                self.log_message.emit("Timing: " + ", ".join(f"{key}={value:.3f}s" for key, value in timings.items()) + f"; image + export={time.perf_counter()-image_start:.3f}s; Paddle={meta.get('paddle_devices_used')}")
                self.image_completed.emit(result)
                processed += 1
                self.progress_changed.emit(index, len(self.jobs), f"Completed {image_path.name}")
                self.log_message.emit(
                    f"Done: {meta.get('crops', 0)} detected crop(s), "
                    f"{len(result['readings'])} displayed reading(s). Output: {output_dir}"
                )

            cancelled = cancelled or (self.isInterruptionRequested() and processed + skipped < len(self.jobs))
            self.finished_summary.emit({
                "processed": processed,
                "skipped": skipped,
                "cancelled": cancelled,
                "total": len(self.jobs),
            })
        except Exception:
            self.failed.emit(traceback.format_exc())
            release_ocr_models()
        finally:
            # Avoid retaining Qt signal objects from a finished/deleted worker.
            if _cached_pipeline is not None:
                _cached_pipeline.log = print
                _cached_pipeline.recognition.log = print
                _cached_pipeline.net.log = print
            _pipeline_lock.release()
