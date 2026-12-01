"""Native Demo Inspection lifecycle and profile calibration contracts."""
from pathlib import Path
import ast
import runpy
from types import SimpleNamespace
from unittest.mock import Mock
from qt6_contract_helpers import assert_page_registered, extract_method

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "pages/demo/page_qt6.py"


def test_demo_page_source_parses():
    ast.parse(PAGE.read_text(encoding="utf-8"))


def test_shell_registers_demo_page():
    assert_page_registered("demo", "pages.demo.page_qt6", "DemoInspectionPageQt6", "demo_page", "live")
    shell = (ROOT / "ui/qt6/shell.py").read_text(encoding="utf-8")
    assert "self.demo_page.deactivate()" in shell
    shutdown = extract_method("ui/qt6/shell.py", "MainShellWindow", "_shutdown_pages",
                              QtCore=SimpleNamespace(QThread=object))
    demo = Mock()
    instance = SimpleNamespace(demo_page=demo, findChildren=Mock(return_value=[]))
    assert shutdown(instance) == []
    demo.shutdown.assert_called_once_with()


def test_demo_keeps_lifelong_modes_and_constants():
    source = PAGE.read_text(encoding="utf-8")
    profile = runpy.run_path(str(ROOT / "pages/demo/demo_profiles.py"))["DEMO_PROFILES"]["lifelong"]
    for mode in ('"defect"', '"measurement"', '"both"'):
        assert mode in source
    expected = {"c2_diameter": 0.14, "c1_c2": 0.13, "c1_c5": 0.12,
                "c2_c5": 0.11, "worst": 0.11, "side": 0.068}
    assert profile["calibration"] == expected
    assert profile["measurement_confidence"] == 0.25
    assert profile["defect_confidence"] == 0.10
    assert Path(profile["measurement_model"]).name == "LL_MM.pt"
    assert Path(profile["defect_model"]).name == "LL_defect.pt"


def test_demo_live_camera_requires_live_source_and_selection():
    # Replaces the retired video asset check; verify current camera entry guard.
    start = extract_method("pages/demo/page_qt6.py", "DemoInspectionPageQt6", "_start_live_camera")
    for mode, camera in (("demo", object()), ("upload", object()), ("live", None)):
        page = SimpleNamespace(source_mode=mode, selected_camera=camera, live_worker=Mock())
        worker = page.live_worker
        start(page)
        assert page.live_worker is worker
        assert worker.mock_calls == []
