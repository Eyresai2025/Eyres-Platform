from __future__ import annotations

import math
import shutil
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps
from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor, QBrush, QImage, QPainter, QPen, QPixmap, QPolygonF, QTransform,
)
from PyQt6.QtWidgets import (
    QWidget, QFrame, QLabel, QPushButton, QVBoxLayout, QHBoxLayout,
    QGridLayout, QScrollArea, QFileDialog, QMessageBox, QCheckBox,
    QSplitter, QTableWidget, QTableWidgetItem, QHeaderView, QProgressBar,
    QGraphicsView, QGraphicsScene, QGraphicsPixmapItem, QGraphicsRectItem, QPlainTextEdit, QDialog,
    QGraphicsPolygonItem, QAbstractItemView, QSizePolicy, QTabWidget, QComboBox,
)

from app_core.config import get_config
from services.ocr.model_store import model_available, shared_model_path
from services.ocr.worker import OCRWorker, SUPPORTED_IMAGE_SUFFIXES, release_ocr_models


BLUE = "#2868E8"
BLUE_DARK = "#1E56C7"
TEXT = "#172033"
MUTED = "#65758E"
BORDER = "#CAD7E8"
SOFT = "#F7F9FD"
GREEN = "#078955"
RED = "#D83E59"
PURPLE = "#7C4DFF"


class OCRImageView(QGraphicsView):
    """Single original-image viewport with ROI drawing and OCR polygon overlays."""

    roi_created = pyqtSignal(object)
    zoom_changed = pyqtSignal(float)
    image_double_clicked = pyqtSignal()

    def __init__(self, parent=None):
        self.graphics_scene = QGraphicsScene()
        super().__init__(self.graphics_scene, parent)
        self.image_item: QGraphicsPixmapItem | None = None
        self.image_size = (0, 0)
        self._roi_mode = False
        self._drawing = False
        self._draw_start: QtCore.QPointF | None = None
        self._temp_roi: QGraphicsRectItem | None = None
        self._roi_items: list[QGraphicsRectItem] = []
        self._overlay_items: list[QGraphicsPolygonItem] = []
        self._panning = False
        self._pan_last = None
        self._fit_scale = 1.0
        self._auto_fit = True
        self._display_scale = (1.0, 1.0)

        self.setObjectName("OCRImageView")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setBackgroundBrush(QBrush(QColor("#101722")))
        self.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.SmoothPixmapTransform
        )
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.BoundingRectViewportUpdate)
        self.setMinimumSize(320, 240)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def load_image(self, path: Path) -> tuple[int, int]:
        """Load a display proxy while keeping scene/ROI coordinates at source resolution."""
        path = Path(path)
        with Image.open(path) as source:
            image = ImageOps.exif_transpose(source)
            width, height = image.size
            max_pixels = 12_000_000
            if width * height > max_pixels:
                factor = math.sqrt(max_pixels / float(width * height))
                display = image.resize(
                    (max(1, int(round(width * factor))), max(1, int(round(height * factor)))),
                    Image.Resampling.LANCZOS,
                )
            else:
                display = image.copy()
            # Convert only the display proxy to RGB. The full-resolution source
            # stays on disk and is read independently by the OCR worker.
            display = display.convert("RGB")

        display_width, display_height = display.size
        raw = display.tobytes()
        qimage = QImage(
            raw,
            display_width,
            display_height,
            display_width * 3,
            QImage.Format.Format_RGB888,
        ).copy()
        pixmap = QPixmap.fromImage(qimage)

        self.graphics_scene.clear()
        self._roi_items.clear()
        self._overlay_items.clear()
        self._temp_roi = None
        self._drawing = False
        self.image_item = QGraphicsPixmapItem(pixmap)
        self.image_item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        sx = width / float(display_width)
        sy = height / float(display_height)
        self.image_item.setTransform(QTransform.fromScale(sx, sy))
        self.image_item.setZValue(0)
        self.graphics_scene.addItem(self.image_item)
        self.image_size = (width, height)
        self._display_scale = (sx, sy)
        self.graphics_scene.setSceneRect(0.0, 0.0, float(width), float(height))
        self._auto_fit = True
        QtCore.QTimer.singleShot(0, self.fit_image)
        return width, height

    def has_image(self) -> bool:
        return self.image_item is not None and self.image_size[0] > 0 and self.image_size[1] > 0

    def set_roi_mode(self, enabled: bool):
        self._roi_mode = bool(enabled) and self.has_image()
        self.setCursor(
            Qt.CursorShape.CrossCursor if self._roi_mode else Qt.CursorShape.ArrowCursor
        )

    def _clamped_scene_point(self, viewport_point) -> QtCore.QPointF:
        point = self.mapToScene(viewport_point)
        width, height = self.image_size
        return QtCore.QPointF(
            max(0.0, min(float(width), point.x())),
            max(0.0, min(float(height), point.y())),
        )

    def set_rois(self, rois: list[tuple[int, int, int, int]]):
        for item in self._roi_items:
            self.graphics_scene.removeItem(item)
        self._roi_items.clear()
        for roi in rois:
            x1, y1, x2, y2 = map(float, roi)
            rect = QtCore.QRectF(
                min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1)
            )
            item = QGraphicsRectItem(rect)
            item.setPen(QPen(QColor("#F43F5E"), 0, Qt.PenStyle.DashLine))
            item.setBrush(QBrush(Qt.BrushStyle.NoBrush))
            item.setZValue(10)
            self.graphics_scene.addItem(item)
            self._roi_items.append(item)

    def clear_rois(self):
        for item in self._roi_items:
            self.graphics_scene.removeItem(item)
        self._roi_items.clear()
        if self._temp_roi is not None:
            self.graphics_scene.removeItem(self._temp_roi)
            self._temp_roi = None
        self._drawing = False

    def set_ocr_polygons(self, readings: list[dict[str, Any]]):
        for item in self._overlay_items:
            self.graphics_scene.removeItem(item)
        self._overlay_items.clear()
        for reading in readings:
            if not reading.get("display", True) or not str(reading.get("text") or "").strip():
                continue
            polygon = reading.get("polygon")
            if not polygon or len(polygon) < 3:
                continue
            try:
                points = QPolygonF([
                    QtCore.QPointF(float(point[0]), float(point[1]))
                    for point in polygon
                ])
            except (TypeError, ValueError, IndexError):
                continue
            item = QGraphicsPolygonItem(points)
            item.setPen(QPen(QColor("#22C55E"), 0))
            item.setBrush(QBrush(Qt.BrushStyle.NoBrush))
            item.setZValue(20)
            self.graphics_scene.addItem(item)
            self._overlay_items.append(item)

    def fit_image(self):
        if not self.has_image():
            return
        width, height = self.image_size
        self.resetTransform()
        if height > 2 * width:
            # Industrial line scans: fit the width and allow vertical scrolling,
            # rather than shrinking the entire tall image into a narrow strip.
            scale = min(max(0.01, (self.viewport().width() - 28) / float(width)), 1.0)
            self.scale(scale, scale)
            self._fit_scale = scale
            self.horizontalScrollBar().setValue(0)
            self.verticalScrollBar().setValue(0)
        else:
            self.fitInView(self.graphics_scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
            self._fit_scale = max(1e-6, self.transform().m11())
        self._auto_fit = True
        self.zoom_changed.emit(self.zoom_ratio())

    def zoom_ratio(self) -> float:
        current = max(1e-8, self.transform().m11())
        base = max(1e-8, self._fit_scale)
        return current / base

    def zoom_by(self, factor: float):
        if not self.has_image():
            return
        current = self.transform().m11()
        minimum = self._fit_scale * 0.25
        maximum = self._fit_scale * 20.0
        target = max(minimum, min(maximum, current * float(factor)))
        if current <= 0 or abs(target - current) < 1e-8:
            return
        self.scale(target / current, target / current)
        self._auto_fit = False
        self.zoom_changed.emit(self.zoom_ratio())

    def wheelEvent(self, event: QtGui.QWheelEvent):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom_by(1.2 if event.angleDelta().y() > 0 else 1 / 1.2)
            event.accept()
            return
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            delta = event.angleDelta().y()
            self.horizontalScrollBar().setValue(
                self.horizontalScrollBar().value() - (delta // 2)
            )
            event.accept()
            return
        super().wheelEvent(event)

    def mouseDoubleClickEvent(self, event: QtGui.QMouseEvent):
        if self.has_image() and event.button() == Qt.MouseButton.LeftButton:
            self.image_double_clicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event: QtGui.QMouseEvent):
        point = event.position().toPoint()
        if event.button() == Qt.MouseButton.RightButton and self.has_image():
            self._panning = True
            self._pan_last = point
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._roi_mode
            and self.has_image()
        ):
            self._drawing = True
            self._draw_start = self._clamped_scene_point(point)
            self._temp_roi = QGraphicsRectItem(QtCore.QRectF(self._draw_start, self._draw_start))
            self._temp_roi.setPen(QPen(QColor("#F43F5E"), 0, Qt.PenStyle.DashLine))
            self._temp_roi.setBrush(QBrush(Qt.BrushStyle.NoBrush))
            self._temp_roi.setZValue(30)
            self.graphics_scene.addItem(self._temp_roi)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QtGui.QMouseEvent):
        point = event.position().toPoint()
        if self._panning and self._pan_last is not None:
            delta = point - self._pan_last
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - delta.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())
            self._pan_last = point
            event.accept()
            return
        if self._drawing and self._draw_start is not None and self._temp_roi is not None:
            current = self._clamped_scene_point(point)
            self._temp_roi.setRect(QtCore.QRectF(self._draw_start, current).normalized())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent):
        if event.button() == Qt.MouseButton.RightButton and self._panning:
            self._panning = False
            self._pan_last = None
            self.setCursor(
                Qt.CursorShape.CrossCursor if self._roi_mode else Qt.CursorShape.ArrowCursor
            )
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._drawing:
            end = self._clamped_scene_point(event.position().toPoint())
            start = self._draw_start if self._draw_start is not None else end
            rect = QtCore.QRectF(start, end).normalized()
            self._drawing = False
            self._draw_start = None
            if self._temp_roi is not None:
                self.graphics_scene.removeItem(self._temp_roi)
                self._temp_roi = None
            if rect.width() >= 5 and rect.height() >= 5:
                self.roi_created.emit((
                    int(rect.left()), int(rect.top()),
                    int(rect.right()), int(rect.bottom()),
                ))
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._auto_fit and self.has_image():
            QtCore.QTimer.singleShot(0, self.fit_image)


class OCRStudioPageQt6(QWidget):
    toast_requested = pyqtSignal(str, str)

    def __init__(self, user=None, parent=None):
        super().__init__(parent)
        self.user = user or {}
        self.config = get_config()
        self.settings = QtCore.QSettings("EYRES AI", "Inspection Platform")
        default_output = self.config.data_dir / "ocr_studio" / "outputs"
        configured_output = self.settings.value("ocr_studio/output_dir", str(default_output))
        self.output_root = Path(str(configured_output)).expanduser()
        self.output_root.mkdir(parents=True, exist_ok=True)

        self.images: list[Path] = []
        self.index = -1
        self.rois_by_path: dict[str, list[tuple[int, int, int, int]]] = {}
        self.results_by_path: dict[str, dict[str, Any]] = {}
        self.worker: OCRWorker | None = None
        self.current_output_dir: Path | None = None
        self._displayed_payload: dict[str, Any] = {}
        self._table_readings: list[dict[str, Any]] = []
        self._loaded_ok = False
        self._run_in_progress = False

        self._build()
        self._style()
        self._refresh_model_status()
        self._update_navigation()

    # ---------------- Shared card helpers ----------------
    def _card(self, title: str):
        frame = QFrame(objectName="PanelCard")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)
        layout.addWidget(QLabel(title, objectName="CardTitle"))
        return frame, layout

    def _compact_button(self, text: str, object_name: str = "ToolButton", checkable=False):
        button = QPushButton(text)
        button.setObjectName(object_name)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setMinimumHeight(34)
        button.setCheckable(checkable)
        return button

    # ---------------- UI ----------------
    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(10)

        toolbar = QFrame(objectName="ToolbarCard")
        tools = QHBoxLayout(toolbar)
        self._toolbar_layout = tools
        tools.setContentsMargins(14, 10, 14, 10)
        tools.setSpacing(8)
        title = QVBoxLayout()
        title.setSpacing(2)
        title.addWidget(QLabel("INSPECTION WORKSPACE", objectName="SectionKicker"))
        title.addWidget(QLabel("Text recognition", objectName="WorkspaceTitle"))
        tools.addLayout(title)
        action_row = QHBoxLayout()
        action_row.setSpacing(6)
        self.btn_open_image = self._compact_button("Open images", "SecondaryButton")
        self.btn_open_folder = self._compact_button("Open folder", "SecondaryButton")
        self.btn_run = self._compact_button("Run inspection", "PrimaryButton")
        self.btn_batch = self._compact_button("Run batch", "PrimaryOutlineButton")
        self.btn_stop = self._compact_button("Stop", "DangerButton")
        self.btn_stop.setToolTip("Finish the current image, then stop the batch.")
        self.btn_stop.hide()
        for button in (self.btn_open_image, self.btn_open_folder, self.btn_run, self.btn_batch, self.btn_stop):
            action_row.addWidget(button)
        tools.addLayout(action_row)
        tools.setStretch(0, 1)
        root.addWidget(toolbar)

        metrics = QGridLayout()
        self._metrics_layout = metrics
        self._compact_workspace = False
        metrics.setSpacing(10)
        self.metric_images = self._metric_card("IMAGES", "0", "In current workspace")
        self.metric_regions = self._metric_card("READINGS", "—", "Recognition candidates")
        self.metric_review = self._metric_card("NEEDS REVIEW", "—", "Flagged candidates")
        self.metric_engine = self._metric_card("ENGINE", "CRAFT + OCR", "Paddle auto · CRAFT auto device")
        self._metric_cards = (self.metric_images, self.metric_regions, self.metric_review, self.metric_engine)
        for column, card in enumerate(self._metric_cards):
            metrics.addWidget(card, 0, column)
            metrics.setColumnStretch(column, 1)
        root.addLayout(metrics)

        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_splitter.setChildrenCollapsible(False)
        self.main_splitter.setHandleWidth(8)
        self.main_splitter.addWidget(self._build_preview_panel())
        self.inspector_tabs = QTabWidget(objectName="InspectorTabs")
        self.inspector_tabs.setDocumentMode(True)
        self.inspector_tabs.setMinimumWidth(365)
        self.inspector_tabs.addTab(self._build_results_panel(), "Results")
        self.inspector_tabs.addTab(self._build_settings_panel(), "Settings")
        self.inspector_tabs.addTab(self._build_log_panel(), "Activity")
        self.main_splitter.addWidget(self.inspector_tabs)
        self.main_splitter.setStretchFactor(0, 7)
        self.main_splitter.setStretchFactor(1, 4)
        self.main_splitter.setSizes([940, 490])
        root.addWidget(self.main_splitter, 1)

        status = QFrame(objectName="StatusStrip")
        status_layout = QHBoxLayout(status)
        status_layout.setContentsMargins(12, 8, 12, 8)
        status_layout.setSpacing(12)
        self.status_label = QLabel("Ready  •  Open images to begin", objectName="StatusText")
        self.status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.progress = QProgressBar()
        self.progress.setFixedWidth(155)
        self.progress.setFixedHeight(18)
        self.progress.setTextVisible(True)
        self.progress.hide()
        self.model_status = QLabel("CRAFT weights: checking…", objectName="ModelStatus")
        status_layout.addWidget(self.status_label, 1)
        status_layout.addWidget(self.progress)
        status_layout.addWidget(self.model_status)
        root.addWidget(status)

        self.btn_open_image.clicked.connect(self.open_images)
        self.btn_open_folder.clicked.connect(self.open_folder)
        self.btn_previous.clicked.connect(lambda: self.change_image(-1))
        self.btn_next.clicked.connect(lambda: self.change_image(1))
        self.btn_draw_roi.toggled.connect(self._toggle_roi_mode)
        self.btn_clear_roi.clicked.connect(self.clear_current_rois)
        self.btn_zoom_out.clicked.connect(lambda: self.image_view.zoom_by(1 / 1.25))
        self.btn_zoom_in.clicked.connect(lambda: self.image_view.zoom_by(1.25))
        self.btn_fit.clicked.connect(self.image_view.fit_image)
        self.btn_run.clicked.connect(lambda: self.start_ocr(batch=False))
        self.btn_batch.clicked.connect(lambda: self.start_ocr(batch=True))
        self.btn_stop.clicked.connect(self.stop_ocr)
        self.chk_whole_image.toggled.connect(self._on_whole_image_toggled)
        self.chk_whole_image.toggled.connect(lambda checked: self._refresh_image_meta())
        self.results_table.itemSelectionChanged.connect(self._show_selected_reading)
        self.review_filter.currentIndexChanged.connect(self._filter_results)

    def set_viewport_size(self, size):
        """Reflow OCR controls based on available page width, not image width."""
        if not hasattr(self, "main_splitter"):
            return
        compact = size.width() < 900
        if compact == self._compact_workspace:
            return
        self._compact_workspace = compact
        self._toolbar_layout.setDirection(QtWidgets.QBoxLayout.Direction.TopToBottom if compact else QtWidgets.QBoxLayout.Direction.LeftToRight)
        for card in self._metric_cards:
            self._metrics_layout.removeWidget(card)
        columns = 2 if compact else 4
        for index, card in enumerate(self._metric_cards):
            self._metrics_layout.addWidget(card, index // columns, index % columns)
        for column in range(4):
            self._metrics_layout.setColumnStretch(column, 1 if column < columns else 0)
        self.main_splitter.setOrientation(Qt.Orientation.Vertical if compact else Qt.Orientation.Horizontal)
        self.main_splitter.setSizes([420, 360] if compact else [940, 490])
        self.updateGeometry()

    def _metric_card(self, title, value, description):
        card = QFrame(objectName="MetricCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(3)
        layout.addWidget(QLabel(title, objectName="MetricTitle"))
        value_label = QLabel(value, objectName="MetricValue")
        layout.addWidget(value_label)
        hint = QLabel(description, objectName="MetricHint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        card.metric_hint = hint
        card.metric_value = value_label
        card.setMinimumHeight(72)
        return card

    def _build_log_panel(self):
        card, layout = self._card("Run activity")
        hint = QLabel("Model loading, detection progress and diagnostic errors appear here.", objectName="HintText")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.log_view = QPlainTextEdit(objectName="ActivityLog")
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(3000)
        self.log_view.setPlaceholderText("OCR processing events will appear here…")
        layout.addWidget(self.log_view, 1)
        copy = self._compact_button("Copy diagnostic log", "SecondaryButton")
        copy.clicked.connect(lambda: QtWidgets.QApplication.clipboard().setText(self.log_view.toPlainText()))
        layout.addWidget(copy)
        self._append_log("Workspace initialized")
        return card

    def _append_log(self, message):
        if hasattr(self, "log_view"):
            stamp = QtCore.QTime.currentTime().toString("HH:mm:ss")
            self.log_view.appendPlainText(f"[{stamp}] {message}")

    def _build_settings_panel(self):
        holder = QFrame()
        holder.setMinimumWidth(300)
        holder.setMaximumWidth(16777215)
        outer = QVBoxLayout(holder)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll)

        host = QWidget()
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.setSpacing(9)
        scroll.setWidget(host)

        card, card_layout = self._card("OCR Settings")
        kicker = QLabel("DETECTION & RECOGNITION", objectName="SectionKicker")
        card_layout.addWidget(kicker)

        self.chk_whole_image = QCheckBox("Scan entire image")
        self.chk_auto_rotate = QCheckBox("Auto-rotate text regions")
        self.chk_tile_large = QCheckBox("Tile large images")
        self.chk_save_debug = QCheckBox("Save debug outputs")
        self.chk_auto_rotate.setChecked(True)
        self.chk_tile_large.setChecked(True)
        self.chk_save_debug.setChecked(False)
        for check in (
            self.chk_whole_image, self.chk_auto_rotate,
            self.chk_tile_large, self.chk_save_debug,
        ):
            card_layout.addWidget(check)

        hint = QLabel(
            "ROI mode: draw one or more regions in the image. Enable whole-image scanning to inspect every region. "
            "Tiling retains detail in large line-scan images.",
            objectName="HintText",
        )
        hint.setWordWrap(True)
        card_layout.addWidget(hint)
        self.btn_release_models = self._compact_button("Release cached OCR models", "SecondaryButton")
        self.btn_release_models.clicked.connect(self._release_cached_models)
        card_layout.addWidget(self.btn_release_models)
        layout.addWidget(card)

        card, card_layout = self._card("Output Location")
        self.output_path_label = QLabel(str(self.output_root), objectName="PathValue")
        self.output_path_label.setWordWrap(True)
        card_layout.addWidget(self.output_path_label)
        self.btn_browse_output = self._compact_button("Choose Output Folder", "SecondaryButton")
        self.btn_browse_output.clicked.connect(self.browse_output)
        card_layout.addWidget(self.btn_browse_output)
        layout.addWidget(card)

        card, card_layout = self._card("Model Information")
        self.model_detail = QLabel(
            "CRAFT text detection • PaddleOCR recognition\n"
            "Primary and secondary readings are compared. Disagreement is flagged for review.",
            objectName="HintText",
        )
        self.model_detail.setWordWrap(True)
        card_layout.addWidget(self.model_detail)
        model_path = QLabel(f"Shared model: {shared_model_path()}", objectName="SmallMeta")
        model_path.setWordWrap(True)
        card_layout.addWidget(model_path)
        layout.addWidget(card)
        layout.addStretch(1)
        return holder

    def _build_preview_panel(self):
        card = QFrame(objectName="PanelCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 14, 14, 12)
        layout.setSpacing(9)
        header = QHBoxLayout()
        header.addWidget(QLabel("Image workspace", objectName="CardTitle"))
        header.addStretch(1)
        self.scope_label = QLabel("ROI MODE", objectName="ScopeLabel")
        header.addWidget(self.scope_label)
        layout.addLayout(header)
        self.image_meta = QLabel("No image loaded", objectName="SmallMeta")
        self.image_meta.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.image_meta)

        controls = QHBoxLayout()
        controls.setSpacing(5)
        self.btn_previous = self._compact_button("‹")
        self.btn_next = self._compact_button("›")
        self.btn_previous.setToolTip("Previous image")
        self.btn_next.setToolTip("Next image")
        self.btn_draw_roi = self._compact_button("Draw ROI", checkable=True)
        self.btn_clear_roi = self._compact_button("Clear ROI")
        self.btn_zoom_out = self._compact_button("−", "ZoomButton")
        self.btn_zoom_in = self._compact_button("+", "ZoomButton")
        self.btn_fit = self._compact_button("Fit", "ZoomButton")
        for button in (self.btn_previous, self.btn_next, self.btn_draw_roi, self.btn_clear_roi):
            controls.addWidget(button)
        controls.addStretch(1)
        for button in (self.btn_zoom_out, self.btn_zoom_in, self.btn_fit):
            controls.addWidget(button)
        layout.addLayout(controls)
        self.image_view = OCRImageView()
        self.image_view.roi_created.connect(self._on_roi_created)
        self.image_view.zoom_changed.connect(self._on_zoom_changed)
        self.image_view.image_double_clicked.connect(self._open_zoom_dialog)
        layout.addWidget(self.image_view, 1)
        self.image_view.graphics_scene.setSceneRect(0, 0, 640, 320)
        placeholder = self.image_view.graphics_scene.addText("Open an image or folder to begin")
        placeholder.setDefaultTextColor(QColor("#CBD5E1"))
        placeholder.setFont(QtGui.QFont("Segoe UI", 13))
        placeholder.setPos(165, 145)
        hint = QLabel("Red dashed: selected ROI   •   Green: OCR candidate   •   Right-drag: pan   •   Ctrl + wheel: zoom", objectName="HintText")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        return card

    def _build_results_panel(self):
        holder = QFrame()
        holder.setMinimumWidth(350)
        layout = QVBoxLayout(holder)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)

        card, card_layout = self._card("Recognition Results")
        self.results_count = QLabel("No results yet", objectName="ResultsCount")
        self.results_count.setWordWrap(True)
        card_layout.addWidget(self.results_count)
        note = QLabel(
            "Recognized text is a candidate, not verified ground truth. Review flagged readings against the image.",
            objectName="HintText",
        )
        note.setWordWrap(True)
        card_layout.addWidget(note)

        self.review_filter = QComboBox()
        self.review_filter.addItems(["All readings", "Needs review only"])
        card_layout.addWidget(self.review_filter)
        self.results_table = QTableWidget(0, 4)
        self.results_table.setObjectName("OCRResultsTable")
        self.results_table.setHorizontalHeaderLabels(["ROI", "Recognized text", "Conf.", "Status"])
        self.results_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.results_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.results_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.results_table.setAlternatingRowColors(True)
        self.results_table.setWordWrap(True)
        self.results_table.verticalHeader().setVisible(False)
        self.results_table.verticalHeader().setDefaultSectionSize(38)
        self.results_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.results_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.results_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.results_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        card_layout.addWidget(self.results_table, 1)

        self.reading_detail = QLabel("Select a reading to inspect its source and review reason.", objectName="ReadingDetail")
        self.reading_detail.setWordWrap(True)
        self.reading_detail.setMaximumHeight(100)
        self.reading_detail.setTextFormat(Qt.TextFormat.PlainText)
        self.reading_detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        card_layout.addWidget(self.reading_detail)
        actions = QGridLayout()
        actions.setHorizontalSpacing(6)
        actions.setVerticalSpacing(6)
        self.btn_copy = self._compact_button("Copy Text", "SecondaryButton")
        self.btn_export = self._compact_button("Export Excel", "PrimaryOutlineButton")
        self.btn_open_output = self._compact_button("Open Output Folder", "ToolButton")
        actions.addWidget(self.btn_copy, 0, 0)
        actions.addWidget(self.btn_export, 0, 1)
        actions.addWidget(self.btn_open_output, 1, 0, 1, 2)
        card_layout.addLayout(actions)
        self.btn_copy.clicked.connect(self.copy_text)
        self.btn_export.clicked.connect(self.export_excel)
        self.btn_open_output.clicked.connect(self.open_output_folder)
        self.btn_copy.setEnabled(False)
        self.btn_export.setEnabled(False)
        self.btn_open_output.setEnabled(False)
        layout.addWidget(card, 1)
        return holder

    def _open_zoom_dialog(self):
        path = self.current_image()
        if path is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(f"Image Viewer — {path.name}")
        dialog.resize(1100, 800)
        dialog_layout = QVBoxLayout(dialog)
        controls = QHBoxLayout()
        zoom_out = QPushButton("Zoom −")
        zoom_in = QPushButton("Zoom +")
        fit = QPushButton("Fit")
        controls.addWidget(zoom_out)
        controls.addWidget(zoom_in)
        controls.addWidget(fit)
        controls.addStretch(1)
        dialog_layout.addLayout(controls)
        viewer = OCRImageView(dialog)
        viewer.load_image(path)
        viewer.set_rois(self.rois_by_path.get(str(path.resolve()), []))
        payload = self.results_by_path.get(str(path.resolve()), {})
        viewer.set_ocr_polygons(payload.get("readings", []))
        dialog_layout.addWidget(viewer, 1)
        zoom_out.clicked.connect(lambda: viewer.zoom_by(1 / 1.25))
        zoom_in.clicked.connect(lambda: viewer.zoom_by(1.25))
        fit.clicked.connect(viewer.fit_image)
        dialog.exec()

    # ---------------- Image navigation / ROI ----------------
    def open_images(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Select inspection images",
            "",
            "Images (*.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp)",
        )
        if paths:
            self.set_images([Path(path) for path in paths])

    def open_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Select image folder")
        if not folder:
            return
        paths = sorted(
            path for path in Path(folder).iterdir()
            if path.is_file() and path.suffix.lower() in SUPPORTED_IMAGE_SUFFIXES
        )
        self.set_images(paths)

    def set_images(self, paths: list[Path]):
        valid = [Path(path) for path in paths if Path(path).is_file() and Path(path).suffix.lower() in SUPPORTED_IMAGE_SUFFIXES]
        if not valid:
            QMessageBox.information(self, "No images", "No supported image files were selected.")
            return
        self.images = valid
        self.metric_images.metric_value.setText(str(len(valid)))
        self.index = 0
        self._show_current_image()
        self._update_navigation()

    def current_image(self) -> Path | None:
        return self.images[self.index] if 0 <= self.index < len(self.images) else None

    def change_image(self, delta: int):
        if not self.images:
            return
        self.index = (self.index + delta) % len(self.images)
        self._show_current_image()
        self._update_navigation()

    def _show_current_image(self):
        path = self.current_image()
        if path is None:
            return
        self._loaded_ok = False
        try:
            width, height = self.image_view.load_image(path)
            self._loaded_ok = True
            key = str(path.resolve())
            rois = self.rois_by_path.get(key, [])
            self.image_view.set_rois(rois)
            payload = self.results_by_path.get(key)
            if payload:
                self.image_view.set_ocr_polygons(payload.get("readings", []))
                self._display_results(payload)
            else:
                self.image_view.set_ocr_polygons([])
                self._clear_results("No OCR results for this image yet")
            self.image_meta.setText(
                f"{self.index + 1}/{len(self.images)}  •  {path.name}  •  {width:,} × {height:,} px  •  "
                f"{len(rois)} ROI(s)"
            )
            self.status_label.setText(f"Loaded {path.name}")
            self._toggle_roi_mode(self.btn_draw_roi.isChecked())
            self._update_output_actions()
        except Exception as exc:
            QMessageBox.critical(self, "Image load failed", f"Unable to load image:\n{path}\n\n{exc}")
            self.image_view.graphics_scene.clear()
            self.image_view.image_item = None
            self.image_view._roi_items.clear()
            self.image_view._overlay_items.clear()
            self.image_view._temp_roi = None
            self.image_view._drawing = False
            self.image_view.image_size = (0, 0)
            self._clear_results("Unable to load selected image")
            self.image_meta.setText(path.name)
            self.status_label.setText("Image load failed")

    def _update_navigation(self):
        count = len(self.images)
        running = self._run_in_progress
        self.btn_previous.setEnabled(count > 1 and not running)
        self.btn_next.setEnabled(count > 1 and not running)
        has_image = self._loaded_ok and self.current_image() is not None
        self.btn_draw_roi.setEnabled(has_image and not running and not self.chk_whole_image.isChecked())
        self.btn_clear_roi.setEnabled(has_image and not running)
        for button in (self.btn_zoom_out, self.btn_zoom_in, self.btn_fit):
            button.setEnabled(has_image)
        self.btn_run.setEnabled(has_image and not running)
        self.btn_batch.setEnabled(count > 0 and not running)
        self.btn_open_image.setEnabled(not running)
        self.btn_open_folder.setEnabled(not running)
        for widget in (self.chk_whole_image, self.chk_auto_rotate, self.chk_tile_large, self.chk_save_debug, self.btn_browse_output, self.btn_release_models):
            widget.setEnabled(not running)
        self.btn_stop.setVisible(running)
        if not running:
            self.btn_stop.setEnabled(True)
        self._refresh_image_meta()

    def _refresh_image_meta(self):
        whole = self.chk_whole_image.isChecked()
        self.scope_label.setText("FULL IMAGE" if whole else "ROI MODE")
        path = self.current_image()
        if path is None or not self._loaded_ok:
            return
        width, height = self.image_view.image_size
        count = len(self.rois_by_path.get(str(path.resolve()), []))
        self.image_meta.setText(f"{self.index + 1}/{len(self.images)}  •  {path.name}  •  {width:,} × {height:,} px  •  {count} ROI  •  {self.image_view.zoom_ratio():.2f}×")
        self.image_meta.setToolTip(self.image_meta.text())

    def _toggle_roi_mode(self, enabled: bool):
        enabled = bool(enabled) and not self.chk_whole_image.isChecked() and not self._run_in_progress and self._loaded_ok
        self.image_view.set_roi_mode(enabled)
        self.btn_draw_roi.setChecked(enabled)
        self.btn_draw_roi.setText("Drawing ROI" if enabled else "Draw ROI")

    def _on_whole_image_toggled(self, enabled: bool):
        if enabled:
            self._toggle_roi_mode(False)
        self.btn_draw_roi.setEnabled(self.current_image() is not None and not enabled)
        self._update_navigation()

    def _on_roi_created(self, roi):
        path = self.current_image()
        if path is None:
            return
        key = str(path.resolve())
        self.rois_by_path.setdefault(key, []).append(tuple(map(int, roi)))
        self.image_view.set_rois(self.rois_by_path[key])
        self.image_meta.setText(
            f"{self.index + 1}/{len(self.images)}  •  {path.name}  •  "
            f"{self.image_view.image_size[0]:,} × {self.image_view.image_size[1]:,} px  •  "
            f"{len(self.rois_by_path[key])} ROI(s)"
        )
        self._refresh_image_meta()
        self.status_label.setText(f"ROI #{len(self.rois_by_path[key])} added")

    def clear_current_rois(self):
        path = self.current_image()
        if path is None:
            return
        self.rois_by_path[str(path.resolve())] = []
        self.image_view.clear_rois()
        self.image_meta.setText(
            f"{self.index + 1}/{len(self.images)}  •  {path.name}  •  "
            f"{self.image_view.image_size[0]:,} × {self.image_view.image_size[1]:,} px  •  0 ROI(s)"
        )
        self._refresh_image_meta()
        self.status_label.setText("ROI selections cleared")

    def _on_zoom_changed(self, zoom: float):
        self._refresh_image_meta()

    # ---------------- OCR execution ----------------
    def _worker_running(self) -> bool:
        return self._run_in_progress

    def start_ocr(self, batch: bool = False):
        if self._worker_running():
            QMessageBox.information(self, "OCR running", "An OCR run is already in progress.")
            return
        if not self.images:
            QMessageBox.information(self, "No image", "Open an image or folder first.")
            return

        selected = self.images[:] if batch else [self.current_image()]
        selected = [path for path in selected if path is not None]
        whole = self.chk_whole_image.isChecked()
        jobs = []
        for path in selected:
            key = str(path.resolve())
            jobs.append({"path": str(path), "rois": list(self.rois_by_path.get(key, []))})

        if not whole and not batch and jobs and not jobs[0]["rois"]:
            QMessageBox.information(
                self,
                "Select an ROI",
                "Draw one or more ROIs on the image, or enable 'Scan entire image'.",
            )
            return
        if not whole and batch and not any(job["rois"] for job in jobs):
            QMessageBox.information(
                self,
                "No ROIs selected",
                "No image in this batch has a saved ROI. Enable 'Scan entire image' or draw ROIs first.",
            )
            return

        self.output_root.mkdir(parents=True, exist_ok=True)
        options = {
            "whole_image": whole,
            "auto_rotate": self.chk_auto_rotate.isChecked(),
            "tile_large": self.chk_tile_large.isChecked(),
            "save_debug": self.chk_save_debug.isChecked(),
        }
        self.worker = OCRWorker(jobs, self.output_root, options, parent=self)
        self.worker.log_message.connect(self._on_worker_log)
        self.worker.progress_changed.connect(self._on_worker_progress)
        self.worker.image_completed.connect(self._on_image_completed)
        self.worker.finished_summary.connect(self._on_worker_completed)
        self.worker.failed.connect(self._on_worker_failed)
        self.worker.finished.connect(self._on_worker_thread_finished)

        self._run_in_progress = True
        self._toggle_roi_mode(False)
        self._update_navigation()
        self.inspector_tabs.setCurrentIndex(2)
        self.progress.setRange(0, 0)
        self.progress.show()
        self.status_label.setText("Preparing OCR models…")
        self._append_log("Starting inspection run")
        # Invalidate old results for the images being re-inspected. Each run has a separate output directory.
        for job in jobs:
            self.results_by_path.pop(str(Path(job["path"]).resolve()), None)
        self.image_view.set_ocr_polygons([])
        self._clear_results("Inspection in progress…")
        self.worker.start()

    def stop_ocr(self):
        if self.worker is not None and self._run_in_progress:
            self.worker.requestInterruption()
            self.btn_stop.setEnabled(False)
            self.status_label.setText("Stop requested; finishing current image…")
            self._append_log("Operator requested stop after current image.")

    def _on_worker_log(self, message: str):
        self.status_label.setText(str(message).splitlines()[0][:160] if str(message) else "")
        self.status_label.setToolTip(str(message))
        self._append_log(str(message))

    def _on_worker_progress(self, current: int, total: int, message: str):
        self.progress.setRange(0, max(1, int(total)))
        self.progress.setValue(min(int(current), max(1, int(total))))
        self.status_label.setText(str(message).splitlines()[0][:160] if str(message) else "")
        self.status_label.setToolTip(str(message))
        self._append_log(str(message))

    def _on_image_completed(self, payload: dict[str, Any]):
        meta = payload.get("meta", {})
        devices = "/".join(meta.get("paddle_devices_used", [])) or meta.get("paddle_device", "auto")
        self.metric_engine.metric_hint.setText(f"Paddle {devices} · CRAFT {meta.get('craft_device', 'auto')}")
        key = str(Path(payload["image_path"]).resolve())
        self.results_by_path[key] = payload
        if self.current_image() is not None and str(self.current_image().resolve()) == key:
            self.current_output_dir = Path(payload["output_dir"])
            self.image_view.set_ocr_polygons(payload.get("readings", []))
            self._display_results(payload)
            self._update_output_actions()

    def _on_worker_completed(self, summary: dict[str, Any]):
        processed = int(summary.get("processed", 0))
        skipped = int(summary.get("skipped", 0))
        cancelled = bool(summary.get("cancelled", False))
        label = "OCR cancelled after the current image" if cancelled else "OCR completed"
        self.status_label.setText(
            f"{label} • {processed} processed • {skipped} skipped"
        )
        self.inspector_tabs.setCurrentIndex(0)
        self.toast_requested.emit(
            "OCR completed" if not cancelled else "OCR stopped",
            f"{processed} image(s) processed; {skipped} skipped.",
        )

    def _on_worker_failed(self, details: str):
        self.status_label.setText("OCR failed  •  See Activity for diagnostics")
        self._append_log("ERROR: " + str(details))
        self.inspector_tabs.setCurrentIndex(2)
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Critical)
        dialog.setWindowTitle("OCR inspection failed")
        dialog.setText("The inspection could not finish.")
        dialog.setInformativeText("Review the Activity log. If Paddle failed to initialize, run deployment/windows/setup_ocr_runtime.ps1 in the project folder, then retry.")
        dialog.setDetailedText(str(details))
        dialog.exec()

    def _on_worker_thread_finished(self):
        self.progress.hide()
        worker = self.worker
        self.worker = None
        self._run_in_progress = False
        self._update_navigation()
        if worker is not None:
            worker.deleteLater()

    # ---------------- Results / export ----------------
    def _display_results(self, payload: dict[str, Any]):
        self._displayed_payload = payload
        readings = list(payload.get("readings", []))
        review_count = sum(bool(item.get("review_required")) for item in readings)
        self.results_count.setText(f"{len(readings)} readings  •  {review_count} need review" if readings else f"No readable text  •  {int(payload.get('crop_count') or 0)} detected crops")
        self.metric_regions.metric_value.setText(str(len(readings)))
        self.metric_review.metric_value.setText(str(review_count))
        self._filter_results()
        self.btn_copy.setEnabled(bool(readings))
        self._update_output_actions(payload)

    def _filter_results(self, *_):
        readings = list(self._displayed_payload.get("readings", []))
        if self.review_filter.currentIndex() == 1:
            readings = [item for item in readings if item.get("review_required")]
        self._table_readings = readings
        self.results_table.setRowCount(0)
        for row, reading in enumerate(readings):
            self.results_table.insertRow(row)
            confidence = reading.get("confidence")
            try:
                confidence_text = f"{float(confidence) * 100:.1f}%"
            except (TypeError, ValueError):
                confidence_text = "—"
            needs_review = bool(reading.get("review_required"))
            values = [str(reading.get("roi_id", "—")), str(reading.get("text") or ""), confidence_text, "Review" if needs_review else "Candidate"]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if column != 1:
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if column == 3:
                    cell.setForeground(QColor("#B45309" if needs_review else GREEN))
                    cell.setFont(QtGui.QFont("Segoe UI", 9, QtGui.QFont.Weight.DemiBold))
                cell.setToolTip(value if column != 3 else str(reading.get("review_reason") or value))
                self.results_table.setItem(row, column, cell)
        self.reading_detail.setText("Select a reading to inspect its source and review reason.")

    def _show_selected_reading(self):
        row = self.results_table.currentRow()
        if not 0 <= row < len(self._table_readings):
            return
        item = self._table_readings[row]
        self.reading_detail.setText(f"Source: {item.get('source') or 'OCR recognition'}\nReview: {item.get('review_reason') or 'No review flag; manual verification still required.'}")
        polygon = item.get("polygon")
        if polygon and len(polygon) >= 3:
            try:
                points = QPolygonF([QtCore.QPointF(float(x), float(y)) for x, y in polygon])
                bounds = points.boundingRect()
                self.image_view.centerOn(bounds.center())
            except (ValueError, TypeError):
                pass

    def _clear_results(self, message: str):
        self.results_count.setText(message)
        self._displayed_payload = {}
        self._table_readings = []
        self.reading_detail.setText("Select a reading to inspect its source and review reason.")
        self.metric_regions.metric_value.setText("—")
        self.metric_review.metric_value.setText("—")
        self.results_table.setRowCount(0)
        self.btn_copy.setEnabled(False)
        self.btn_export.setEnabled(False)
        self.btn_open_output.setEnabled(False)
        self.current_output_dir = None

    def _update_output_actions(self, payload: dict[str, Any] | None = None):
        path = self.current_image()
        if path is None:
            self.btn_export.setEnabled(False)
            self.btn_open_output.setEnabled(False)
            return
        payload = payload or self.results_by_path.get(str(path.resolve()), {})
        output_dir = Path(payload.get("output_dir") or "") if payload.get("output_dir") else None
        workbook = Path(payload.get("workbook_path") or "") if payload.get("workbook_path") else None
        self.current_output_dir = output_dir
        self.btn_export.setEnabled(bool(workbook and workbook.is_file()))
        self.btn_open_output.setEnabled(bool(output_dir and output_dir.is_dir()))

    def copy_text(self):
        path = self.current_image()
        if path is None:
            return
        payload = self.results_by_path.get(str(path.resolve()), {})
        readings = payload.get("readings", [])
        text = "\n".join(str(item.get("text") or "").strip() for item in readings if str(item.get("text") or "").strip())
        if not text:
            self.status_label.setText("No OCR text to copy")
            return
        QtWidgets.QApplication.clipboard().setText(text)
        self.status_label.setText("Recognized text copied to clipboard")

    def export_excel(self):
        path = self.current_image()
        if path is None:
            return
        payload = self.results_by_path.get(str(path.resolve()), {})
        workbook = Path(payload.get("workbook_path") or "") if payload.get("workbook_path") else None
        if workbook is None or not workbook.is_file():
            QMessageBox.information(self, "Excel unavailable", "The OCR run did not create a recognition workbook.")
            return
        target, _ = QFileDialog.getSaveFileName(
            self,
            "Export OCR workbook",
            str(Path.home() / f"{path.stem}_ocr.xlsx"),
            "Excel Workbook (*.xlsx)",
        )
        if not target:
            return
        if not target.lower().endswith(".xlsx"):
            target += ".xlsx"
        try:
            shutil.copy2(workbook, target)
            self.status_label.setText(f"Excel exported: {target}")
            self.toast_requested.emit("Excel exported", target)
        except OSError as exc:
            QMessageBox.critical(self, "Export failed", str(exc))

    def open_output_folder(self):
        if self.current_output_dir is None or not self.current_output_dir.is_dir():
            return
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(self.current_output_dir)))

    def browse_output(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose OCR output folder", str(self.output_root))
        if not folder:
            return
        self.output_root = Path(folder)
        self.output_root.mkdir(parents=True, exist_ok=True)
        self.settings.setValue("ocr_studio/output_dir", str(self.output_root))
        self.output_path_label.setText(str(self.output_root))

    # ---------------- Shell lifecycle ----------------
    def _refresh_model_status(self):
        self.model_status.setText(
            "CRAFT weights: available" if model_available() else "CRAFT weights: download on first run"
        )

    def refresh_context(self):
        self._refresh_model_status()
        self._update_navigation()

    def _release_cached_models(self):
        if self._run_in_progress:
            return
        release_ocr_models()
        self.metric_engine.metric_hint.setText("Paddle auto · CRAFT auto device")
        self._append_log("Cached OCR models released; next inspection will reload them.")

    def shutdown(self):
        # The OCR engine cannot be interrupted safely mid-inference. Request a
        # stop between images and wait for the current image to finish before
        # the shell destroys this page/QThread.
        if self.worker is not None and self.worker.isRunning():
            self.worker.requestInterruption()
            self.worker.wait()
        release_ocr_models()

    def _style(self):
        self.setStyleSheet("""
        QWidget { font-family: 'Segoe UI', Arial; color: #17263A; font-size: 12px; }
        QFrame#ToolbarCard, QFrame#PanelCard, QFrame#MetricCard, QFrame#StatusStrip { background: #FFFFFF; border: 1px solid #DCE4EE; border-radius: 10px; }
        QLabel#WorkspaceTitle { font-size: 19px; font-weight: 700; color: #10243B; }
        QLabel#MetricTitle, QLabel#SectionKicker { color: #64748B; font-size: 10px; font-weight: 700; }
        QLabel#MetricValue { color: #15314D; font-size: 21px; font-weight: 700; }
        QLabel#MetricHint, QLabel#SmallMeta, QLabel#HintText { color: #64748B; font-size: 11px; }
        QLabel#CardTitle { color: #10243B; font-size: 16px; font-weight: 700; }
        QLabel#ScopeLabel { color: #1856A4; background: #E9F2FF; border-radius: 5px; padding: 5px 9px; font-size: 10px; font-weight: 700; }
        QLabel#PathValue, QLabel#ReadingDetail { color: #43566E; background: #F4F7FB; border: 1px solid #DFE7F0; border-radius: 6px; padding: 9px; font-size: 11px; }
        QLabel#ResultsCount { color: #174A8B; background: #EFF6FF; border: 1px solid #DCE9FC; border-radius: 6px; padding: 8px; font-size: 12px; font-weight: 600; }
        QLabel#StatusText { color: #465C74; font-size: 11px; }
        QLabel#ModelStatus { color: #16704C; font-size: 11px; font-weight: 600; }
        QPushButton { min-height: 32px; border-radius: 6px; padding: 0 11px; font-size: 12px; font-weight: 600; }
        QPushButton#PrimaryButton { background: #2463D4; color: white; border: 1px solid #2463D4; }
        QPushButton#PrimaryButton:hover { background: #174BAF; }
        QPushButton#SecondaryButton, QPushButton#ToolButton, QPushButton#ZoomButton { background: #FFFFFF; color: #344B65; border: 1px solid #CBD7E5; }
        QPushButton#SecondaryButton:hover, QPushButton#ToolButton:hover, QPushButton#ZoomButton:hover { background: #EEF4FF; color: #1856A4; border-color: #91AED5; }
        QPushButton#ToolButton:checked { background: #E7F0FF; color: #1856A4; border: 1px solid #6498E3; }
        QPushButton#PrimaryOutlineButton { background: white; color: #2463D4; border: 1px solid #8BAEEA; }
        QPushButton#DangerButton { background: #FFF1F2; color: #B4233B; border: 1px solid #F5B9C1; }
        QPushButton:disabled { color: #A0ACBD; background: #F1F4F8; border: 1px solid #E2E8F0; }
        QCheckBox { color: #334A62; spacing: 8px; min-height: 28px; }
        QCheckBox::indicator { width: 17px; height: 17px; }
        QComboBox { background: white; border: 1px solid #CBD7E5; border-radius: 6px; padding: 6px 9px; min-height: 20px; }
        QTableWidget#OCRResultsTable { background: #FFFFFF; alternate-background-color: #F7F9FC; border: 1px solid #DCE4EE; border-radius: 6px; gridline-color: #E8EDF4; selection-background-color: #E4EFFF; selection-color: #173B70; }
        QHeaderView::section { background: #F2F5FA; color: #40546C; border: 0; border-bottom: 1px solid #DCE4EE; padding: 8px 5px; font-size: 11px; font-weight: 600; }
        QTabWidget#InspectorTabs::pane { background: transparent; border: 0; top: -1px; }
        QTabBar::tab { background: #E8EEF6; color: #53677F; border: 1px solid #DCE4EE; padding: 10px 16px; border-top-left-radius: 7px; border-top-right-radius: 7px; margin-right: 3px; }
        QTabBar::tab:selected { background: white; color: #1856A4; font-weight: 700; border-bottom-color: white; }
        QPlainTextEdit#ActivityLog { background: #F5F8FC; color: #253B55; font-family: Consolas, monospace; font-size: 11px; border: 1px solid #DCE4EE; border-radius: 6px; padding: 6px; }
        QScrollArea { background: transparent; border: 0; }
        QSplitter::handle { background: transparent; }
        QSplitter::handle:hover { background: #C4D6EC; }
        QProgressBar { background: #E8EEF7; border: 0; border-radius: 5px; text-align: center; color: #15314D; font-size: 10px; }
        QProgressBar::chunk { background: #A8C8FC; border-radius: 5px; }
        """)
