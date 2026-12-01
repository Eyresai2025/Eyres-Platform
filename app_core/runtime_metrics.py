"""Bounded, best-effort runtime telemetry; never controls inspection decisions."""
from __future__ import annotations

import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import shutil
import sys
import threading
import time
from datetime import datetime, timezone


_stage_lock = threading.Lock()
_stage_stats = {}
_STAGE_NAMES = frozenset({"live_inference", "live_storage"})


def timed_call(stage, operation, *args):
    """Collect bounded per-stage aggregates without retaining images or errors."""
    if stage not in _STAGE_NAMES:
        raise ValueError("Unknown performance stage")
    start = time.perf_counter()
    ok = False
    try:
        result = operation(*args)
        ok = True
        return result
    finally:
        elapsed_ms = (time.perf_counter() - start) * 1000
        with _stage_lock:
            stats = _stage_stats.setdefault(stage, {"calls": 0, "errors": 0, "total_ms": 0.0, "max_ms": 0.0})
            stats["calls"] += 1
            stats["errors"] += int(not ok)
            stats["total_ms"] += elapsed_ms
            stats["max_ms"] = max(stats["max_ms"], elapsed_ms)


def stage_snapshot():
    with _stage_lock:
        return {name: dict(stats, mean_ms=stats["total_ms"] / stats["calls"])
                for name, stats in _stage_stats.items()}


def snapshot(process, data_dir):
    row = {"timestamp_utc": datetime.now(timezone.utc).isoformat(),
           "rss_bytes": process.memory_info().rss,
           "cpu_percent": process.cpu_percent(None),
           "threads": process.num_threads(),
           "disk_free_bytes": shutil.disk_usage(data_dir).free,
           "stages": stage_snapshot()}
    # Never import Torch or initialize CUDA solely for monitoring.
    torch = sys.modules.get("torch")
    try:
        if torch is not None and torch.cuda.is_initialized():
            row["gpu_allocator"] = [
                {"device": i, "allocated_bytes": torch.cuda.memory_allocated(i),
                 "reserved_bytes": torch.cuda.memory_reserved(i)}
                for i in range(torch.cuda.device_count())]
    except Exception:
        pass
    return row


class RuntimeMonitor:
    def __init__(self, log_dir, data_dir, interval=10, max_bytes=2*1024*1024, backups=3):
        if interval <= 0 or max_bytes <= 0 or backups < 1:
            raise ValueError("Invalid monitoring limits")
        self.log_dir, self.data_dir = Path(log_dir), Path(data_dir)
        self.interval, self.max_bytes, self.backups = interval, max_bytes, backups
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="eyres-metrics", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)

    def _run(self):
        handler = None
        try:
            import psutil
            self.log_dir.mkdir(parents=True, exist_ok=True)
            self.data_dir.mkdir(parents=True, exist_ok=True)
            # Per-process file avoids rotation conflicts across instances.
            handler = RotatingFileHandler(self.log_dir / f"runtime_metrics_{os.getpid()}.jsonl",
                                          maxBytes=self.max_bytes, backupCount=self.backups,
                                          encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(message)s"))
            process = psutil.Process()
            process.cpu_percent(None)
            while not self._stop.wait(self.interval):
                try:
                    row = snapshot(process, self.data_dir)
                    handler.emit(logging.LogRecord("metrics", logging.INFO, "", 0,
                                                   json.dumps(row), (), None))
                except Exception:
                    logging.getLogger(__name__).debug("Runtime metrics sample unavailable", exc_info=True)
        except Exception:
            logging.getLogger(__name__).debug("Runtime metrics unavailable", exc_info=True)
        finally:
            if handler is not None:
                handler.close()
