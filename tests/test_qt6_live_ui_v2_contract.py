from pathlib import Path
import ast

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "pages" / "live" / "page_qt6.py"


def source():
    return PAGE.read_text(encoding="utf-8")


def test_live_v2_parses():
    ast.parse(source())


def test_buttons_have_safe_width_contract():
    s = source()
    assert "def sizeHint(self):" in s
    assert "self._safe_width" in s
    assert "Configure Session" in s
    assert "button.setMinimumWidth(max(button.minimumWidth()" in s


def test_primary_button_uses_white_text_and_icon():
    s = source()
    import re
    from qt6_contract_helpers import extract_method
    from types import SimpleNamespace
    from unittest.mock import Mock
    # Verify both normal and hover/pressed stylesheet colors.
    for suffix in ("", ":hover", ":pressed"):
        rules = re.findall(r"(?:^|[}\n])\s*QPushButton#StartLiveButton" + suffix + r"\s*\{([^}]+)\}", s)
        assert rules and "color:#FFFFFF" in rules[-1]
    # Check actual icon-refresh logic selects white for the primary button.
    for active in (False, True):
        pix = Mock()
        normal, selected = Mock(), Mock()
        normal.pixmap.return_value = selected.pixmap.return_value = pix
        qt = SimpleNamespace(GlobalColor=SimpleNamespace(transparent=0))
        gui = Mock()
        refresh = extract_method("pages/live/page_qt6.py", "TiltActionButton", "_refresh_icon",
                                 QtGui=gui, QtCore=Mock(), Qt=qt)
        button = SimpleNamespace(isChecked=Mock(return_value=active), _hovered=False,
                                 _icon_active=selected, _icon_normal=normal, _motion=0,
                                 objectName=Mock(return_value="StartLiveButton"), _tint=Mock(), setIcon=Mock())
        refresh(button)
        button._tint.assert_called_once_with(pix, "#FFFFFF")


def test_configuration_builds_camera_slots_immediately():
    s = source()
    assert "def _apply_configured_camera_slots" in s
    assert "self._apply_configured_camera_slots()" in s
    assert 'f"{count} camera slot(s) configured' in s


def test_configured_camera_status_is_preserved():
    s = source()
    assert 'f"{configured} configured · {detected} detected"' in s
    assert 'f"{detected_count} / {count} configured"' in s


def test_anomaly_ui_readability_changes():
    s = source()
    assert "side.setFixedWidth(320)" in s
    assert 'template_btn.setMinimumWidth' in s
    assert 'detect_btn.setMinimumWidth' in s
    assert "font-size:8.6px" in s


def test_preview_canvas_is_forced_dark():
    s = source()
    assert "background-color:#111827" in s
