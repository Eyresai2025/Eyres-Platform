import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from qt6_contract_helpers import extract_method

ROOT = Path(__file__).resolve().parents[1]
PAGE = "pages/training/page_qt6.py"


class TrainingUiContractTests(unittest.TestCase):
    def setUp(self):
        self.source = (ROOT / PAGE).read_text(encoding="utf-8")

    def test_professional_light_workspace(self):
        self.assertIn('self.setObjectName("TrainingPageQt6")', self.source)
        self.assertIn('QFrame(objectName="TrainingWorkspace")', self.source)
        self.assertIn('QFrame#TrainingWorkspace {\n            background:#FFFFFF', self.source)
        self.assertIn('QFrame(objectName="TrainingRail")', self.source)
        self.assertIn('rail.setFixedWidth(220)', self.source)
        self.assertIn('QPlainTextEdit#TrainingConsole {\n            background:#0F1724', self.source)

    def test_model_cards_are_compact_and_selectable(self):
        self.assertIn('self.setMinimumHeight(140)', self.source)
        self.assertIn('grid.addWidget(card, index // 2, index % 2)', self.source)
        self.assertIn('background:#EAF2FF; border:2px solid #2868E8', self.source)
        for label in ("YOLO Segmentation", "YOLO Detection", "Detectron Segmentation", "Detectron Detection"):
            self.assertIn(label, self.source)
        select = extract_method(PAGE, "ModelTypePage", "set_mode")
        keys = ("seg", "det", "dseg", "ddet")
        cards = {key: Mock() for key in keys}
        page = SimpleNamespace(MODES={key: {"framework": "test", "title": "Segmentation"} for key in keys},
                               cards=cards, framework_value=[None, Mock()], task_value=[None, Mock()], mode_selected=Mock())
        for key in keys:
            select(page, key)
            self.assertEqual(page.mode, key)
            for name, card in cards.items():
                card.set_selected.assert_called_with(name == key)
            page.mode_selected.emit.assert_called_with(key)

    def test_active_stage_and_navigation_logic(self):
        path_for = extract_method(PAGE, "TrainingPageQt6", "_path_for_mode")
        switch = extract_method(PAGE, "TrainingPageQt6", "_switch_stage")
        next_stage = extract_method(PAGE, "TrainingPageQt6", "_next")
        back = extract_method(PAGE, "TrainingPageQt6", "_back")
        for mode in ("seg", "det", "dseg", "ddet"):
            page = SimpleNamespace(mode=mode, stack=Mock(), workspace_title=Mock(), workspace_subtitle=Mock(),
                                   back_btn=Mock(), next_btn=Mock(), footer_text=Mock(), _update_review_summary=Mock(),
                                   _valid_dataset=Mock(return_value=True))
            page._path_for_mode = lambda: path_for(page)
            path = page._path_for_mode()
            page.stage_widgets = {key: Mock() for key in path}
            page.rail_buttons = {key: Mock() for key in ("model", "dataset", "weights", "hparams", "review")}
            page._switch_stage = lambda key: switch(page, key)
            switch(page, path[0])
            for index, key in enumerate(path):
                self.assertEqual(page._active_stage, key)
                page.stack.setCurrentWidget.assert_called_with(page.stage_widgets[key])
                visible = "dataset" if key.startswith("dconfig_") else key
                for name, button in page.rail_buttons.items():
                    button.setChecked.assert_called_with(name == visible)
                page.back_btn.setVisible.assert_called_with(index > 0)
                page.next_btn.setVisible.assert_called_with(key != "review")
                next_stage(page)
            back(page)
            self.assertEqual(page._active_stage, path[-2])
            if mode in {"seg", "det"}:
                switch(page, "dataset")
                page._valid_dataset.return_value = False
                next_stage(page)
                self.assertEqual(page._active_stage, "dataset")

    def test_training_sections_remain_available(self):
        for label in ("Dataset", "Segmentation", "Detection", "Hyperparameters", "Review & Run"):
            self.assertIn(label, self.source)
        self.assertIn('QPushButton("Build Commands",', self.source)
        self.assertIn('QPushButton("Start Training",', self.source)
        self.assertIn('self.review_page.build_requested.connect(self._on_build)', self.source)
        self.assertIn('self.review_page.start_requested.connect(self._on_start)', self.source)

    def test_detectron_selection_does_not_reset_to_dataset(self):
        select = extract_method(PAGE, "TrainingPageQt6", "_set_mode")
        path_for = extract_method(PAGE, "TrainingPageQt6", "_path_for_mode")
        for mode, config in (("dseg", "dconfig_seg"), ("ddet", "dconfig_det")):
            page = SimpleNamespace(MODE_META={mode: ("title", "badge")}, context_type=Mock(), mode_badge=Mock(),
                                   rail_buttons={k: Mock() for k in ("dataset", "weights", "hparams")},
                                   _switch_stage=Mock(), _refresh_context_values=Mock(), _update_review_summary=Mock())
            page._path_for_mode = lambda: path_for(page)
            select(page, mode)
            page._switch_stage.assert_not_called()
            self.assertEqual(page._path_for_mode(), ["model", config, "review"])
            page.rail_buttons["dataset"].setText.assert_called_with("Configuration")
            for key in ("weights", "hparams"):
                page.rail_buttons[key].setVisible.assert_called_with(False)
            select(page, mode, navigate=True)
            page._switch_stage.assert_called_once_with(config)
