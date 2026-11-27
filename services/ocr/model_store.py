from __future__ import annotations

import hashlib
import os
import shutil
import urllib.request
from pathlib import Path
from typing import Callable

MODEL_NAME = "craft_mlt_25k.pth"
CRAFT_SHA256 = "4a5efbfb48b4081100544e75e1e2b57f8de3d84f213004b14b85fd4b3748db17"
CRAFT_URL = "https://huggingface.co/amitesh863/craft/resolve/main/craft_mlt_25k.pth?download=true"


def shared_ocr_dir() -> Path:
    """Persistent model root shared with the original Generalized OCR desktop app."""
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("PROGRAMDATA")
    if base:
        return Path(base) / "GeneralizedOCR"
    return Path.home() / "AppData" / "Local" / "GeneralizedOCR"


def shared_model_path() -> Path:
    return shared_ocr_dir() / "models" / MODEL_NAME


def bundled_model_path() -> Path:
    return Path(__file__).resolve().parent / "engine" / "models" / MODEL_NAME


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().lower()


def verified_checkpoint(path: Path) -> bool:
    try:
        return (
            path.is_file()
            and path.stat().st_size >= 50_000_000
            and _sha256(path) == CRAFT_SHA256
        )
    except OSError:
        return False


def model_available() -> bool:
    """Cheap UI readiness check; full SHA verification happens before inference."""
    return any(
        path.is_file() and path.stat().st_size >= 50_000_000
        for path in (shared_model_path(), bundled_model_path())
    )


def ensure_craft_model(
    allow_download: bool = True,
    log: Callable[[str], None] | None = None,
) -> Path:
    """Ensure the verified CRAFT checkpoint is in the persistent shared folder."""
    log = log or (lambda _message: None)
    target = shared_model_path()
    target.parent.mkdir(parents=True, exist_ok=True)

    if verified_checkpoint(target):
        log("Verified shared CRAFT checkpoint is ready.")
        return target

    candidates = [bundled_model_path()]
    project_root = Path(__file__).resolve().parents[2]
    candidates.extend(
        [
            project_root / "Generalized_OCR_Desktop" / "models" / MODEL_NAME,
            project_root.parent / "Generalized_OCR_Desktop" / "models" / MODEL_NAME,
            Path.home() / "Downloads" / "Generalized_OCR_Desktop" / "models" / MODEL_NAME,
        ]
    )

    for candidate in candidates:
        if candidate == target or not verified_checkpoint(candidate):
            continue
        log(f"Copying verified CRAFT checkpoint from {candidate}...")
        temp = target.with_suffix(".pth.copying")
        shutil.copy2(candidate, temp)
        if not verified_checkpoint(temp):
            temp.unlink(missing_ok=True)
            raise RuntimeError("CRAFT checkpoint failed SHA-256 verification after copying.")
        temp.replace(target)
        log("CRAFT checkpoint copied to the persistent OCR model folder.")
        return target

    if not allow_download:
        raise FileNotFoundError(
            "Verified CRAFT weights were not found. Expected: " + str(target)
        )

    log("CRAFT weights not found. Downloading the verified 83 MB model once...")
    temp = target.with_suffix(".pth.download")
    temp.unlink(missing_ok=True)
    try:
        request = urllib.request.Request(
            CRAFT_URL,
            headers={"User-Agent": "EYRES-GeneralizedOCR/1.0"},
        )
        with urllib.request.urlopen(request, timeout=90) as response, temp.open("wb") as output:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                output.write(chunk)
        if not verified_checkpoint(temp):
            raise RuntimeError("Downloaded CRAFT checkpoint failed SHA-256 verification.")
        temp.replace(target)
        log("CRAFT checkpoint verified and saved to the persistent OCR model folder.")
        return target
    except Exception as exc:
        temp.unlink(missing_ok=True)
        raise RuntimeError(
            "Unable to obtain verified CRAFT weights. Check internet access or place "
            f"{MODEL_NAME} in {target.parent}. Details: {exc}"
        ) from exc
