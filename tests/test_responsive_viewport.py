"""Qt geometry smoke test (no camera, DB, PLC or inference required)."""
import os
import unittest
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PyQt6 import QtWidgets, QtCore
except ImportError:
    QtWidgets = None


@unittest.skipIf(QtWidgets is None, 'PyQt6 is not installed')
class ResponsiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_scroll_fallback_and_large_screen(self):
        from ui.qt6.responsive import PageViewport
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        button = QtWidgets.QPushButton('Reachable action')
        button.setMinimumSize(1200, 740)
        layout.addWidget(button)
        viewport = PageViewport(page)
        viewport.resize(800, 480)
        viewport.show()
        self.app.processEvents()
        self.assertGreater(viewport.horizontalScrollBar().maximum(), 0)
        self.assertGreater(viewport.verticalScrollBar().maximum(), 0)
        self.assertIs(viewport.widget(), page)
        viewport.resize(1600, 1000)
        self.app.processEvents()
        self.assertEqual(viewport.horizontalScrollBar().maximum(), 0)
        self.assertEqual(viewport.verticalScrollBar().maximum(), 0)
        viewport.close()

    def test_compact_breakpoints(self):
        from ui.qt6.responsive import compact_shell
        self.assertTrue(compact_shell(1366, 720))
        self.assertTrue(compact_shell(1093, 614))
        self.assertTrue(compact_shell(800, 480))
        self.assertFalse(compact_shell(1920, 1000))

    def test_adaptive_callback(self):
        from ui.qt6.responsive import PageViewport
        class Page(QtWidgets.QWidget):
            def set_viewport_size(self, size):
                self.last_size = QtCore.QSize(size)
        page = Page()
        viewport = PageViewport(page)
        viewport.resize(900, 600)
        viewport.show()
        self.app.processEvents()
        self.assertEqual(page.last_size, viewport.viewport().size())
        viewport.resize(780, 500)
        self.app.processEvents()
        self.assertEqual(page.last_size, viewport.viewport().size())
        viewport.close()
