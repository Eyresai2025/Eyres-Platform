"""Release gate: no camera/PLC operations or database writes."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import sys
import tempfile
import subprocess
# Support both python -m tools.release_preflight and the legacy direct invocation.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app_core.config import AppConfig
from app_core.version import VERSION
from tools.generate_sbom import build

ROOT = Path(__file__).resolve().parents[1]
MODELS = ("Media/demo_inspection/models/LL_MM.pt",
          "Media/demo_inspection/models/LL_defect.pt",
          "services/ocr/engine/models/craft_mlt_25k.pth", "yolo11n.pt")


def asset_errors(root: Path) -> list[str]:
    errors = []
    for rel in (*MODELS, "ui/assets/app.ico", "Main_GUI.py", "requirements.txt"):
        path = root / rel
        if not path.is_file() or not path.stat().st_size:
            errors.append(f"Missing or empty: {rel}")
        elif path.suffix in {".pt", ".pth"}:
            with path.open("rb") as stream:
                if stream.read(128).startswith(b"version https://git-lfs.github.com/spec/v1"):
                    errors.append(f"Git LFS pointer instead of model: {rel}")
    samples = list((root / "Media/demo_inspection/samples/captured").glob("*_C.jpg"))
    if len(samples) != 5 or any(not p.is_file() or p.stat().st_size == 0 for p in samples):
        errors.append("Expected five nonempty commissioned demo samples")
    return errors


def configuration_errors(cfg: AppConfig, env=None) -> list[str]:
    env = os.environ if env is None else env
    errors = []
    if cfg.environment != "production":
        errors.append("EYRES_ENV must be production for release qualification")
    if not cfg.mongodb_uri.startswith(("mongodb://", "mongodb+srv://")) or not cfg.mongodb_database.strip():
        errors.append("Invalid MongoDB configuration")
    for key in ("EYRES_PLC_SIMULATION", "EYRES_ALLOW_SELF_ENROLLMENT"):
        if env.get(key, "0") != "0":
            errors.append(f"{key} must be disabled")
    if env.get("EYRES_BOOTSTRAP_ADMIN_PASSWORD", ""):
        errors.append("Remove bootstrap password after initial provisioning")
    if not cfg.data_dir.is_absolute() or not cfg.log_dir.is_absolute():
        errors.append("Runtime data and log directories must be absolute")
    return errors


def run(root=ROOT, runtime=False):
    errors = asset_errors(root)
    if platform.system() != "Windows" or sys.version_info[:2] != (3, 11):
        errors.append("Release host must use Windows Python 3.11")
    try:
        _, deps = build(root / "requirements.txt")
        if deps["status"] != "PASS":
            errors.append("Dependency audit requires review")
    except Exception as exc:
        deps = {"status": "ERROR", "error_type": type(exc).__name__}
        errors.append("Dependency audit could not run")
    runtime_status = "NOT_RUN"
    if runtime:
        runtime_status = "PASS"
        try:
            cfg = AppConfig.from_environment()
            config_errors = configuration_errors(cfg)
            errors.extend(config_errors)
            cfg.ensure_runtime_directories()
            for directory in (cfg.data_dir, cfg.log_dir):
                with tempfile.NamedTemporaryFile(dir=directory):
                    pass
            if shutil.disk_usage(cfg.data_dir).free < 1024**3:
                errors.append("Less than 1 GiB available in runtime storage")
            # Read-only connectivity test; no URI/exception text in report.
            if not config_errors:
                from pymongo import MongoClient
                with MongoClient(cfg.mongodb_uri, serverSelectionTimeoutMS=cfg.service_timeout_ms,
                                 connectTimeoutMS=cfg.service_timeout_ms) as client:
                    client.admin.command("ping")
            # Torch-before-Qt, as in Main_GUI. Metadata alone cannot detect DLL issues.
            probe = subprocess.run([sys.executable, "-s", "-c",
                "import torch; from PyQt6 import QtWidgets; import cv2, pymongo, pylogix, ultralytics"],
                cwd=root, timeout=60, capture_output=True)
            if probe.returncode:
                errors.append("Platform import/DLL probe failed; inspect the runtime separately")
        except Exception as exc:
            errors.append(f"Runtime probe failed: {type(exc).__name__}")
        runtime_status = "PASS" if not errors else "REVIEW"
    return {"version": VERSION, "status": "PASS" if not errors else "REVIEW",
            "errors": errors, "dependencies": deps, "runtime": runtime_status,
            "hardware_qualification": "NOT_RUN"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", action="store_true")
    args = parser.parse_args()
    report = run(runtime=args.runtime)
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
