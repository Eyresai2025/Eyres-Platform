from pathlib import Path
import runpy
from types import SimpleNamespace
from unittest.mock import Mock
from qt6_contract_helpers import assert_page_registered, extract_method

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / "pages/demo/page_qt6.py").read_text(encoding="utf-8")
SHELL = (ROOT / "ui/qt6/shell.py").read_text(encoding="utf-8")
PROFILES = runpy.run_path(str(ROOT / "pages/demo/demo_profiles.py"))


def test_demo_registered_in_shell():
    assert 'PageSpec("demo", "Demo Inspection"' in SHELL
    assert_page_registered("demo", "pages.demo.page_qt6", "DemoInspectionPageQt6", "demo_page", "live")


def test_builtin_models_and_samples_are_used():
    profile = PROFILES["DEMO_PROFILES"][PROFILES["DEFAULT_DEMO_PROFILE_KEY"]]
    assert profile["configured"] is True
    resolve = extract_method("pages/demo/page_qt6.py", "DemoInspectionPageQt6", "_profile_asset_path",
                             Path=Path, _project_root=lambda: ROOT)
    page = SimpleNamespace(active_profile=profile, active_profile_key="lifelong")
    for field, path in {"measurement_model": "models/LL_MM.pt", "defect_model": "models/LL_defect.pt",
                        "sample_dir": "samples/captured"}.items():
        assert resolve(page, field, "unused") == ROOT / "Media/demo_inspection" / path
    assert 'self.measurement_model_path = self._profile_model_path("measurement_model",' in PAGE
    assert 'self.defect_model_path = self._profile_model_path("defect_model",' in PAGE
    assert 'self.builtin_sample_dir = self._profile_asset_path("sample_dir",' in PAGE
    assert '_load_builtin_demo_set(silent=True)' in PAGE


def test_builtin_source_does_not_start_camera():
    assert "lifelong_vid.mp4" not in PAGE
    timer = Mock()
    changed = extract_method("pages/demo/page_qt6.py", "DemoInspectionPageQt6", "_source_mode_changed",
                             QtCore=SimpleNamespace(QTimer=timer))
    for mode in ("demo", "upload", "live"):
        timer.reset_mock()
        page = SimpleNamespace(source_combo=Mock(), source_help=Mock(), camera_setup_card=Mock(),
                               tab_buttons={"inspection": Mock()}, camera_devices=[],
                               _scan_live_cameras=Mock(), _refresh_preflight=Mock())
        page.source_combo.currentData.return_value = mode
        changed(page)
        assert page.setup_validated is False
        page.tab_buttons["inspection"].setEnabled.assert_called_once_with(False)
        page.camera_setup_card.setVisible.assert_called_once_with(mode == "live")
        if mode == "live":
            timer.singleShot.assert_called_once_with(0, page._scan_live_cameras)
        else:
            timer.singleShot.assert_not_called()


def test_media_files_present():
    # Validate the active paths, not the retired lifelong_demo directory.
    profile = PROFILES["DEMO_PROFILES"]["lifelong"]
    for field in ("measurement_model", "defect_model"):
        assert (ROOT / profile[field]).is_file(), profile[field]
    assert len(list((ROOT / profile["sample_dir"]).glob("*_C.jpg"))) == 5
