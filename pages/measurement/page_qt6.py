from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QWidget, QFrame, QLabel, QPushButton, QVBoxLayout, QHBoxLayout, QGridLayout,
    QScrollArea, QFileDialog, QMessageBox, QLineEdit, QComboBox, QDoubleSpinBox,
    QSpinBox, QSplitter, QButtonGroup, QTableWidget, QTableWidgetItem,
    QHeaderView, QProgressBar,
)

from app_core.config import get_config
from ui.qt6.icons import icon
from . import inference_utils


BLUE = "#2868E8"
BLUE_DARK = "#1E56C7"
TEXT = "#172033"
MUTED = "#65758E"
BORDER = "#CAD7E8"
SOFT = "#F7F9FD"
GREEN = "#078955"
RED = "#D83E59"
PURPLE = "#7C4DFF"
YELLOW = "#E8B000"


class NoWheelDoubleSpinBox(QDoubleSpinBox):
    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


class MetricCard(QFrame):
    def __init__(self, title: str, value: str = "—", parent=None):
        super().__init__(parent)
        self.setObjectName("MetricCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(3)
        title_label = QLabel(title, objectName="MetricTitle")
        self.value = QLabel(value, objectName="MetricValue")
        layout.addWidget(title_label)
        layout.addWidget(self.value)

    def set_value(self, value: str):
        self.value.setText(value)


class InferenceWorker(QtCore.QThread):
    result_ready = pyqtSignal(object)
    failed = pyqtSignal(str)
    _model_cache = {}

    def __init__(self, model_path: str, image_bgr: np.ndarray, confidence: float, parent=None):
        super().__init__(parent)
        self.model_path = model_path
        self.image_bgr = image_bgr.copy()
        self.confidence = float(confidence)

    def run(self):
        try:
            from ultralytics import YOLO
            model = self._model_cache.get(self.model_path)
            if model is None:
                model = YOLO(self.model_path)
                self._model_cache[self.model_path] = model
            detections = inference_utils.run_sticker_inference(
                model,
                self.image_bgr,
                conf_threshold=self.confidence,
            )
            self.result_ready.emit(detections)
        except Exception as exc:
            self.failed.emit(str(exc))


class MeasurementCanvas(QWidget):
    zoom_changed = pyqtSignal(float)
    content_changed = pyqtSignal()
    cursor_moved = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.image_bgr = None
        self.display_bgr = None
        self.base_pixmap = None
        self.zoom_factor = 1.0
        self.min_zoom = 0.10
        self.max_zoom = 8.0
        self.scroll_area = None

        self.rois = []
        self.active_roi_index = None
        self.mode = "idle"
        self.pending_scope = "segment"
        self.drag_start = None
        self.temp_rect = None

        self.boundary_lines = []
        self.boundaries_locked = False
        self.segment_calibration = []
        self.dragging_boundary = None

        self.global_mm_per_px = 1.0
        self.detections = []
        self.undo_stack = []

        self.setMouseTracking(True)
        self.setMinimumSize(480, 340)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setStyleSheet("background:#10151F;")

    # ---------------- Image / zoom ----------------
    def load_image(self, path: str):
        img = cv2.imread(path, cv2.IMREAD_UNCHANGED)
        if img is None:
            raise FileNotFoundError(f"Could not load image: {path}")
        if img.ndim == 3 and img.shape[2] == 1:
            img = img[:, :, 0]
        self.image_bgr = img
        if img.dtype != np.uint8:
            disp = cv2.normalize(img, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
        else:
            disp = img.copy()
        if disp.ndim == 2:
            disp = cv2.cvtColor(disp, cv2.COLOR_GRAY2BGR)
        self.display_bgr = disp
        rgb = cv2.cvtColor(disp, cv2.COLOR_BGR2RGB)
        h, w, ch = rgb.shape
        qimg = QImage(rgb.data, w, h, ch * w, QImage.Format.Format_RGB888)
        self.base_pixmap = QPixmap.fromImage(qimg.copy())

        self.zoom_factor = 1.0
        self.rois = []
        self.active_roi_index = None
        self.detections = []
        self.boundary_lines = []
        self.boundaries_locked = False
        self.segment_calibration = []
        self.undo_stack = []
        self.mode = "idle"
        self._refresh_size()
        self.zoom_changed.emit(self.zoom_factor)
        self.content_changed.emit()

    def _refresh_size(self):
        if self.base_pixmap is None:
            return
        self.resize(
            max(1, int(self.base_pixmap.width() * self.zoom_factor)),
            max(1, int(self.base_pixmap.height() * self.zoom_factor)),
        )
        self.update()

    def set_zoom(self, value: float):
        old = self.zoom_factor
        self.zoom_factor = max(self.min_zoom, min(self.max_zoom, float(value)))
        if abs(old - self.zoom_factor) > 1e-9:
            self._refresh_size()
            self.zoom_changed.emit(self.zoom_factor)

    def zoom_at_center(self, factor: float):
        if self.base_pixmap is None:
            return
        if self.scroll_area is None:
            self.set_zoom(factor)
            return
        viewport = self.scroll_area.viewport()
        hbar = self.scroll_area.horizontalScrollBar()
        vbar = self.scroll_area.verticalScrollBar()
        old_zoom = self.zoom_factor
        img_x = (hbar.value() + viewport.width() / 2.0) / old_zoom
        img_y = (vbar.value() + viewport.height() / 2.0) / old_zoom
        self.set_zoom(factor)
        hbar.setValue(int(img_x * self.zoom_factor - viewport.width() / 2.0))
        vbar.setValue(int(img_y * self.zoom_factor - viewport.height() / 2.0))

    def fit_to_view(self):
        if self.base_pixmap is None or self.scroll_area is None:
            return
        viewport = self.scroll_area.viewport().size()
        scale = min(
            viewport.width() / self.base_pixmap.width(),
            viewport.height() / self.base_pixmap.height(),
        )
        self.set_zoom(max(self.min_zoom, min(scale, self.max_zoom)))

    def _widget_to_image(self, point: QtCore.QPointF) -> QtCore.QPointF:
        return QtCore.QPointF(point.x() / self.zoom_factor, point.y() / self.zoom_factor)

    def _image_to_widget(self, point: QtCore.QPointF) -> QtCore.QPointF:
        return QtCore.QPointF(point.x() * self.zoom_factor, point.y() * self.zoom_factor)

    # ---------------- Calibration math ----------------
    def set_global_mm_per_px(self, value: float):
        self.global_mm_per_px = max(float(value), 1e-12)
        self.update()

    def segment_count(self) -> int:
        return len(self.boundary_lines) + 1

    def get_segment_bounds(self):
        if self.image_bgr is None:
            return []
        width = self.image_bgr.shape[1]
        edges = [0.0] + sorted(self.boundary_lines) + [float(width)]
        return [(edges[i], edges[i + 1]) for i in range(len(edges) - 1)]

    def get_segment_index(self, x: float) -> int:
        for i, boundary in enumerate(sorted(self.boundary_lines)):
            if x < boundary:
                return i
        return len(self.boundary_lines)

    def get_mm_per_px(self, x: float, axis: str) -> float:
        index = self.get_segment_index(x)
        key = "height_mm_per_px" if axis == "height" else "width_mm_per_px"
        if index < len(self.segment_calibration):
            try:
                value = float(self.segment_calibration[index].get(key) or 0)
                if value > 0:
                    return value
            except Exception:
                pass
        return self.global_mm_per_px

    def line_mm(self, a: QtCore.QPointF, b: QtCore.QPointF) -> float:
        ref_x = (a.x() + b.x()) / 2.0
        dx_mm = (b.x() - a.x()) * self.get_mm_per_px(ref_x, "width")
        dy_mm = (b.y() - a.y()) * self.get_mm_per_px(ref_x, "height")
        return math.hypot(dx_mm, dy_mm)

    def _boundary_crossings(self, a: QtCore.QPointF, b: QtCore.QPointF):
        if a.x() == b.x():
            return []
        lo, hi = sorted((a.x(), b.x()))
        crossings = []
        for boundary in sorted(self.boundary_lines):
            if lo < boundary < hi:
                t = (boundary - a.x()) / (b.x() - a.x())
                crossings.append((t, QtCore.QPointF(boundary, a.y() + t * (b.y() - a.y()))))
        return sorted(crossings, key=lambda item: item[0])

    def line_mm_split(self, a: QtCore.QPointF, b: QtCore.QPointF) -> float:
        points = [a] + [point for _, point in self._boundary_crossings(a, b)] + [b]
        return sum(self.line_mm(p1, p2) for p1, p2 in zip(points, points[1:]))

    def scoped_line_mm(self, a: QtCore.QPointF, b: QtCore.QPointF, scope: str) -> float:
        return self.line_mm_split(a, b) if scope == "master" else self.line_mm(a, b)

    def set_segment_calibration(self, rows):
        self.segment_calibration = list(rows or [])
        self.update()

    def add_boundary(self):
        if self.image_bgr is None or self.boundaries_locked:
            return
        width = self.image_bgr.shape[1]
        count = len(self.boundary_lines)
        x = width * (count + 1) / (count + 2)
        self.undo_stack.append(("boundaries", list(self.boundary_lines)))
        self.boundary_lines.append(float(x))
        self.boundary_lines.sort()
        self.content_changed.emit()
        self.update()

    def reset_boundaries(self):
        self.boundary_lines = []
        self.segment_calibration = []
        self.boundaries_locked = False
        self.content_changed.emit()
        self.update()

    # ---------------- ROI / measurement ----------------
    def set_mode(self, mode: str, scope: str = "segment"):
        self.mode = mode
        self.pending_scope = scope
        self.temp_rect = None
        if mode in ("pick_points", "circle"):
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        elif mode == "draw_roi":
            self.setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.setCursor(Qt.CursorShape.CrossCursor)
        self.update()

    def active_roi(self):
        if self.active_roi_index is None:
            return None
        if 0 <= self.active_roi_index < len(self.rois):
            return self.rois[self.active_roi_index]
        return None

    def ensure_measurement_roi(self, scope: str = "segment"):
        """Return an active ROI, creating a full-image ROI when needed.

        The standalone tool required users to draw an ROI before selecting
        measurement points.  In the integrated EYRES workflow the four-point
        and circle tools should also work immediately after image load.  A
        full-image ROI preserves the original ROI data model while making
        manual point measurement direct and predictable.
        """
        roi = self.active_roi()
        if roi is not None:
            return roi
        if self.image_bgr is None:
            return None

        height, width = self.image_bgr.shape[:2]
        roi = {
            "rect": QtCore.QRectF(0.0, 0.0, float(width), float(height)),
            "points": [],
            "measure_mode": "4point",
            "scope": str(scope or "segment"),
            "auto_full_image": True,
        }
        self.rois.append(roi)
        self.active_roi_index = len(self.rois) - 1
        self.undo_stack.append(("roi", self.active_roi_index))
        self.content_changed.emit()
        self.update()
        return roi

    def begin_point_measurement(self, mode: str, scope: str = "segment") -> bool:
        roi = self.ensure_measurement_roi(scope)
        if roi is None:
            return False
        roi["scope"] = str(scope or roi.get("scope", "segment"))
        roi["measure_mode"] = "circle" if mode == "circle" else "4point"
        roi["points"] = []
        self.mode = "circle" if mode == "circle" else "pick_points"
        self.pending_scope = roi["scope"]
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.content_changed.emit()
        self.update()
        return True

    def reset_measurements(self):
        self.rois = []
        self.active_roi_index = None
        self.detections = []
        self.undo_stack = []
        self.mode = "idle"
        self.content_changed.emit()
        self.update()

    def undo(self):
        if not self.undo_stack:
            return
        action = self.undo_stack.pop()
        if action[0] == "roi":
            index = action[1]
            if 0 <= index < len(self.rois):
                self.rois.pop(index)
                self.active_roi_index = len(self.rois) - 1 if self.rois else None
        elif action[0] == "point":
            index = action[1]
            if 0 <= index < len(self.rois) and self.rois[index]["points"]:
                self.rois[index]["points"].pop()
        elif action[0] == "boundaries":
            self.boundary_lines = action[1]
        self.content_changed.emit()
        self.update()

    def measurement(self):
        roi = self.active_roi()
        if roi is None:
            return None
        points = roi["points"]
        scope = roi.get("scope", "segment")

        if roi["measure_mode"] == "circle":
            if len(points) < 2:
                return None
            diameter_px = math.hypot(
                points[1].x() - points[0].x(),
                points[1].y() - points[0].y(),
            )
            diameter_mm = self.scoped_line_mm(points[0], points[1], scope)
            radius_mm = diameter_mm / 2.0
            return {
                "kind": "circle",
                "diameter_px": diameter_px,
                "diameter_mm": diameter_mm,
                "width_px": diameter_px,
                "height_px": diameter_px,
                "width_mm": diameter_mm,
                "height_mm": diameter_mm,
                "area_mm2": math.pi * radius_mm * radius_mm,
                "angle_deg": 0.0,
                "scope": scope,
            }

        if len(points) < 4:
            return None
        width_px = math.hypot(points[1].x() - points[0].x(), points[1].y() - points[0].y())
        height_px = math.hypot(points[3].x() - points[2].x(), points[3].y() - points[2].y())
        width_mm = self.scoped_line_mm(points[0], points[1], scope)
        height_mm = self.scoped_line_mm(points[2], points[3], scope)
        angle = math.degrees(math.atan2(points[1].y() - points[0].y(), points[1].x() - points[0].x()))
        return {
            "kind": "4point",
            "width_px": width_px,
            "height_px": height_px,
            "width_mm": width_mm,
            "height_mm": height_mm,
            "area_mm2": width_mm * height_mm,
            "angle_deg": angle,
            "scope": scope,
        }

    def detection_measurement(self, detection: dict):
        width_line = detection["width_line"]
        height_line = detection["height_line"]
        width_a = QtCore.QPointF(*width_line[0])
        width_b = QtCore.QPointF(*width_line[1])
        height_a = QtCore.QPointF(*height_line[0])
        height_b = QtCore.QPointF(*height_line[1])
        return {
            "width_mm": self.line_mm_split(width_a, width_b),
            "height_mm": self.line_mm_split(height_a, height_b),
        }

    # ---------------- Mouse interaction ----------------
    def mousePressEvent(self, event):
        if self.image_bgr is None or event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        point = self._widget_to_image(event.position())
        image_h, image_w = self.image_bgr.shape[:2]
        if not (0.0 <= point.x() < image_w and 0.0 <= point.y() < image_h):
            return

        if not self.boundaries_locked:
            for index, boundary in enumerate(self.boundary_lines):
                if abs(event.position().x() - boundary * self.zoom_factor) <= 8:
                    self.dragging_boundary = index
                    return

        if self.mode == "draw_roi":
            self.drag_start = point
            self.temp_rect = QtCore.QRectF(point, point)
        elif self.mode in ("pick_points", "circle"):
            roi = self.active_roi()
            if roi is None or not roi["rect"].contains(point):
                return
            limit = 2 if self.mode == "circle" else 4
            if len(roi["points"]) < limit:
                active_mode = self.mode
                roi["measure_mode"] = "circle" if active_mode == "circle" else "4point"
                self.undo_stack.append(("point", self.active_roi_index))
                roi["points"].append(QtCore.QPointF(point))
                if len(roi["points"]) >= limit:
                    self.mode = "idle"
                    self.setCursor(Qt.CursorShape.CrossCursor)
                self.content_changed.emit()
                self.update()
        else:
            for index in reversed(range(len(self.rois))):
                if self.rois[index]["rect"].contains(point):
                    self.active_roi_index = index
                    self.content_changed.emit()
                    self.update()
                    break

    def mouseMoveEvent(self, event):
        if self.image_bgr is None:
            return
        point = self._widget_to_image(event.position())
        self.cursor_moved.emit((int(point.x()), int(point.y())))

        if self.dragging_boundary is not None:
            x = max(1.0, min(float(self.image_bgr.shape[1] - 1), point.x()))
            self.boundary_lines[self.dragging_boundary] = x
            self.boundary_lines.sort()
            self.content_changed.emit()
            self.update()
            return

        if self.mode == "draw_roi" and self.drag_start is not None:
            self.temp_rect = QtCore.QRectF(self.drag_start, point).normalized()
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self.dragging_boundary is not None:
            self.dragging_boundary = None
            self.content_changed.emit()
            return
        if self.mode == "draw_roi" and self.temp_rect is not None:
            rect = self.temp_rect.normalized()
            if rect.width() >= 4 and rect.height() >= 4:
                roi = {
                    "rect": rect,
                    "points": [],
                    "measure_mode": "4point",
                    "scope": self.pending_scope,
                }
                self.rois.append(roi)
                self.active_roi_index = len(self.rois) - 1
                self.undo_stack.append(("roi", self.active_roi_index))
                self.content_changed.emit()
            self.drag_start = None
            self.temp_rect = None
            self.mode = "idle"
            self.update()

    def leaveEvent(self, event):
        self.cursor_moved.emit(None)
        super().leaveEvent(event)

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            factor = self.zoom_factor * (1.2 if event.angleDelta().y() > 0 else 1 / 1.2)
            self.zoom_at_center(factor)
            event.accept()
            return
        super().wheelEvent(event)

    # ---------------- Painting ----------------
    def paintEvent(self, event):
        super().paintEvent(event)
        if self.base_pixmap is None:
            painter = QPainter(self)
            painter.setPen(QColor("#94A3B8"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Load an image to begin measurement")
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        zoom = self.zoom_factor
        exposed = event.rect()
        source = QtCore.QRectF(
            exposed.x() / zoom,
            exposed.y() / zoom,
            exposed.width() / zoom,
            exposed.height() / zoom,
        )
        painter.drawPixmap(QtCore.QRectF(exposed), self.base_pixmap, source)

        def widget_point(point):
            return self._image_to_widget(point)

        painter.setPen(QPen(QColor(PURPLE), 2, Qt.PenStyle.DashLine))
        for boundary in self.boundary_lines:
            x = int(boundary * zoom)
            painter.drawLine(x, 0, x, self.height())

        for detection in self.detections:
            box = np.asarray(detection.get("box", []))
            if len(box) == 4:
                polygon = QtGui.QPolygonF([
                    widget_point(QtCore.QPointF(float(x), float(y))) for x, y in box
                ])
                painter.setPen(QPen(QColor("#00C853"), 2))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPolygon(polygon)

        for index, roi in enumerate(self.rois):
            rect = roi["rect"]
            widget_rect = QtCore.QRectF(
                rect.x() * zoom,
                rect.y() * zoom,
                rect.width() * zoom,
                rect.height() * zoom,
            )
            color = QColor("#19D332") if index == self.active_roi_index else QColor("#42A5F5")
            painter.setPen(QPen(color, 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(widget_rect)
            points = roi["points"]
            for point_index, point in enumerate(points):
                qpoint = widget_point(point)
                painter.setBrush(QColor("#FFFFFF"))
                painter.setPen(QPen(QColor(BLUE), 2))
                painter.drawEllipse(qpoint, 5, 5)
                painter.setPen(QColor("#FFFFFF"))
                painter.drawText(qpoint + QtCore.QPointF(7, -7), f"P{point_index + 1}")

            if roi["measure_mode"] == "circle" and len(points) >= 2:
                p1 = widget_point(points[0])
                p2 = widget_point(points[1])
                center = (p1 + p2) / 2
                radius = math.hypot(p2.x() - p1.x(), p2.y() - p1.y()) / 2
                painter.setPen(QPen(QColor(YELLOW), 2))
                painter.drawLine(p1, p2)
                painter.drawEllipse(center, radius, radius)
            elif len(points) >= 2:
                p1w = widget_point(points[0])
                p2w = widget_point(points[1])
                painter.setPen(QPen(QColor("#19D332"), 3))
                painter.drawLine(p1w, p2w)
                width_mm = self.scoped_line_mm(points[0], points[1], roi.get("scope", "segment"))
                width_mid = QtCore.QPointF((p1w.x() + p2w.x()) / 2.0, (p1w.y() + p2w.y()) / 2.0)
                painter.setPen(QColor("#FFFFFF"))
                painter.setBrush(QColor(7, 137, 85, 220))
                width_text = f"W {width_mm:.3f} mm"
                fm = painter.fontMetrics()
                tw = fm.horizontalAdvance(width_text) + 12
                th = fm.height() + 6
                box = QtCore.QRectF(width_mid.x() - tw / 2, width_mid.y() - th - 7, tw, th)
                painter.drawRoundedRect(box, 5, 5)
                painter.drawText(box, Qt.AlignmentFlag.AlignCenter, width_text)
                if len(points) >= 4:
                    p3w = widget_point(points[2])
                    p4w = widget_point(points[3])
                    painter.setPen(QPen(QColor(YELLOW), 3))
                    painter.drawLine(p3w, p4w)
                    height_mm = self.scoped_line_mm(points[2], points[3], roi.get("scope", "segment"))
                    height_mid = QtCore.QPointF((p3w.x() + p4w.x()) / 2.0, (p3w.y() + p4w.y()) / 2.0)
                    painter.setPen(QColor("#172033"))
                    painter.setBrush(QColor(255, 214, 10, 230))
                    height_text = f"H {height_mm:.3f} mm"
                    tw = fm.horizontalAdvance(height_text) + 12
                    th = fm.height() + 6
                    box = QtCore.QRectF(height_mid.x() - tw / 2, height_mid.y() - th - 7, tw, th)
                    painter.drawRoundedRect(box, 5, 5)
                    painter.drawText(box, Qt.AlignmentFlag.AlignCenter, height_text)

        if self.temp_rect is not None:
            rect = self.temp_rect
            widget_rect = QtCore.QRectF(
                rect.x() * zoom,
                rect.y() * zoom,
                rect.width() * zoom,
                rect.height() * zoom,
            )
            painter.setPen(QPen(QColor("#FFFFFF"), 2, Qt.PenStyle.DashLine))
            painter.drawRect(widget_rect)

    def render_overlay_bgr(self):
        if self.display_bgr is None:
            return None
        image = self.display_bgr.copy()
        image_h = image.shape[0]

        for boundary in self.boundary_lines:
            cv2.line(image, (int(boundary), 0), (int(boundary), image_h - 1), (180, 90, 255), 2)

        for detection in self.detections:
            box = np.asarray(detection.get("box", []), dtype=np.int32)
            if len(box) == 4:
                cv2.polylines(image, [box], True, (0, 200, 83), 2)

        for roi in self.rois:
            rect = roi["rect"]
            x, y, w, h = map(int, (rect.x(), rect.y(), rect.width(), rect.height()))
            cv2.rectangle(image, (x, y), (x + w, y + h), (0, 255, 50), 2)
            points = roi["points"]
            for index, point in enumerate(points):
                p = (int(point.x()), int(point.y()))
                cv2.circle(image, p, 5, (255, 255, 255), -1)
                cv2.putText(image, f"P{index + 1}", (p[0] + 7, p[1] - 7), cv2.FONT_HERSHEY_SIMPLEX, .5, (255, 255, 255), 1)
            if roi["measure_mode"] == "circle" and len(points) >= 2:
                p1 = (int(points[0].x()), int(points[0].y()))
                p2 = (int(points[1].x()), int(points[1].y()))
                center = (int((p1[0] + p2[0]) / 2), int((p1[1] + p2[1]) / 2))
                radius = int(math.hypot(p2[0] - p1[0], p2[1] - p1[1]) / 2)
                cv2.line(image, p1, p2, (0, 220, 255), 2)
                cv2.circle(image, center, radius, (0, 220, 255), 2)
            elif len(points) >= 2:
                p1 = (int(points[0].x()), int(points[0].y()))
                p2 = (int(points[1].x()), int(points[1].y()))
                cv2.line(image, p1, p2, (0, 255, 50), 2)
                if len(points) >= 4:
                    p3 = (int(points[2].x()), int(points[2].y()))
                    p4 = (int(points[3].x()), int(points[3].y()))
                    cv2.line(image, p3, p4, (0, 220, 255), 2)
        return image


class MeasurementStudioPageQt6(QWidget):
    toast_requested = pyqtSignal(str, str)

    def __init__(self, user=None, parent=None):
        super().__init__(parent)
        self.user = user or {}
        self.config = get_config()
        self.output_root = self.config.data_dir / "measurement_studio" / "output"
        self.output_root.mkdir(parents=True, exist_ok=True)
        self.settings = QtCore.QSettings("EYRES AI", "Inspection Platform")
        self.current_image_path = None
        self.worker = None
        self.current_mode = "manual"
        self._segment_rows = []
        self._build()
        self._style()
        self._set_mode("manual")

    # ---------------- UI build ----------------
    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        mode_card = QFrame(objectName="ModeCard")
        mode_layout = QHBoxLayout(mode_card)
        mode_layout.setContentsMargins(8, 8, 8, 8)
        mode_layout.setSpacing(4)
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.mode_buttons = {}
        modes = [
            ("manual", "Manual Measurement", "measurement"),
            ("auto", "Auto Inference", "training"),
            ("defect", "Defect L/B", "roi"),
            ("calibration", "Calibration", "measurement"),
        ]
        for key, label, icon_name in modes:
            button = QPushButton(label)
            button.setCheckable(True)
            button.setObjectName("ModeButton")
            button.setIcon(icon(icon_name, BLUE, 18, prefer_legacy=False))
            button.setIconSize(QtCore.QSize(18, 18))
            button.clicked.connect(lambda _checked=False, k=key: self._set_mode(k))
            self.mode_group.addButton(button)
            self.mode_buttons[key] = button
            mode_layout.addWidget(button)
        mode_layout.addStretch(1)
        self.mode_pill = QLabel("MANUAL", objectName="ModePill")
        self.ready_pill = QLabel("● READY", objectName="ReadyPill")
        mode_layout.addWidget(self.mode_pill)
        mode_layout.addWidget(self.ready_pill)
        root.addWidget(mode_card)

        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_splitter.setChildrenCollapsible(False)
        self.main_splitter.addWidget(self._build_left_panel())
        self.main_splitter.addWidget(self._build_center_panel())
        self.main_splitter.addWidget(self._build_right_panel())
        self.main_splitter.setStretchFactor(0, 0)
        self.main_splitter.setStretchFactor(1, 1)
        self.main_splitter.setStretchFactor(2, 0)
        self.main_splitter.setSizes([300, 850, 310])
        root.addWidget(self.main_splitter, 1)

        self.status = QLabel("Ready • Load an image to begin", objectName="StatusStrip")
        root.addWidget(self.status)

    def _card(self, title: str):
        frame = QFrame(objectName="PanelCard")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(9)
        layout.addWidget(QLabel(title, objectName="CardTitle"))
        return frame, layout

    def _field_row(self, label: str, widget):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        title = QLabel(label, objectName="FieldLabel")
        title.setMinimumWidth(105)
        layout.addWidget(title)
        layout.addWidget(widget, 1)
        return row

    def _build_left_panel(self):
        holder = QFrame()
        holder.setMinimumWidth(300)
        holder.setMaximumWidth(390)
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

        # --------------------------------------------------------------
        # IMAGE INFO / TYRE & STICKER METADATA
        # --------------------------------------------------------------
        card, card_layout = self._card("Image Info")
        meta_sub = QLabel("TYRE & STICKER METADATA", objectName="SectionKicker")
        card_layout.addWidget(meta_sub)

        self.tyre_name = QLineEdit()
        self.tyre_name.setPlaceholderText("e.g. Amazer4G / SKU")

        self.diameter = NoWheelDoubleSpinBox()
        self.diameter.setRange(0, 200)
        self.diameter.setDecimals(2)
        self.diameter.setSuffix(" in")

        self.surface = QComboBox()
        self.surface.setEditable(True)
        self.surface.addItems(["Inner", "Bead", "Sidewall", "Tread"])
        self.surface.setCurrentIndex(-1)
        self.surface.setPlaceholderText("Select / type surface")

        self.actual_length = NoWheelDoubleSpinBox()
        self.actual_length.setRange(0, 10000)
        self.actual_length.setDecimals(3)
        self.actual_length.setSuffix(" mm")

        self.actual_breadth = NoWheelDoubleSpinBox()
        self.actual_breadth.setRange(0, 10000)
        self.actual_breadth.setDecimals(3)
        self.actual_breadth.setSuffix(" mm")

        for label, widget in [
            ("Tyre Name", self.tyre_name),
            ("Tyre Diameter", self.diameter),
            ("Surface Type", self.surface),
            ("Manual Length", self.actual_length),
            ("Manual Breadth", self.actual_breadth),
        ]:
            card_layout.addWidget(self._field_row(label, widget))

        hint = QLabel(
            "Manual L/B = physically measured sticker size. These values can be used as ground truth for calibration.",
            objectName="HintText",
        )
        hint.setWordWrap(True)
        card_layout.addWidget(hint)

        self.defect_scope = QComboBox()
        self.defect_scope.addItem("Segment ROI", "segment")
        self.defect_scope.addItem("Master ROI (cross-segment)", "master")
        self.defect_scope_row = self._field_row("Defect Scope", self.defect_scope)
        card_layout.addWidget(self.defect_scope_row)
        layout.addWidget(card)

        # --------------------------------------------------------------
        # PX -> MM CALIBRATION (full original-module controls)
        # --------------------------------------------------------------
        card, card_layout = self._card("PX → MM")
        cal_sub = QLabel("USER SCALE CALIBRATION", objectName="SectionKicker")
        card_layout.addWidget(cal_sub)

        self.mm_per_px = NoWheelDoubleSpinBox()
        self.mm_per_px.setRange(.000001, 1e9)
        self.mm_per_px.setDecimals(6)
        self.mm_per_px.setValue(1.0)
        self.mm_per_px.setSuffix(" mm")
        self.mm_per_px.setToolTip("Direct calibration: how many millimeters one image pixel represents.")
        card_layout.addWidget(self._field_row("1 px =", self.mm_per_px))

        direct_hint = QLabel("Example: 1 px = 0.050000 mm", objectName="HintText")
        direct_hint.setWordWrap(True)
        card_layout.addWidget(direct_hint)

        divider = QFrame(objectName="ThinDivider")
        divider.setFrameShape(QFrame.Shape.HLine)
        card_layout.addWidget(divider)

        derive_title = QLabel("DERIVE FROM KNOWN DISTANCE", objectName="SectionKicker")
        card_layout.addWidget(derive_title)

        self.known_mm = NoWheelDoubleSpinBox()
        self.known_mm.setRange(.000001, 1e9)
        self.known_mm.setDecimals(4)
        self.known_mm.setValue(10.0)
        self.known_mm.setSuffix(" mm")

        self.measured_px = NoWheelDoubleSpinBox()
        self.measured_px.setRange(.000001, 1e9)
        self.measured_px.setDecimals(3)
        self.measured_px.setValue(600.0)
        self.measured_px.setSuffix(" px")

        card_layout.addWidget(self._field_row("Known", self.known_mm))
        card_layout.addWidget(self._field_row("Measured", self.measured_px))

        self.derived_mm_per_px = QLabel("0.000000 mm", objectName="DerivedValue")
        self.derived_px_per_mm = QLabel("0.000 px", objectName="DerivedValue")
        card_layout.addWidget(self._field_row("Derived 1 px =", self.derived_mm_per_px))
        card_layout.addWidget(self._field_row("Derived 1 mm =", self.derived_px_per_mm))

        derive = QPushButton("Apply Derived Scale", objectName="SecondaryButton")
        derive.clicked.connect(self._apply_derived_scale)
        card_layout.addWidget(derive)

        divider = QFrame(objectName="ThinDivider")
        divider.setFrameShape(QFrame.Shape.HLine)
        card_layout.addWidget(divider)

        roi_title = QLabel("FROM ROI WIDTH / HEIGHT LINE", objectName="SectionKicker")
        card_layout.addWidget(roi_title)
        self.roi_width_cal = QLabel("—", objectName="DerivedValue")
        self.roi_height_cal = QLabel("—", objectName="DerivedValue")
        card_layout.addWidget(self._field_row("Width 1 px =", self.roi_width_cal))
        card_layout.addWidget(self._field_row("Height 1 px =", self.roi_height_cal))

        roi_hint = QLabel(
            "Uses the Known distance above and the most recent P1–P2 / P3–P4 pixel line lengths.",
            objectName="HintText",
        )
        roi_hint.setWordWrap(True)
        card_layout.addWidget(roi_hint)

        self.known_mm.valueChanged.connect(self._update_derived_values)
        self.measured_px.valueChanged.connect(self._update_derived_values)
        self._update_derived_values()
        layout.addWidget(card)

        # --------------------------------------------------------------
        # SEGMENT / BOUNDARY CALIBRATION
        # --------------------------------------------------------------
        card, card_layout = self._card("Segment Calibration")
        seg_sub = QLabel("PER-BOUNDARY PX → MM", objectName="SectionKicker")
        card_layout.addWidget(seg_sub)

        self.segment_host = QWidget()
        self.segment_layout = QVBoxLayout(self.segment_host)
        self.segment_layout.setContentsMargins(0, 0, 0, 0)
        self.segment_layout.setSpacing(6)
        card_layout.addWidget(self.segment_host)

        row = QGridLayout()
        row.setHorizontalSpacing(5)
        row.setVerticalSpacing(5)
        self.btn_load_cal = QPushButton("Load Calibration", objectName="SecondaryButton")
        self.btn_add_boundary = QPushButton("Add Boundary Line", objectName="SecondaryButton")
        self.btn_lock_boundary = QPushButton("Save Boundaries", objectName="PrimaryOutlineButton")
        self.btn_reset_boundary = QPushButton("Reset Boundaries", objectName="DangerOutlineButton")
        row.addWidget(self.btn_load_cal, 0, 0)
        row.addWidget(self.btn_add_boundary, 0, 1)
        row.addWidget(self.btn_lock_boundary, 1, 0)
        row.addWidget(self.btn_reset_boundary, 1, 1)
        card_layout.addLayout(row)

        self.btn_save_cal = QPushButton("Save Calibration JSON", objectName="PrimaryButton")
        card_layout.addWidget(self.btn_save_cal)

        save_hint = QLabel(
            "Segment Width and Height calibration values apply immediately. Save Calibration exports boundaries and per-segment scales.",
            objectName="HintText",
        )
        save_hint.setWordWrap(True)
        card_layout.addWidget(save_hint)

        self.btn_add_boundary.clicked.connect(self._add_boundary)
        self.btn_lock_boundary.clicked.connect(self._lock_boundaries)
        self.btn_reset_boundary.clicked.connect(self._reset_boundaries)
        self.btn_load_cal.clicked.connect(self._load_calibration)
        self.btn_save_cal.clicked.connect(self._save_calibration)

        layout.addWidget(card)
        layout.addStretch(1)
        return holder

    def _build_center_panel(self):
        card = QFrame(objectName="PanelCard")
        card.setMinimumWidth(520)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.addWidget(QLabel("Image & Measurement", objectName="CardTitle"))
        header.addStretch(1)
        self.image_meta = QLabel("No image loaded", objectName="SmallMeta")
        header.addWidget(self.image_meta)
        layout.addLayout(header)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(5)
        self.btn_load = QPushButton("Load Image", objectName="PrimaryButton")
        self.btn_draw = QPushButton("Draw ROI", objectName="ToolButton")
        self.btn_points = QPushButton("Pick 4 Points", objectName="ToolButton")
        self.btn_circle = QPushButton("Circle", objectName="ToolButton")
        self.btn_calculate = QPushButton("Calculate", objectName="SuccessButton")
        self.btn_save = QPushButton("Save", objectName="PrimaryButton")
        self.btn_reset = QPushButton("Reset", objectName="DangerOutlineButton")
        self.btn_undo = QPushButton("Undo", objectName="ToolButton")
        for button in (
            self.btn_load, self.btn_draw, self.btn_points, self.btn_circle,
            self.btn_calculate, self.btn_save, self.btn_reset, self.btn_undo,
        ):
            toolbar.addWidget(button)
        toolbar.addStretch(1)
        layout.addLayout(toolbar)

        self.btn_load.clicked.connect(self._load_image)
        self.btn_draw.clicked.connect(self._draw_roi)
        self.btn_points.clicked.connect(self._pick_points)
        self.btn_circle.clicked.connect(self._pick_circle)
        self.btn_calculate.clicked.connect(self._calculate)
        self.btn_save.clicked.connect(self._save_results)
        self.btn_reset.clicked.connect(self._reset_measurement)
        self.btn_undo.clicked.connect(self._undo)

        zoom_row = QHBoxLayout()
        zoom_row.setSpacing(5)
        self.btn_zoom_out = QPushButton("−", objectName="ZoomButton")
        self.zoom_value = QSpinBox()
        self.zoom_value.setRange(10, 800)
        self.zoom_value.setSuffix(" %")
        self.zoom_value.setValue(100)
        self.btn_zoom_in = QPushButton("+", objectName="ZoomButton")
        self.btn_fit = QPushButton("Fit Image", objectName="ZoomButton")
        self.btn_100 = QPushButton("Actual Size", objectName="ZoomButton")
        zoom_row.addWidget(self.btn_zoom_out)
        zoom_row.addWidget(self.zoom_value)
        zoom_row.addWidget(self.btn_zoom_in)
        zoom_row.addWidget(self.btn_fit)
        zoom_row.addWidget(self.btn_100)
        zoom_row.addStretch(1)
        self.point_progress = QLabel("Points: 0 / 4", objectName="PointProgress")
        zoom_row.addWidget(self.point_progress)
        self.cursor_label = QLabel("x: —  y: —", objectName="SmallMeta")
        zoom_row.addWidget(self.cursor_label)
        layout.addLayout(zoom_row)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(False)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scroll.setObjectName("ImageScroll")
        self.canvas = MeasurementCanvas()
        self.canvas.scroll_area = self.scroll
        self.scroll.setWidget(self.canvas)
        layout.addWidget(self.scroll, 1)

        self.canvas.zoom_changed.connect(self._zoom_changed)
        self.canvas.content_changed.connect(self._canvas_changed)
        self.canvas.cursor_moved.connect(self._cursor_changed)
        self.mm_per_px.valueChanged.connect(self.canvas.set_global_mm_per_px)
        self.canvas.set_global_mm_per_px(self.mm_per_px.value())
        self.btn_zoom_in.clicked.connect(lambda: self.canvas.zoom_at_center(self.canvas.zoom_factor * 1.25))
        self.btn_zoom_out.clicked.connect(lambda: self.canvas.zoom_at_center(self.canvas.zoom_factor / 1.25))
        self.btn_fit.clicked.connect(self.canvas.fit_to_view)
        self.btn_100.clicked.connect(lambda: self.canvas.set_zoom(1.0))
        self.zoom_value.valueChanged.connect(lambda value: self.canvas.set_zoom(value / 100.0))
        return card

    def _build_right_panel(self):
        holder = QFrame()
        holder.setMinimumWidth(280)
        holder.setMaximumWidth(380)
        layout = QVBoxLayout(holder)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)

        card, card_layout = self._card("Measurement Results")
        self.image_summary = QLabel("No image loaded", objectName="ImageSummary")
        self.image_summary.setWordWrap(True)
        card_layout.addWidget(self.image_summary)
        metrics = QGridLayout()
        self.metric_width = MetricCard("Width")
        self.metric_height = MetricCard("Height")
        self.metric_area = MetricCard("Area")
        self.metric_angle = MetricCard("Angle")
        metrics.addWidget(self.metric_width, 0, 0)
        metrics.addWidget(self.metric_height, 0, 1)
        metrics.addWidget(self.metric_area, 1, 0)
        metrics.addWidget(self.metric_angle, 1, 1)
        card_layout.addLayout(metrics)

        self.detail = QTableWidget(0, 2)
        self.detail.setHorizontalHeaderLabels(["Property", "Value"])
        self.detail.verticalHeader().hide()
        self.detail.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.detail.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.detail.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.detail.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.detail.setMinimumHeight(185)
        card_layout.addWidget(self.detail)
        layout.addWidget(card)

        self.auto_card, auto_layout = self._card("Auto Inference")
        self.model_path = QLineEdit(self.settings.value("measurement/model_path", "", type=str))
        self.model_path.setPlaceholderText("Select YOLO segmentation model (.pt)")
        browse = QPushButton("Browse Model", objectName="SecondaryButton")
        browse.clicked.connect(self._browse_model)
        self.conf = NoWheelDoubleSpinBox()
        self.conf.setRange(.01, .99)
        self.conf.setSingleStep(.05)
        self.conf.setDecimals(2)
        self.conf.setValue(.25)
        self.btn_run_ai = QPushButton("Run Inference", objectName="SuccessButton")
        self.btn_run_ai.clicked.connect(self._run_inference)
        self.ai_progress = QProgressBar()
        self.ai_progress.setRange(0, 1)
        self.ai_progress.setValue(0)
        self.ai_progress.setTextVisible(False)
        self.ai_progress.setFixedHeight(6)
        auto_layout.addWidget(self.model_path)
        auto_layout.addWidget(browse)
        auto_layout.addWidget(self._field_row("Confidence", self.conf))
        auto_layout.addWidget(self.btn_run_ai)
        auto_layout.addWidget(self.ai_progress)
        layout.addWidget(self.auto_card)

        card, card_layout = self._card("Calibration Used")
        self.cal_summary = QLabel("Global scale\n1 px = 0.050000 mm", objectName="SummaryText")
        self.cal_summary.setWordWrap(True)
        card_layout.addWidget(self.cal_summary)
        row = QHBoxLayout()
        self.btn_use_width = QPushButton("Use Width for Calibration", objectName="PrimaryOutlineButton")
        self.btn_use_height = QPushButton("Use Height for Calibration", objectName="PrimaryOutlineButton")
        row.addWidget(self.btn_use_width)
        row.addWidget(self.btn_use_height)
        card_layout.addLayout(row)
        self.btn_use_width.clicked.connect(lambda: self._use_measurement_for_calibration("width"))
        self.btn_use_height.clicked.connect(lambda: self._use_measurement_for_calibration("height"))
        layout.addWidget(card)
        layout.addStretch(1)
        return holder

    # ---------------- Mode / interaction ----------------
    def _set_mode(self, mode: str):
        self.current_mode = mode
        self.mode_buttons[mode].setChecked(True)
        self.mode_pill.setText({
            "manual": "MANUAL",
            "auto": "AUTO",
            "defect": "DEFECT L/B",
            "calibration": "CALIBRATION",
        }[mode])
        auto = mode == "auto"
        defect = mode == "defect"
        calibration = mode == "calibration"
        self.auto_card.setVisible(auto)
        self.defect_scope_row.setVisible(defect)
        self.btn_circle.setVisible(not defect and not auto and not calibration)
        self.btn_draw.setVisible(not auto and not calibration)
        self.btn_points.setVisible(not auto and not calibration)
        self.btn_calculate.setVisible(not auto and not calibration)
        if defect:
            self.btn_draw.setText("Draw Defect ROI")
        else:
            self.btn_draw.setText("Draw ROI")
        self.status.setText({
            "manual": "Manual measurement • ROI + 4-point / circle",
            "auto": "Auto inference • YOLO segmentation measurement",
            "defect": "Defect L/B • master ROI supports cross-segment calibration",
            "calibration": "Calibration • add/move boundaries and set per-segment scale",
        }[mode])
        self._update_results()

    def _has_image(self):
        if self.canvas.image_bgr is None:
            QMessageBox.information(self, "Measurement Studio", "Load an image first.")
            return False
        return True

    def _load_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Load measurement image",
            "",
            "Images (*.png *.jpg *.jpeg *.bmp *.tif *.tiff);;All files (*.*)",
        )
        if not path:
            return
        try:
            self.canvas.load_image(path)
            self.current_image_path = Path(path)
            height, width = self.canvas.image_bgr.shape[:2]
            self.image_meta.setText(f"{self.current_image_path.name} • {width}×{height}px")
            self._rebuild_segment_rows()
            QtCore.QTimer.singleShot(0, self.canvas.fit_to_view)
            self.ready_pill.setText("● IMAGE READY")
            self.point_progress.setText("Points: 0 / 4")
            self.toast_requested.emit("Image loaded", self.current_image_path.name)
        except Exception as exc:
            QMessageBox.critical(self, "Load image", str(exc))

    def _draw_roi(self):
        if not self._has_image():
            return
        scope = (self.defect_scope.currentData() if self.current_mode == "defect" else "segment") or "segment"
        self.canvas.set_mode("draw_roi", str(scope))
        self.status.setText("Draw ROI • drag a rectangle over the measurement area")

    def _pick_points(self):
        if not self._has_image():
            return
        scope = (self.defect_scope.currentData() if self.current_mode == "defect" else "segment") or "segment"
        if not self.canvas.begin_point_measurement("4point", str(scope)):
            return
        self.point_progress.setText("Points: 0 / 4")
        self.status.setText(
            "Pick 4 points on the image • P1–P2 = width, P3–P4 = height"
        )

    def _pick_circle(self):
        if not self._has_image():
            return
        scope = (self.defect_scope.currentData() if self.current_mode == "defect" else "segment") or "segment"
        if not self.canvas.begin_point_measurement("circle", str(scope)):
            return
        self.point_progress.setText("Points: 0 / 2")
        self.status.setText("Circle • select two opposite edge points")

    def _calculate(self):
        self._update_results()
        result = self.canvas.measurement()
        self.status.setText("Measurement calculated" if result else "Complete the required points before calculating")

    def _reset_measurement(self):
        self.canvas.reset_measurements()
        self.point_progress.setText("Points: 0 / 4")
        self._update_results()
        self.status.setText("Measurement reset")

    def _undo(self):
        self.canvas.undo()
        self._update_results()

    def _canvas_changed(self):
        # ROI/point edits and boundary dragging can emit frequently. Rebuilding
        # the entire calibration form on every mouse move is unnecessary and
        # makes interaction feel heavy; explicit add/reset/load actions rebuild
        # the segment rows when the segment count changes.
        roi = self.canvas.active_roi()
        if roi is not None:
            points = roi.get("points", [])
            need = 2 if roi.get("measure_mode") == "circle" else 4
            self.point_progress.setText(f"Points: {len(points)} / {need}")
            if roi.get("measure_mode") != "circle" and len(points) >= 2:
                width_mm = self.canvas.scoped_line_mm(
                    points[0], points[1], roi.get("scope", "segment")
                )
                if len(points) >= 4:
                    height_mm = self.canvas.scoped_line_mm(
                        points[2], points[3], roi.get("scope", "segment")
                    )
                    self.status.setText(
                        f"4 points complete • Width {width_mm:.3f} mm • Height {height_mm:.3f} mm"
                    )
                else:
                    self.status.setText(
                        f"Width {width_mm:.3f} mm • now pick P3 and P4 for height"
                    )
            elif roi.get("measure_mode") == "circle" and len(points) >= 2:
                diameter_mm = self.canvas.scoped_line_mm(
                    points[0], points[1], roi.get("scope", "segment")
                )
                self.status.setText(f"Circle complete • Diameter {diameter_mm:.3f} mm")
        self._update_roi_derived_values()
        self._update_results()
        self._update_cal_summary()

    def _cursor_changed(self, position):
        self.cursor_label.setText("x: —  y: —" if position is None else f"x: {position[0]}  y: {position[1]}")

    def _zoom_changed(self, zoom):
        self.zoom_value.blockSignals(True)
        self.zoom_value.setValue(round(zoom * 100))
        self.zoom_value.blockSignals(False)

    # ---------------- Segment calibration ----------------
    def _add_boundary(self):
        if not self._has_image():
            return
        self.canvas.add_boundary()
        self._rebuild_segment_rows(preserve=True)
        self.status.setText("Boundary added • drag the purple line to position it")

    def _lock_boundaries(self):
        self.canvas.boundaries_locked = True
        self.btn_lock_boundary.setText("Boundary Saved")
        self._rebuild_segment_rows(preserve=True)
        self.status.setText("Boundaries locked")

    def _reset_boundaries(self):
        self.canvas.reset_boundaries()
        self._rebuild_segment_rows()
        self.btn_lock_boundary.setText("Save Boundary")
        self._update_results()

    def _segment_values(self):
        rows = []
        for label, width_spin, height_spin in self._segment_rows:
            rows.append({
                "label": label.text().strip() or "Segment",
                "width_mm_per_px": width_spin.value(),
                "height_mm_per_px": height_spin.value(),
            })
        return rows

    def _sync_segments(self):
        self.canvas.set_segment_calibration(self._segment_values())
        self._update_cal_summary()

    def _clear_segment_layout(self):
        while self.segment_layout.count():
            item = self.segment_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _rebuild_segment_rows(self, preserve=False):
        old = self._segment_values() if preserve and self._segment_rows else list(self.canvas.segment_calibration)
        self._clear_segment_layout()
        self._segment_rows = []
        bounds = self.canvas.get_segment_bounds()
        if not bounds:
            self.segment_layout.addWidget(QLabel("Load an image to configure segments", objectName="HintText"))
            return

        for index, (x1, x2) in enumerate(bounds):
            frame = QFrame(objectName="SegmentRow")
            grid = QGridLayout(frame)
            grid.setContentsMargins(8, 7, 8, 7)
            grid.setSpacing(5)
            label = QLineEdit()
            label.setText(old[index].get("label", f"Segment {index + 1}") if index < len(old) else f"Segment {index + 1}")
            width_spin = NoWheelDoubleSpinBox()
            height_spin = NoWheelDoubleSpinBox()
            for spin in (width_spin, height_spin):
                spin.setRange(.000001, 10000)
                spin.setDecimals(6)
                spin.setValue(self.mm_per_px.value())
            if index < len(old):
                width_spin.setValue(float(old[index].get("width_mm_per_px") or self.mm_per_px.value()))
                height_spin.setValue(float(old[index].get("height_mm_per_px") or self.mm_per_px.value()))

            grid.addWidget(QLabel(f"{index + 1} • {x1:.0f}–{x2:.0f}px", objectName="SegmentTitle"), 0, 0, 1, 2)
            grid.addWidget(label, 1, 0, 1, 2)
            grid.addWidget(QLabel("W", objectName="MiniLabel"), 2, 0)
            grid.addWidget(width_spin, 2, 1)
            grid.addWidget(QLabel("H", objectName="MiniLabel"), 3, 0)
            grid.addWidget(height_spin, 3, 1)
            self.segment_layout.addWidget(frame)
            self._segment_rows.append((label, width_spin, height_spin))
            label.textChanged.connect(self._sync_segments)
            width_spin.valueChanged.connect(self._sync_segments)
            height_spin.valueChanged.connect(self._sync_segments)

        self.canvas.set_segment_calibration(self._segment_values())
        self._update_cal_summary()

    def _update_derived_values(self):
        known_mm = float(self.known_mm.value()) if hasattr(self, "known_mm") else 0.0
        measured_px = float(self.measured_px.value()) if hasattr(self, "measured_px") else 0.0
        mm_px = known_mm / measured_px if measured_px > 0 else 0.0
        px_mm = measured_px / known_mm if known_mm > 0 else 0.0
        if hasattr(self, "derived_mm_per_px"):
            self.derived_mm_per_px.setText(f"{mm_px:.6f} mm")
        if hasattr(self, "derived_px_per_mm"):
            self.derived_px_per_mm.setText(f"{px_mm:.3f} px")
        self._update_roi_derived_values()

    def _update_roi_derived_values(self):
        if not hasattr(self, "roi_width_cal"):
            return
        known_mm = float(self.known_mm.value()) if hasattr(self, "known_mm") else 0.0
        width_px = height_px = 0.0
        roi = self.canvas.active_roi() if hasattr(self, "canvas") else None
        if roi is not None:
            pts = roi.get("points", [])
            if len(pts) >= 2:
                width_px = math.hypot(pts[1].x() - pts[0].x(), pts[1].y() - pts[0].y())
            if len(pts) >= 4:
                height_px = math.hypot(pts[3].x() - pts[2].x(), pts[3].y() - pts[2].y())
        self.roi_width_cal.setText(f"{known_mm / width_px:.6f} mm" if known_mm > 0 and width_px > 0 else "—")
        self.roi_height_cal.setText(f"{known_mm / height_px:.6f} mm" if known_mm > 0 and height_px > 0 else "—")

    def _apply_derived_scale(self):
        if self.measured_px.value() <= 0 or self.known_mm.value() <= 0:
            QMessageBox.information(self, "Calibration", "Enter both known distance and measured pixels.")
            return
        self.mm_per_px.setValue(self.known_mm.value() / self.measured_px.value())
        self.status.setText("Derived global scale applied")

    def _use_measurement_for_calibration(self, axis: str):
        measurement = self.canvas.measurement()
        if not measurement:
            return
        pixels = measurement.get(f"{axis}_px", 0)
        actual = self.actual_length.value() if axis == "width" else self.actual_breadth.value()
        if pixels <= 0 or actual <= 0:
            QMessageBox.information(
                self,
                "Calibration",
                f"Set Actual {'Length' if axis == 'width' else 'Breadth'} and calculate a measurement first.",
            )
            return
        self.mm_per_px.setValue(actual / pixels)
        self.known_mm.setValue(actual)
        self.measured_px.setValue(pixels)
        self.status.setText(f"{axis.title()} measurement applied as calibration")

    def _save_calibration(self):
        if not self._has_image():
            return
        default = self.output_root / f"calibration_{datetime.now():%Y%m%d_%H%M%S}.json"
        path, _ = QFileDialog.getSaveFileName(self, "Save calibration", str(default), "JSON (*.json)")
        if not path:
            return
        data = {
            "global_mm_per_px": self.mm_per_px.value(),
            "boundary_lines_px": list(self.canvas.boundary_lines),
            "boundaries_locked": self.canvas.boundaries_locked,
            "segments": self._segment_values(),
        }
        Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")
        self.toast_requested.emit("Calibration saved", Path(path).name)

    def _load_calibration(self):
        path, _ = QFileDialog.getOpenFileName(self, "Load calibration", "", "JSON (*.json)")
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            self.mm_per_px.setValue(float(data.get("global_mm_per_px", self.mm_per_px.value())))
            self.canvas.boundary_lines = sorted(float(x) for x in data.get("boundary_lines_px", []))
            self.canvas.boundaries_locked = bool(data.get("boundaries_locked", True))
            normalized_segments = []
            for index, segment in enumerate(data.get("segments", [])):
                fallback = segment.get("mm_per_px") or self.mm_per_px.value()
                normalized_segments.append({
                    "label": segment.get("label", f"Segment {index + 1}"),
                    "width_mm_per_px": segment.get("width_mm_per_px") or fallback,
                    "height_mm_per_px": segment.get("height_mm_per_px") or fallback,
                })
            self.canvas.segment_calibration = normalized_segments
            self.btn_lock_boundary.setText("Boundary Saved" if self.canvas.boundaries_locked else "Save Boundary")
            self._rebuild_segment_rows(preserve=True)
            self.canvas.update()
            self.status.setText(f"Calibration loaded • {Path(path).name}")
        except Exception as exc:
            QMessageBox.critical(self, "Load calibration", str(exc))

    # ---------------- Auto inference ----------------
    def _browse_model(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select YOLO segmentation model",
            "",
            "YOLO model (*.pt);;All files (*.*)",
        )
        if path:
            self.model_path.setText(path)
            self.settings.setValue("measurement/model_path", path)

    def _run_inference(self):
        if not self._has_image():
            return
        path = self.model_path.text().strip()
        if not path or not Path(path).is_file():
            QMessageBox.information(self, "Auto Inference", "Select a valid YOLO .pt model first.")
            return
        if self.worker and self.worker.isRunning():
            return
        self.btn_run_ai.setEnabled(False)
        self.ai_progress.setRange(0, 0)
        self.ready_pill.setText("● RUNNING")
        self.status.setText("Running tiled YOLO segmentation inference…")
        self.worker = InferenceWorker(path, self.canvas.display_bgr, self.conf.value(), self)
        self.worker.result_ready.connect(self._inference_done)
        self.worker.failed.connect(self._inference_failed)
        self.worker.start()

    def _inference_done(self, detections):
        self.canvas.detections = list(detections or [])
        self.canvas.update()
        self.btn_run_ai.setEnabled(True)
        self.ai_progress.setRange(0, 1)
        self.ai_progress.setValue(1)
        self.ready_pill.setText("● READY")
        self.status.setText(f"Inference complete • {len(detections)} detection(s)")
        self._update_results()

    def _inference_failed(self, message: str):
        self.btn_run_ai.setEnabled(True)
        self.ai_progress.setRange(0, 1)
        self.ready_pill.setText("● ERROR")
        self.status.setText("Inference failed")
        QMessageBox.critical(self, "Auto Inference", message)

    # ---------------- Results / save ----------------
    def _update_results(self):
        rows = []
        width_mm = height_mm = area_mm2 = angle = None

        # Result priority must match what the operator is actively measuring:
        # 1) a manual/defect ROI that has picked points,
        # 2) otherwise any visible auto-inference detections.
        # This prevents a mode-tab change from leaving measurements drawn on
        # the image while the result cards incorrectly show blanks.
        roi = self.canvas.active_roi()
        roi_points = list((roi or {}).get("points", [])) if roi is not None else []
        has_manual_points = bool(roi_points)

        measurement = self.canvas.measurement() if has_manual_points else None

        if measurement:
            width_mm = measurement["width_mm"]
            height_mm = measurement["height_mm"]
            area_mm2 = measurement["area_mm2"]
            angle = measurement["angle_deg"]
            rows = [
                ("Source", "Manual measurement"),
                ("Mode", measurement["kind"]),
                ("Scope", measurement.get("scope", "segment")),
                ("Width px", f"{measurement['width_px']:.2f}"),
                ("Height px", f"{measurement['height_px']:.2f}"),
                ("Width mm", f"{width_mm:.4f}"),
                ("Height mm", f"{height_mm:.4f}"),
            ]
            if measurement["kind"] == "circle":
                rows.extend([
                    ("Diameter mm", f"{measurement['diameter_mm']:.4f}"),
                    ("Radius mm", f"{measurement['diameter_mm'] / 2:.4f}"),
                ])

        elif has_manual_points and roi is not None:
            # Partial live feedback while the operator is still picking P1-P4.
            points = roi_points
            scope = roi.get("scope", "segment")
            rows = [
                ("Source", "Manual measurement"),
                ("Points", f"{len(points)} / {2 if roi.get('measure_mode') == 'circle' else 4}"),
            ]

            if roi.get("measure_mode") == "circle" and len(points) >= 2:
                diameter_px = math.hypot(
                    points[1].x() - points[0].x(),
                    points[1].y() - points[0].y(),
                )
                width_mm = self.canvas.scoped_line_mm(points[0], points[1], scope)
                height_mm = width_mm
                area_mm2 = math.pi * (width_mm / 2.0) ** 2
                angle = 0.0
                rows.extend([
                    ("Diameter px", f"{diameter_px:.2f}"),
                    ("Diameter mm", f"{width_mm:.4f}"),
                ])

            elif len(points) >= 2:
                width_px = math.hypot(
                    points[1].x() - points[0].x(),
                    points[1].y() - points[0].y(),
                )
                width_mm = self.canvas.scoped_line_mm(points[0], points[1], scope)
                angle = math.degrees(math.atan2(
                    points[1].y() - points[0].y(),
                    points[1].x() - points[0].x(),
                ))
                rows.extend([
                    ("Width px", f"{width_px:.2f}"),
                    ("Width mm", f"{width_mm:.4f}"),
                ])

                if len(points) >= 4:
                    height_px = math.hypot(
                        points[3].x() - points[2].x(),
                        points[3].y() - points[2].y(),
                    )
                    height_mm = self.canvas.scoped_line_mm(points[2], points[3], scope)
                    area_mm2 = width_mm * height_mm
                    rows.extend([
                        ("Height px", f"{height_px:.2f}"),
                        ("Height mm", f"{height_mm:.4f}"),
                    ])

        elif self.canvas.detections:
            # Auto-inference overlays can remain visible after changing tabs.
            # Always keep the right-side readings synchronized with those
            # visible overlays instead of tying them to current_mode == 'auto'.
            detection = self.canvas.detections[0]
            converted = self.canvas.detection_measurement(detection)
            width_mm = converted["width_mm"]
            height_mm = converted["height_mm"]
            area_mm2 = width_mm * height_mm
            angle = float(detection.get("angle", 0.0))

            rows = [
                ("Source", "Auto inference"),
                ("Detections", str(len(self.canvas.detections))),
                ("Displayed", "Detection 1"),
                ("Class", str(detection.get("class_name", ""))),
                ("Confidence", f"{detection.get('score', 0):.3f}"),
                ("Width px", f"{detection.get('width_px', 0):.2f}"),
                ("Height px", f"{detection.get('height_px', 0):.2f}"),
                ("Width mm", f"{width_mm:.4f}"),
                ("Height mm", f"{height_mm:.4f}"),
            ]

            # Show every currently visible detection in the detail table.
            if len(self.canvas.detections) > 1:
                for idx, det in enumerate(self.canvas.detections, start=1):
                    conv = self.canvas.detection_measurement(det)
                    label = str(det.get("class_name", "object") or "object")
                    rows.append((f"D{idx} {label} W", f"{conv['width_mm']:.4f} mm"))
                    rows.append((f"D{idx} {label} H", f"{conv['height_mm']:.4f} mm"))

        self.metric_width.set_value("—" if width_mm is None else f"{width_mm:.3f} mm")
        self.metric_height.set_value("—" if height_mm is None else f"{height_mm:.3f} mm")
        self.metric_area.set_value("—" if area_mm2 is None else f"{area_mm2:.3f} mm²")
        self.metric_angle.set_value("—" if angle is None else f"{angle:.2f}°")

        if hasattr(self, "image_summary"):
            if self.canvas.image_bgr is None:
                self.image_summary.setText("No image loaded")
            else:
                h, w = self.canvas.image_bgr.shape[:2]
                dtype = str(self.canvas.image_bgr.dtype)
                pts = len(roi_points)
                visible_detections = len(self.canvas.detections)
                source_text = (
                    "Manual" if has_manual_points
                    else (f"AI detections: {visible_detections}" if visible_detections else "Idle")
                )
                self.image_summary.setText(
                    f"Image loaded ✓\n"
                    f"Width: {w} px   Height: {h} px   Dtype: {dtype}\n"
                    f"Points: {pts}   Source: {source_text}"
                )

        self.detail.setRowCount(len(rows))
        for row, (name, value) in enumerate(rows):
            self.detail.setItem(row, 0, QTableWidgetItem(name))
            self.detail.setItem(row, 1, QTableWidgetItem(value))
        self._update_cal_summary()

    def _update_cal_summary(self):
        text = (
            f"Global scale\n1 px = {self.mm_per_px.value():.6f} mm\n\n"
            f"Segments: {max(1, self.canvas.segment_count())}\n"
            f"Boundaries: {len(self.canvas.boundary_lines)} "
            f"({'locked' if self.canvas.boundaries_locked else 'editable'})"
        )
        if self.canvas.segment_calibration:
            text += "\nPer-segment W/H calibration active"
        self.cal_summary.setText(text)

    def _metadata(self):
        return {
            "tyre_name": self.tyre_name.text().strip(),
            "diameter_in": self.diameter.value(),
            "surface_type": self.surface.currentText(),
            "actual_length_mm": self.actual_length.value(),
            "actual_breadth_mm": self.actual_breadth.value(),
        }

    def _save_results(self):
        if not self._has_image():
            return
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        stem = self.current_image_path.stem if self.current_image_path else "measurement"
        folder = self.output_root / f"{stem}_{timestamp}"
        folder.mkdir(parents=True, exist_ok=True)

        overlay = self.canvas.render_overlay_bgr()
        cv2.imwrite(str(folder / "measurement_overlay.png"), overlay)

        data = {
            "mode": self.current_mode,
            "image": str(self.current_image_path or ""),
            "image_info": self._metadata(),
            "global_mm_per_px": self.mm_per_px.value(),
            "boundary_lines_px": list(self.canvas.boundary_lines),
            "segments": self._segment_values(),
            "measurement": self.canvas.measurement(),
            "detections": [],
        }
        for detection in self.canvas.detections:
            converted = self.canvas.detection_measurement(detection)
            data["detections"].append({
                "class_name": detection.get("class_name"),
                "score": detection.get("score"),
                "bbox": detection.get("bbox"),
                "width_px": detection.get("width_px"),
                "height_px": detection.get("height_px"),
                "width_mm": converted["width_mm"],
                "height_mm": converted["height_mm"],
            })
        (folder / "measurement_result.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
        self.toast_requested.emit("Measurement saved", str(folder))
        self.status.setText(f"Saved • {folder}")

    # ---------------- Shell lifecycle ----------------
    def refresh_context(self):
        self._update_results()
        self.ready_pill.setText("● READY")

    def shutdown(self):
        if self.worker and self.worker.isRunning():
            self.worker.requestInterruption()
            self.worker.quit()
            if not self.worker.wait(1500):
                raise RuntimeError("Measurement worker is still running")

    def _style(self):
        self.setStyleSheet(f"""
        QWidget {{ font-family:'Segoe UI Variable Text','Segoe UI',Arial; color:{TEXT}; font-size:11px; }}
        QFrame#ModeCard, QFrame#PanelCard {{ background:#FFFFFF; border:1px solid {BORDER}; border-radius:14px; }}
        QLabel#CardTitle {{ color:{TEXT}; font-size:14px; font-weight:800; }}
        QLabel#FieldLabel {{ color:#43526A; font-size:10px; font-weight:650; }}
        QLabel#SmallMeta, QLabel#HintText {{ color:{MUTED}; font-size:9.5px; }}
        QLabel#SectionKicker {{ color:#718099; font-size:9px; font-weight:800; letter-spacing:1.2px; }}
        QLabel#DerivedValue {{ color:#155FD6; background:#F5F8FF; border:1px solid #D8E4F6; border-radius:8px; padding:6px 8px; font-size:10px; font-weight:750; }}
        QLabel#ImageSummary {{ color:#43526A; background:#F8FAFD; border:1px solid #DCE5F0; border-radius:9px; padding:8px 10px; font-size:9.5px; line-height:1.4; }}
        QFrame#ThinDivider {{ color:#E3EAF3; background:#E3EAF3; max-height:1px; }}
        QLabel#PointProgress {{ color:{BLUE}; font-size:10px; font-weight:800; padding:3px 8px; background:#EEF4FF; border:1px solid #D8E5FF; border-radius:7px; }}
        QLabel#MiniLabel {{ color:{MUTED}; font-size:9px; font-weight:800; }}
        QLabel#SegmentTitle {{ color:#40516A; font-size:9px; font-weight:800; }}
        QLabel#SummaryText {{ color:#40516A; }}
        QLabel#ModePill {{ background:#EAF1FF; color:{BLUE}; border:1px solid #D8E5FF; border-radius:14px; padding:6px 11px; font-weight:800; }}
        QLabel#ReadyPill {{ background:#E8F8F0; color:{GREEN}; border:1px solid #CEF0DF; border-radius:14px; padding:6px 11px; font-weight:800; }}
        QLabel#StatusStrip {{ background:#FFFFFF; border:1px solid {BORDER}; border-radius:10px; padding:8px 12px; color:{MUTED}; }}
        QFrame#MetricCard {{ background:#F5F8FF; border:1px solid #D7E4FB; border-radius:11px; }}
        QLabel#MetricTitle {{ color:#43526A; font-size:9.5px; font-weight:750; }}
        QLabel#MetricValue {{ color:#145BE7; font-size:17px; font-weight:850; }}
        QFrame#SegmentRow {{ background:{SOFT}; border:1px solid #E0E7F0; border-radius:9px; }}
        QPushButton {{ min-height:32px; border-radius:8px; padding:0 10px; font-weight:700; }}
        QPushButton#ModeButton {{ background:#F5F7FB; color:#355070; border:1px solid transparent; min-height:34px; }}
        QPushButton#ModeButton:checked {{ background:{BLUE}; color:white; border-color:{BLUE}; }}
        QPushButton#PrimaryButton {{ background:{BLUE}; color:white; border:1px solid {BLUE}; }}
        QPushButton#PrimaryButton:hover {{ background:{BLUE_DARK}; }}
        QPushButton#SuccessButton {{ background:#16A34A; color:white; border:1px solid #16A34A; }}
        QPushButton#ToolButton, QPushButton#SecondaryButton, QPushButton#ZoomButton {{ background:#FFFFFF; color:#355070; border:1px solid #C6D3E4; }}
        QPushButton#ToolButton:hover, QPushButton#SecondaryButton:hover, QPushButton#ZoomButton:hover {{ background:#F1F6FF; border-color:#9AB8E7; color:{BLUE}; }}
        QPushButton#PrimaryOutlineButton {{ background:#FFFFFF; color:{BLUE}; border:1px solid {BLUE}; }}
        QPushButton#DangerOutlineButton {{ background:#FFF7F8; color:{RED}; border:1px solid #F4BBC6; }}
        QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox {{ min-height:31px; background:#FFFFFF; border:1px solid #C7D3E2; border-radius:7px; padding:0 8px; }}
        QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus, QSpinBox:focus {{ border:1px solid {BLUE}; }}
        QScrollArea#ImageScroll {{ background:#F3F6FA; border:1px solid #D6DFEA; border-radius:10px; }}
        QTableWidget {{ background:#FFFFFF; border:1px solid #D7E0EC; border-radius:8px; gridline-color:#E5EBF3; }}
        QHeaderView::section {{ background:#F6F8FC; color:#4D5C72; border:0; border-bottom:1px solid #D7E0EC; padding:6px; font-weight:750; }}
        QSplitter::handle {{ background:#E4EAF2; width:2px; }}
        QProgressBar {{ background:#E8EEF7; border:0; border-radius:3px; }}
        QProgressBar::chunk {{ background:{BLUE}; border-radius:3px; }}
        """)
