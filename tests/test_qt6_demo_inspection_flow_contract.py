from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "pages" / "demo" / "page_qt6.py"
SHELL = ROOT / "ui" / "qt6" / "shell.py"
REQ = ROOT / "requirements.txt"


class DemoInspectionFlowContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = PAGE.read_text(encoding="utf-8")
        cls.shell = SHELL.read_text(encoding="utf-8")
        cls.req = REQ.read_text(encoding="utf-8")

    def test_three_stage_flow(self):
        self.assertIn('("setup", "Inspection Setup"', self.page)
        self.assertIn('("inspection", "Inspection"', self.page)
        self.assertIn('("results", "Results"', self.page)
        self.assertIn('self.tab_buttons["results"].setEnabled(False)', self.page)
        self.assertIn('self._show_tab("results", force=True)', self.page)

    def test_processing_stays_on_inspection_until_complete(self):
        start = self.page.index("def _start_inspection")
        complete = self.page.index("def _inspection_batch_completed")
        chunk = self.page[start:complete]
        self.assertIn('self._show_tab("inspection", force=True)', chunk)
        self.assertNotIn('self._show_tab("results"', chunk)

    def test_demo_title_and_no_user_facing_lifelong_shell_title(self):
        self.assertIn('PageSpec("demo", "Demo Inspection"', self.shell)
        self.assertNotIn('PageSpec("demo", "Lifelong', self.shell)

    def test_models_and_compatibility(self):
        self.assertTrue((ROOT / "Media" / "demo_inspection" / "models" / "LL_MM.pt").is_file())
        self.assertTrue((ROOT / "Media" / "demo_inspection" / "models" / "LL_defect.pt").is_file())
        self.assertIn("ultralytics==8.4.46", self.req)
        self.assertIn("Segment26", self.page)

    def test_builtin_samples(self):
        samples = sorted((ROOT / "Media" / "demo_inspection" / "samples" / "captured").glob("*_C.jpg"))
        self.assertEqual(len(samples), 5)


if __name__ == "__main__":
    unittest.main()
