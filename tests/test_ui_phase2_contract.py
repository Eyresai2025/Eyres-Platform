import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class UIPhase2ContractTests(unittest.TestCase):
    def test_native_pages_are_wrapped_and_animated(self):
        shell = (ROOT / "ui/qt6/shell.py").read_text(encoding="utf-8")
        self.assertIn("viewport = PageViewport(widget)", shell)
        self.assertIn("self.stack.addWidget(viewport)", shell)
        self.assertIn("self.stack.setCurrentWidget(self._page_viewports[key])", shell)
        self.assertIn("if animate:\n            fade_in(page, 220)", shell)

    def test_sidebar_brand_is_compact_and_bounded(self):
        shell = (ROOT / "ui/qt6/shell.py").read_text(encoding="utf-8")
        self.assertIn("QtCore.QSize(43,43) if self._compact else QtCore.QSize(180,62)", shell)
        self.assertIn("Qt.AspectRatioMode.KeepAspectRatio", shell)
        self.assertIn("self._sidebar_open = 244", shell)
        self.assertIn("self._sidebar_closed = 78", shell)
        self.assertIn("self.sidebar.setFixedWidth(value)", shell)

    def test_maintenance_resolves_project_requirements(self):
        source = (ROOT / "pages" / "administration" / "maintenance.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("Path(__file__).resolve().parents[2]", source)
        self.assertIn('project_root / "requirements.txt"', source)


if __name__ == "__main__":
    unittest.main()
