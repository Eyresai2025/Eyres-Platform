"""Static integration contract for the EYRES Lifelong Inspection Demo."""
from pathlib import Path
import ast

ROOT = Path(__file__).resolve().parents[1]


def test_demo_page_source_parses():
    source = (ROOT / "pages" / "demo" / "page_qt6.py").read_text(encoding="utf-8")
    ast.parse(source)


def test_shell_registers_demo_page():
    source = (ROOT / "ui" / "qt6" / "shell.py").read_text(encoding="utf-8")
    assert 'PageSpec("demo", "Lifelong Inspection Demo"' in source
    assert 'self.demo_page = LifelongDemoPageQt6' in source
    assert 'self._add_page("demo", self.demo_page)' in source
    assert 'self.demo_page.shutdown()' in source


def test_demo_keeps_lifelong_modes_and_constants():
    source = (ROOT / "pages" / "demo" / "page_qt6.py").read_text(encoding="utf-8")
    for text in (
        '"defect"', '"measurement"', '"both"',
        'MM_C2_DIA = 0.14', 'MM_C1_C2 = 0.13', 'MM_C1_C5 = 0.12',
        'MM_C2_C5 = 0.11', 'MM_WORST = 0.11', 'MM_SIDE = 0.068',
        'LL_MM.pt', 'LL_defect.pt',
    ):
        assert text in source


def test_demo_video_is_bundled():
    path = ROOT / "pages" / "demo" / "assets" / "lifelong_vid.mp4"
    assert path.is_file()
    assert path.stat().st_size > 1_000_000
