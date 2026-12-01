# Phase 5 — Performance optimization (software implementation)

Baseline: uploaded `EYRES_Phase4_Validated.zip`, Git archive comment `fedff4ed7e582c1359973b7530dd910441d0bfde`. The user previously reported 240/240 Windows tests and confirmed six no-camera smoke checks. Physical hardware qualification remains deferred. No production safety approval is implied.

## Changed files

| File | Purpose and before/after |
|---|---|
| `Main_GUI.py` | Starts a best-effort background resource monitor after login window setup and stops it on event-loop exit. No widget or style changes. |
| `app_core/runtime_metrics.py` (new) | Records process RSS, process CPU %, thread count, runtime volume free bytes, cumulative inference/storage timing and errors, and PyTorch allocator allocated/reserved bytes per GPU when CUDA is already initialized. No forced CUDA initialization. Samples every 10 s; per-process JSONL rotates at 2 MiB with three backups. This is not GPU compute utilization or whole-device VRAM. |
| `pages/live/page_qt6.py` | Moves the preexisting best-effort archival image copy from Qt's caller thread to the existing single inference executor. The copy still precedes inference. Keeps one inference and one storage job outstanding per the existing backpressure. Times worker stages; exceptions propagate unchanged. YOLO cache identity now includes resolved path, modification time, size, and requested device; a replaced checkpoint reloads instead of reusing a stale model. Releases model references only after successful shutdown of the existing workers. |
| `Inference.py` | Lazily allocates the visualization overlay only when masks are present. For box-only or empty detections, blends against the original input as before without allocating a full-frame duplicate. Preserves the previous blend, colors and pixels. No change to thresholds, resizing, model precision or prediction decisions. |
| `services/capture/adapters/base.py` | Optional `EYRES_CAPTURE_PNG_LEVEL=0..9` for native adapters' PNG writes. Unset preserves prior OpenCV defaults. Other formats, including legacy Hik JPEG, unchanged. Invalid explicit PNG level raises a capture error. |
| `.env.example` | Documents optional compression level, commented out by default. Do not overwrite actual `.env`. |
| `tools/phase5_benchmark.py` (new) | Offline PNG benchmark at levels 0,1,3,6: encode/decode time, byte size, dtype and exact pixel equality. Read-only retention inventory reports age and volume of candidate images; never deletes files. |
| `tests/test_phase5_performance.py` (new) | 18 tests covering resource sampling, rotation, shutdown, PNG 8/16-bit round trips, invalid configuration, read-only inventory, archival copy, cache invalidation, pixel equivalence and timing failure propagation. |
| `docs/PHASE5_PERFORMANCE.md` (new) | This report. |

## Verified tests

Python 3.13.5 Linux, OpenCV, NumPy, psutil and CPU Torch available; PyQt6 and PyMongo/BSON unavailable. Comparable broad runs exclude `test_backup_contract.py` due to missing BSON. Baseline 231 passed, 3 failed, 5 skipped; updated 249 passed, 3 failed, 5 skipped. Same three missing-asset failures (demo sample/model tests), no added failures. Targeted 99 passed and 7 subtests passed (81 preexisting +18 new). No existing tests changed. Windows expected 258 passed and 7 subtests, not verified here.

## Measurements

Synthetic 4096x2048 BGR uint8 image, one bounding box, eight calls each to original archive function and updated function, identical pixel output. Legacy median 12.88 ms, new median 10.10 ms. One 25,165,824-byte (24 MiB) duplicate overlay allocation avoided for box-only images. These results are isolated CPU measurements, not live inspection cycle-time claims. Masked detections still require an overlay allocation.

Synthetic random 2048x2048 Mono8 (4,194,304 raw bytes) PNG level 0: 4,203,204 bytes, 47.58 ms write, 19.07 ms read; level 1: 4,203,839 bytes, 121.68 ms write, 13.75 ms read; level 3: 4,203,839 bytes, 126.49 ms write, 11.28 ms read; level 6: 4,203,844 bytes, 131.99 ms write, 10.93 ms read. All exact pixels. Random noise is intentionally poorly compressible; do not infer production compression ratio. Run with real sample images before choosing a setting.

## Integration and acceptance

Use changed-files ZIP on clean `main` at the Phase 4 baseline. Preserve `.env`, local demo assets, model weights, virtual environment, outbox, logs and database. `git switch -c phase-5-performance-optimization`, extract patch at repository root, `git status`, `git diff --check`. Expected five modified files and four new files. Run:

```cmd
set PYTHONUTF8=1
python -m pytest tests\test_phase5_performance.py tests\test_phase4_hardware.py tests\test_critical_audit_regression.py tests\test_inspection_outbox.py tests\test_phase3_auth_security.py -q
python -m pytest tests -q
python tools\phase5_benchmark.py benchmark --image "D:\test_images\sample.png"
python tools\phase5_benchmark.py inventory "D:\test_images" --days 30
set EYRES_SHOW_CONSOLE=1
python Main_GUI.py
```

Use a real image path. Inventory scans only the supplied directory and excludes common protected subdirectory names; it is not a determination of whether any specific file is safe to delete. Check `runtime_metrics_<PID>.jsonl` inside configured `EYRES_LOG_DIR` after >10 s of app uptime. CPU percentage may exceed 100% on multicore processes. The monitor is best-effort and sampling failures must not control inspection. GPU allocation fields appear only when Torch CUDA has already initialized. Stage timings are wall time of worker calls (not GPU kernel timings or end-to-end latency). The archive copy is not included in inference-stage timing. Observe folder-based inspection for responsiveness and identical GOOD/NG results, test repeated model load and logout, and confirm no duplicate or missing storage records.

## Deferred qualification and limitations

* No physical camera, PLC, Windows Qt runtime, or GPU throughput benchmark here. Physical Phase 4 qualification remains mandatory before production release.
* No automatic inspection-image deletion, database retention change, or outbox cleanup. Retention inventory is report-only pending approved retention periods and record-reference policy. Existing backup retention remains unchanged. Telemetry rotation is bounded per process; historical PID logs can accumulate across launches. Review these separately under an approved operational policy.
* GPU monitoring is allocator memory only; no NVML utilization or multi-GPU scheduling changes. CPU/GPU thread counts, precision and batch sizes remain unchanged pending representative benchmarks. No claim that memory leaks are eliminated or end-to-end throughput increased. Existing model cache retained during live use, released on successful shutdown; Torch may retain reserved memory. 
* No UI redesign. The active native capture adapter PNG setting does not affect legacy Hik JPEG or database BSON limits. No change to inspection safety, PLC interlocks, failure classification or manual restart requirements.
* Phase 5 requires Windows software validation and representative performance measurement before phase closure; Phase 6 production approval also requires deferred physical qualification. Do not operate an unqualified production machine.
