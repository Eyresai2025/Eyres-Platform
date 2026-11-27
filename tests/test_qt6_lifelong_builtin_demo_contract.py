from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / "pages" / "demo" / "page_qt6.py").read_text(encoding="utf-8")
SHELL = (ROOT / "ui" / "qt6" / "shell.py").read_text(encoding="utf-8")


def test_demo_registered_in_shell():
    assert 'PageSpec("demo", "Lifelong Inspection Demo"' in SHELL
    assert "LifelongDemoPageQt6" in SHELL


def test_builtin_models_and_samples_are_used():
    assert '_demo_media_root() / "models" / "LL_MM.pt"' in PAGE
    assert '_demo_media_root() / "models" / "LL_defect.pt"' in PAGE
    assert 'self.builtin_sample_dir = _demo_media_root() / "samples" / "captured"' in PAGE
    assert '_load_builtin_demo_set(silent=True)' in PAGE


def test_no_old_video_or_camera_runtime_dependency():
    assert "lifelong_vid.mp4" not in PAGE
    assert "HikrobotMvsAdapter" not in PAGE
    assert "Start Live" not in PAGE


def test_media_files_present():
    media = ROOT / "Media" / "lifelong_demo"
    assert (media / "models" / "LL_MM.pt").is_file()
    assert (media / "models" / "LL_defect.pt").is_file()
    assert len(list((media / "samples" / "captured").glob("*_C.jpg"))) == 5
