"""Build an installer payload from a clean Git checkout plus approved demo media."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import sys
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app_core.version import VERSION
from tools.release_preflight import asset_errors

ROOT = Path(__file__).resolve().parents[1]
ROOT_FILES = {".env.example", ".env.template", "README.md", "requirements.txt",
              "requirements-dev.txt", "dashboard.html", "yolo11n.pt"}
DIRS = {"app_core", "dashboard_models", "deployment", "docs", "Media", "ocr_engine",
        "pages", "services", "tests", "tools", "ui", "utils"}
EXTENSIONS = {".py", ".txt", ".md", ".docx", ".html", ".svg", ".png", ".jpg", ".jpeg",
              ".gif", ".ico", ".pt", ".pth", ".ps1", ".iss", ".bat"}


def allowed(name):
    if not name:
        return False
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or "\\" in name or ":" in name:
        return False
    if any(p.startswith(".") for p in path.parts) and name not in ROOT_FILES:
        return False
    if name in ROOT_FILES:
        return True
    if len(path.parts) == 1:
        return path.suffix == ".py" and name not in {"patch_shell.py", "test_ocr_gpu.py"}
    return path.parts[0] in DIRS and path.suffix.lower() in EXTENSIONS and not any(
        p.lower() in {"credentials", "secrets", "captures", "outputs", "runs", "logs", "__pycache__"}
        for p in path.parts)


def regular_file(root, name):
    path = root / name
    for part in (path, *path.parents):
        if part == root:
            break
        info = part.lstat()
        if part.is_symlink() or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
            raise ValueError(f"Linked path not allowed in release: {name}")
    if not path.is_file():
        raise ValueError(f"Not a regular file: {name}")
    return path


def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def demo_files(root):
    return ["Media/demo_inspection/models/LL_MM.pt", "Media/demo_inspection/models/LL_defect.pt", *(
        p.relative_to(root).as_posix() for p in sorted((root / "Media/demo_inspection/samples/captured").glob("*_C.jpg")))]


def stage(root, destination, tracked, commit):
    root, destination = root.resolve(), destination.resolve()
    if destination == root or destination.exists():
        raise ValueError("Stage destination must be new")
    errors = asset_errors(root)
    if errors:
        raise ValueError("; ".join(errors))
    names = sorted({n for n in tracked if allowed(n)} | set(demo_files(root)))
    if len({name.casefold() for name in names}) != len(names):
        raise ValueError("Windows case-insensitive filename collision")
    # Resolve and validate all source paths before creating destination.
    sources = {n: regular_file(root, n) for n in names}
    for name, source in sources.items():
        if source.suffix.lower() in {".pt", ".pth"}:
            with source.open("rb") as stream:
                if not source.stat().st_size or stream.read(128).startswith(b"version https://git-lfs.github.com/spec/v1"):
                    raise ValueError(f"Missing model content: {name}")
    destination.mkdir(parents=True, exist_ok=False)
    manifest = {"version": VERSION, "source_commit": commit, "files": {}}
    for name, source in sources.items():
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        manifest["files"][name] = {"sha256": sha256(target), "bytes": target.stat().st_size}
    if asset_errors(destination):
        raise ValueError("Incomplete staged payload; do not package")
    (destination / "release-manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def verify(root, strict=False):
    manifest = json.loads((root / "release-manifest.json").read_text(encoding="utf-8"))
    if manifest.get("version") != VERSION or not manifest.get("files"):
        raise ValueError("Invalid release manifest")
    if asset_errors(root):
        raise ValueError("Required release assets missing or invalid")
    for name, record in manifest["files"].items():
        if not allowed(name):
            raise ValueError(f"Unexpected manifest path: {name}")
        path = regular_file(root, name)
        if path.stat().st_size != record["bytes"] or sha256(path) != record["sha256"]:
            raise ValueError(f"Release file mismatch: {name}")
    if strict:
        actual = set()
        for path in root.rglob("*"):
            if path.is_symlink() or getattr(path.lstat(), "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
                raise ValueError("Linked path in staged payload")
            if path.is_file():
                actual.add(path.relative_to(root).as_posix())
        if actual != set(manifest["files"]) | {"release-manifest.json"}:
            raise ValueError("Unexpected or missing files in staged payload")
    return len(manifest["files"])


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--strict", action="store_true", help="Reject files not listed in the staged manifest")
    args = parser.parse_args()
    if args.verify:
        print(f"Verified {verify(args.destination.resolve(), strict=args.strict)} payload files")
        return
    if git(ROOT, "status", "--porcelain", "--untracked-files=no").strip():
        raise SystemExit("Commit or resolve tracked changes before release staging")
    commit = git(ROOT, "rev-parse", "HEAD").decode().strip()
    tracked = git(ROOT, "ls-files", "-z").decode("utf-8").split("\0")
    manifest = stage(ROOT, args.destination, tracked, commit)
    print(f"Staged {len(manifest['files'])} files from {commit}")


if __name__ == "__main__":
    main()
