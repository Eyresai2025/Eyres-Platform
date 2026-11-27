import tempfile
import unittest
from pathlib import Path
from tools.clean_project import candidates

class CleanupTests(unittest.TestCase):
    def test_preserves_active_code_assets_and_virtualenv(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            paths = ['pages/__pycache__/page.pyc', 'pages/page.py',
                     'tests/.pytest_cache/cache', 'Media/demo_inspection/photo.png',
                     'captures/simulation/capture.png', '.ocr_gpu_venv/Lib/__pycache__/a.pyc',
                     'customenv/pyvenv.cfg', 'customenv/Lib/__pycache__/a.pyc',
                     'ocr_engine/models_placeholder.tmp', 'ui/qt6/shell.py',
                     'ui/qt6/shell.py.before_ocr.bak', '.env', 'persist.json']
            for rel in paths:
                p = root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text('fixture')
            actual = {p.relative_to(root).as_posix() for p in candidates(root)}
            self.assertEqual(actual, {'pages/__pycache__', 'tests/.pytest_cache', 'ui/qt6/shell.py.before_ocr.bak'})
