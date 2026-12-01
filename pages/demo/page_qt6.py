"""EYRES AI - Demo Inspection page (PyQt6).

Native EYRES workflow for validating the supplied measurement and defect models
with bundled captured images with built-in images, uploaded images, or a live Hikrobot camera.

User workflow:
    Inspection Setup
        -> choose source: Built-in Demo / Uploaded Images / Live Camera
        -> choose Defect / Measurement / Both
        -> choose models and edit thresholds/calibration
        -> validate setup
    Inspection
        -> load/select image(s)
        -> run inference while staying on this page
        -> monitor progress/status
    Results
        -> enabled only after inference finishes
        -> opens automatically on completion

The supplied models were trained/saved with Ultralytics 8.4.x. LL_MM.pt uses
Segment26, therefore the current environment must provide Segment26. The
project package pins ultralytics==8.4.46 to match the supplied model family.
"""
from __future__ import annotations

import os
import re
import threading
import time
import ctypes
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QDesktopServices, QImage, QPixmap
from PyQt6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app_core.config import get_config
from ui.qt6.icons import icon
from pages.demo.demo_profiles import DEMO_PROFILES, DEFAULT_DEMO_PROFILE_KEY


# ---------------------------------------------------------------------------
# Defaults preserved from the supplied demo source.
# ---------------------------------------------------------------------------
DEFAULT_MM_C2_DIA = 0.14
DEFAULT_MM_C1_C2 = 0.13
DEFAULT_MM_C1_C5 = 0.12
DEFAULT_MM_C2_C5 = 0.11
DEFAULT_MM_WORST = 0.11
DEFAULT_MM_SIDE = 0.068
DEFAULT_MEASUREMENT_CONFIDENCE = 0.25
DEFAULT_DEFECT_CONFIDENCE = 0.10
REQUIRED_ULTRALYTICS_VERSION = "8.4.46"


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _demo_media_root() -> Path:
    return _project_root() / "Media" / "demo_inspection"


def _frame_to_pixmap(frame: np.ndarray | None) -> QPixmap:
    if frame is None or frame.size == 0:
        return QPixmap()
    if frame.ndim == 2:
        h, w = frame.shape
        qimg = QImage(
            frame.data,
            w,
            h,
            int(frame.strides[0]),
            QImage.Format.Format_Grayscale8,
        ).copy()
        return QPixmap.fromImage(qimg)
    if frame.shape[2] == 4:
        rgba = cv2.cvtColor(frame, cv2.COLOR_BGRA2RGBA)
        h, w, _ = rgba.shape
        qimg = QImage(
            rgba.data,
            w,
            h,
            int(rgba.strides[0]),
            QImage.Format.Format_RGBA8888,
        ).copy()
        return QPixmap.fromImage(qimg)
    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    h, w, _ = rgb.shape
    qimg = QImage(
        rgb.data,
        w,
        h,
        int(rgb.strides[0]),
        QImage.Format.Format_RGB888,
    ).copy()
    return QPixmap.fromImage(qimg)


def _version_tuple(value: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", str(value or ""))
    return tuple(int(x) for x in nums[:3]) if nums else (0,)


def ultralytics_preflight() -> tuple[bool, str]:
    """Check the exact capability needed by LL_MM.pt before model loading."""
    try:
        import ultralytics
        from ultralytics.nn.modules import head

        version = str(getattr(ultralytics, "__version__", "unknown"))
        has_segment26 = hasattr(head, "Segment26")
        if not has_segment26:
            return (
                False,
                f"Ultralytics {version} is installed, but Segment26 is missing. "
                f"Install ultralytics=={REQUIRED_ULTRALYTICS_VERSION} before running this demo.",
            )
        if _version_tuple(version) < _version_tuple("8.4.14"):
            return (
                False,
                f"Ultralytics {version} is too old for the supplied measurement model. "
                f"Install ultralytics=={REQUIRED_ULTRALYTICS_VERSION}.",
            )
        return True, f"Ultralytics {version} • Segment26 available"
    except Exception as exc:
        return (
            False,
            f"Ultralytics preflight failed: {exc}. "
            f"Install ultralytics=={REQUIRED_ULTRALYTICS_VERSION}.",
        )


def _highlight_line(img, pt1, pt2, thickness=14):
    overlay = img.copy()
    cv2.line(overlay, pt1, pt2, (255, 255, 0), thickness)
    return cv2.addWeighted(overlay, 0.45, img, 0.55, 0)


def _draw_h(img, x1, x2, y_obj, y_dim, text, color):
    cv2.line(img, (x1, y_obj), (x1, y_dim), color, 2)
    cv2.line(img, (x2, y_obj), (x2, y_dim), color, 2)
    cv2.line(img, (x1, y_dim), (x2, y_dim), color, 3)
    cv2.putText(
        img,
        text,
        ((x1 + x2) // 2 - 60, y_dim - 10),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.7,
        color,
        2,
    )


def _draw_v(img, y1, y2, x_obj, x_dim, text, color):
    cv2.line(img, (x_obj, y1), (x_dim, y1), color, 2)
    cv2.line(img, (x_obj, y2), (x_dim, y2), color, 2)
    cv2.line(img, (x_dim, y1), (x_dim, y2), color, 3)
    cv2.putText(
        img,
        text,
        (x_dim + 10, (y1 + y2) // 2),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.7,
        color,
        2,
    )


def run_measurement_output(
    model_measure,
    original_img: np.ndarray,
    confidence: float,
    calibration: dict[str, float],
):
    """Run measurement inference and preserve the supplied geometry logic."""
    img = original_img.copy()
    results = model_measure(img, conf=float(confidence), verbose=False)

    pts = {1: None, 2: None, 3: None, 4: None, 5: None}
    box_c2 = None
    box_side = None

    for result in results:
        boxes = getattr(result, "boxes", None)
        if boxes is None:
            continue
        for box in boxes:
            cls_id = int(box.cls[0])
            if cls_id not in pts:
                continue
            x1, y1, x2, y2 = map(int, box.xyxy[0])
            cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
            pts[cls_id] = (cx, cy)
            cv2.rectangle(img, (x1, y1), (x2, y2), (0, 180, 70), 2)
            if cls_id == 2:
                box_c2 = (x1, y1, x2, y2)
            if cls_id == 4:
                box_side = (x1, y1, x2, y2)

    p1, p2, p3, _p4, p5 = pts[1], pts[2], pts[3], pts[4], pts[5]
    values: list[dict[str, Any]] = []

    if p2 and box_c2:
        x1, y1, x2, _y2 = box_c2
        mm = (x2 - x1) * calibration["c2_diameter"]
        img = _highlight_line(img, (x1, y1), (x2, y1))
        _draw_h(img, x1, x2, y1, max(20, y1 - 50), f"{mm:.2f} mm", (36, 104, 232))
        values.append({"name": "C2 Diameter", "value_mm": float(mm)})

    if p1 and p2:
        y_obj = max(p1[1], p2[1])
        mm = abs(p2[0] - p1[0]) * calibration["c1_c2"]
        img = _highlight_line(img, (p1[0], y_obj), (p2[0], y_obj))
        _draw_h(img, p1[0], p2[0], y_obj, max(20, img.shape[0] - 60), f"{mm:.2f} mm", (200, 75, 160))
        values.append({"name": "C1-C2", "value_mm": float(mm)})

    if p1 and p5:
        y_obj = max(p1[1], p5[1])
        mm = abs(p5[0] - p1[0]) * calibration["c1_c5"]
        img = _highlight_line(img, (p1[0], y_obj), (p5[0], y_obj))
        _draw_h(img, p1[0], p5[0], y_obj, max(20, img.shape[0] - 110), f"{mm:.2f} mm", (160, 75, 200))
        values.append({"name": "C1-C5", "value_mm": float(mm)})

    if p2 and p5:
        x_obj = max(p2[0], p5[0])
        mm = abs(p2[1] - p5[1]) * calibration["c2_c5"]
        img = _highlight_line(img, (x_obj, p2[1]), (x_obj, p5[1]))
        _draw_v(img, p2[1], p5[1], x_obj, max(20, img.shape[1] - 80), f"{mm:.2f} mm", (0, 170, 190))
        values.append({"name": "C2-C5", "value_mm": float(mm)})

    if p1 and p3:
        inter = (p3[0], p1[1])
        mm = abs(p3[0] - p1[0]) * calibration["worst"]
        img = _highlight_line(img, p1, inter, thickness=18)
        cv2.line(img, p1, inter, (0, 180, 200), 5)
        cv2.putText(
            img,
            f"{mm:.2f} mm",
            (max(0, inter[0] - 80), max(22, inter[1] - 15)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.8,
            (0, 180, 200),
            2,
        )
        values.append({"name": "C1-C3 (Worst)", "value_mm": float(mm)})

    if box_side:
        x1, y1, x2, y2 = box_side
        mid_y = (y1 + y2) // 2
        width_mm = (x2 - x1) * calibration["side"]
        img = _highlight_line(img, (x1, mid_y), (x2, mid_y))
        cv2.rectangle(img, (x1, y1), (x2, y2), (36, 104, 232), 2)
        cv2.putText(
            img,
            f"{width_mm:.2f} mm",
            (x1, max(22, y1 - 10)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.8,
            (36, 104, 232),
            2,
        )
        values.append({"name": "Side Width", "value_mm": float(width_mm)})

    return img, values


def run_defect_output(model_defect, original_img: np.ndarray, confidence: float):
    """Run the supplied defect detector and return annotated metadata."""
    img = original_img.copy()
    results = model_defect(img.copy(), conf=float(confidence), verbose=False)
    defects: list[dict[str, Any]] = []
    names = getattr(model_defect, "names", {}) or {}

    for result in results:
        boxes = getattr(result, "boxes", None)
        if boxes is None:
            continue
        for box in boxes:
            x1, y1, x2, y2 = map(int, box.xyxy[0])
            cls_id = int(box.cls[0])
            conf = float(box.conf[0])
            try:
                class_name = str(names[cls_id])
            except Exception:
                class_name = f"Defect {cls_id}"
            label = f"{class_name} {conf:.2f}"
            cv2.rectangle(img, (x1, y1), (x2, y2), (40, 40, 230), 3)
            cv2.putText(
                img,
                label,
                (x1, max(22, y1 - 10)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                (40, 40, 230),
                2,
            )
            defects.append(
                {
                    "class_id": cls_id,
                    "class_name": class_name,
                    "confidence": conf,
                    "bbox": (x1, y1, x2, y2),
                    "center": ((x1 + x2) // 2, (y1 + y2) // 2),
                }
            )
    return img, defects


class DemoInferenceEngine:
    """Lazy model cache used only from the demo inspection worker."""

    def __init__(self):
        self._lock = threading.Lock()
        self._measure_model = None
        self._measure_path = ""
        self._defect_model = None
        self._defect_path = ""

    @staticmethod
    def _load_model(path: Path):
        from ultralytics import YOLO

        return YOLO(str(path))

    def _measurement_model(self, path: Path):
        resolved = str(path.resolve())
        if self._measure_model is None or resolved != self._measure_path:
            self._measure_model = self._load_model(path)
            self._measure_path = resolved
        return self._measure_model

    def _defect_model_for(self, path: Path):
        resolved = str(path.resolve())
        if self._defect_model is None or resolved != self._defect_path:
            self._defect_model = self._load_model(path)
            self._defect_path = resolved
        return self._defect_model

    def inspect(
        self,
        captured_path: Path,
        output_number: int,
        selected_mode: str,
        measurement_model: Path,
        defect_model: Path,
        output_root: Path,
        measurement_confidence: float,
        defect_confidence: float,
        calibration: dict[str, float],
    ) -> dict[str, Any]:
        original = cv2.imread(str(captured_path), cv2.IMREAD_COLOR)
        if original is None:
            raise RuntimeError(f"Unable to read captured image: {captured_path}")

        measure_dir = output_root / "measure"
        defect_dir = output_root / "defect"
        measure_dir.mkdir(parents=True, exist_ok=True)
        defect_dir.mkdir(parents=True, exist_ok=True)

        payload: dict[str, Any] = {
            "output_number": int(output_number),
            "mode": selected_mode,
            "captured_path": str(captured_path),
            "measure_path": "",
            "defect_path": "",
            "measurements": [],
            "defects": [],
        }

        with self._lock:
            if selected_mode in {"measurement", "both"}:
                if not measurement_model.is_file():
                    raise FileNotFoundError(f"Measurement model is missing: {measurement_model}")
                model = self._measurement_model(measurement_model)
                measured_img, values = run_measurement_output(
                    model,
                    original,
                    confidence=measurement_confidence,
                    calibration=calibration,
                )
                measure_path = measure_dir / f"{output_number}_M.jpg"
                if not cv2.imwrite(str(measure_path), measured_img):
                    raise RuntimeError(f"Could not save measurement output: {measure_path}")
                payload["measure_path"] = str(measure_path)
                payload["measurements"] = values

            if selected_mode in {"defect", "both"}:
                if not defect_model.is_file():
                    raise FileNotFoundError(f"Defect model is missing: {defect_model}")
                model = self._defect_model_for(defect_model)
                defect_img, defects = run_defect_output(
                    model,
                    original,
                    confidence=defect_confidence,
                )
                defect_path = defect_dir / f"{output_number}_D.jpg"
                if not cv2.imwrite(str(defect_path), defect_img):
                    raise RuntimeError(f"Could not save defect output: {defect_path}")
                payload["defect_path"] = str(defect_path)
                payload["defects"] = defects

        return payload

    def inspect_live_frame(
        self,
        frame: np.ndarray,
        selected_mode: str,
        measurement_model: Path,
        defect_model: Path,
        measurement_confidence: float,
        defect_confidence: float,
        calibration: dict[str, float],
    ) -> tuple[np.ndarray, dict[str, Any]]:
        """Run AI on one in-memory live frame without writing files.

        Models stay cached in this engine. In ``both`` mode the measurement and
        defect models both infer from the untouched camera frame, then their
        overlays are combined only for display.
        """
        if frame is None or frame.size == 0:
            raise RuntimeError("Live frame is empty.")

        if frame.ndim == 2:
            original = cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
        elif frame.ndim == 3 and frame.shape[2] == 4:
            original = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
        else:
            original = np.array(frame, copy=True)

        display = original.copy()
        measurements: list[dict[str, Any]] = []
        defects: list[dict[str, Any]] = []

        with self._lock:
            if selected_mode in {"measurement", "both"}:
                if not measurement_model.is_file():
                    raise FileNotFoundError(f"Measurement model is missing: {measurement_model}")
                model = self._measurement_model(measurement_model)
                measured_img, measurements = run_measurement_output(
                    model,
                    original,
                    confidence=measurement_confidence,
                    calibration=calibration,
                )
                display = measured_img

            if selected_mode in {"defect", "both"}:
                if not defect_model.is_file():
                    raise FileNotFoundError(f"Defect model is missing: {defect_model}")
                model = self._defect_model_for(defect_model)
                defect_img, defects = run_defect_output(
                    model,
                    original,
                    confidence=defect_confidence,
                )

                if selected_mode == "defect":
                    display = defect_img
                else:
                    # Measurement and defect inference both use the original
                    # frame. Draw defect metadata onto the measurement output
                    # only after inference so one model never sees the other's
                    # annotations.
                    names = getattr(model, "names", {}) or {}
                    for item in defects:
                        x1, y1, x2, y2 = map(int, item.get("bbox", (0, 0, 0, 0)))
                        class_name = str(item.get("class_name") or names.get(item.get("class_id"), "Defect"))
                        conf = float(item.get("confidence", 0.0))
                        cv2.rectangle(display, (x1, y1), (x2, y2), (40, 40, 230), 3)
                        cv2.putText(
                            display,
                            f"{class_name} {conf:.2f}",
                            (x1, max(22, y1 - 10)),
                            cv2.FONT_HERSHEY_SIMPLEX,
                            0.7,
                            (40, 40, 230),
                            2,
                        )

        return display, {
            "mode": selected_mode,
            "measurements": measurements,
            "defects": defects,
        }


class PreviewLabel(QLabel):
    activated = pyqtSignal(str)

    def __init__(self, text: str = "No image selected", parent=None):
        super().__init__(text, parent)
        self._source = QPixmap()
        self._path = ""
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(320, 240)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setObjectName("DemoImageSurface")

    def set_image(self, path: str | Path):
        self._path = str(path)
        self._source = QPixmap(self._path)
        self.setCursor(Qt.CursorShape.PointingHandCursor if not self._source.isNull() else Qt.CursorShape.ArrowCursor)
        self.setToolTip("Click to open image viewer" if not self._source.isNull() else "")
        self._update_pixmap()

    def set_frame(self, frame: np.ndarray | None):
        self._path = ""
        self._source = _frame_to_pixmap(frame)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setToolTip("")
        self._update_pixmap()

    def clear_image(self, text: str = "No image selected"):
        self._path = ""
        self._source = QPixmap()
        self.setPixmap(QPixmap())
        self.setText(text)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setToolTip("")

    def _update_pixmap(self):
        if self._source.isNull():
            return
        self.setText("")
        target = self.size() - QtCore.QSize(20, 20)
        self.setPixmap(
            self._source.scaled(
                target,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def mousePressEvent(self, event):
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._path
            and not self._source.isNull()
        ):
            self.activated.emit(self._path)
        super().mousePressEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_pixmap()


class ImageViewerDialog(QtWidgets.QDialog):
    """Simple inspection-result viewer with zoom, fit and scroll/pan."""

    def __init__(self, image_path: str | Path, parent=None):
        super().__init__(parent)
        self.image_path = str(image_path)
        self._pixmap = QPixmap(self.image_path)
        self._zoom = 1.0
        self._drag_origin = None
        self._h_start = 0
        self._v_start = 0

        self.setWindowTitle("Result Image Viewer")
        self.resize(1180, 820)
        self.setMinimumSize(760, 560)
        self.setModal(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        tools = QHBoxLayout()
        tools.setSpacing(8)

        title = QLabel(Path(self.image_path).name)
        title.setObjectName("ViewerTitle")
        tools.addWidget(title)
        tools.addStretch(1)

        for label, slot in (
            ("−", self.zoom_out),
            ("+", self.zoom_in),
            ("Fit", self.fit_image),
            ("100%", self.actual_size),
        ):
            btn = QPushButton(label)
            btn.setObjectName("ViewerButton")
            btn.clicked.connect(slot)
            tools.addWidget(btn)

        close_btn = QPushButton("Close")
        close_btn.setObjectName("ViewerButton")
        close_btn.clicked.connect(self.accept)
        tools.addWidget(close_btn)
        root.addLayout(tools)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(False)
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setStyleSheet("QScrollArea{background:#0F172A;border:none;border-radius:10px;}")

        self.canvas = QLabel()
        self.canvas.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.canvas.setStyleSheet("background:#0F172A;")
        self.canvas.setMouseTracking(True)
        self.canvas.installEventFilter(self)
        self.scroll.viewport().installEventFilter(self)
        self.scroll.setWidget(self.canvas)
        root.addWidget(self.scroll, 1)

        hint = QLabel("Mouse wheel: zoom   •   Drag: pan   •   Scrollbars: move around image")
        hint.setObjectName("ViewerHint")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(hint)

        self.setStyleSheet("""
            QDialog { background:#F5F8FC; color:#172033; }
            QLabel#ViewerTitle { font:700 14px 'Segoe UI'; color:#172033; }
            QLabel#ViewerHint { font:500 11px 'Segoe UI'; color:#667085; }
            QPushButton#ViewerButton {
                min-height:34px; min-width:52px; padding:0 12px;
                border:1px solid #C8D5E5; border-radius:8px;
                background:#FFFFFF; color:#2459C4; font:700 11px 'Segoe UI';
            }
            QPushButton#ViewerButton:hover { background:#EEF4FF; }
        """)

        QtCore.QTimer.singleShot(0, self.fit_image)

    def _render(self):
        if self._pixmap.isNull():
            self.canvas.setText("Unable to load image")
            return
        w = max(1, int(self._pixmap.width() * self._zoom))
        h = max(1, int(self._pixmap.height() * self._zoom))
        scaled = self._pixmap.scaled(
            w, h,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.canvas.setPixmap(scaled)
        self.canvas.resize(scaled.size())

    def set_zoom(self, value: float):
        self._zoom = max(0.05, min(float(value), 8.0))
        self._render()

    def zoom_in(self):
        self.set_zoom(self._zoom * 1.20)

    def zoom_out(self):
        self.set_zoom(self._zoom / 1.20)

    def actual_size(self):
        self.set_zoom(1.0)

    def fit_image(self):
        if self._pixmap.isNull():
            return
        viewport = self.scroll.viewport().size()
        if viewport.width() <= 0 or viewport.height() <= 0:
            return
        sx = (viewport.width() - 20) / max(1, self._pixmap.width())
        sy = (viewport.height() - 20) / max(1, self._pixmap.height())
        self.set_zoom(min(sx, sy, 1.0))

    def eventFilter(self, obj, event):
        if event.type() == QtCore.QEvent.Type.Wheel:
            if event.angleDelta().y() > 0:
                self.zoom_in()
            else:
                self.zoom_out()
            return True

        if obj is self.canvas:
            if event.type() == QtCore.QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._drag_origin = event.globalPosition().toPoint()
                self._h_start = self.scroll.horizontalScrollBar().value()
                self._v_start = self.scroll.verticalScrollBar().value()
                self.canvas.setCursor(Qt.CursorShape.ClosedHandCursor)
                return True
            if event.type() == QtCore.QEvent.Type.MouseMove and self._drag_origin is not None:
                now = event.globalPosition().toPoint()
                delta = now - self._drag_origin
                self.scroll.horizontalScrollBar().setValue(self._h_start - delta.x())
                self.scroll.verticalScrollBar().setValue(self._v_start - delta.y())
                return True
            if event.type() == QtCore.QEvent.Type.MouseButtonRelease:
                self._drag_origin = None
                self.canvas.setCursor(Qt.CursorShape.OpenHandCursor)
                return True
        return super().eventFilter(obj, event)



class DemoCameraDiscoveryWorker(QtCore.QThread):
    completed = pyqtSignal(list)
    failed = pyqtSignal(str)

    def run(self):
        try:
            from services.capture.adapters.registry import get_adapter
            devices = get_adapter("hikrobot").discover("area")
            self.completed.emit(devices)
        except Exception as exc:
            self.failed.emit(str(exc))


class DemoLiveCameraWorker(QtCore.QThread):
    frame_ready = pyqtSignal(object)
    connected = pyqtSignal(str)
    failed = pyqtSignal(str)
    stopped = pyqtSignal()

    def __init__(self, device, parent=None):
        super().__init__(parent)
        self.device = device
        self._stop_event = threading.Event()

    def stop(self):
        self._stop_event.set()
        self.requestInterruption()

    def run(self):
        cam = None
        try:
            # EYRES camera simulation remains supported for hardware-free testing.
            if bool(getattr(self.device, "extra", {}).get("simulation")):
                from services.capture.adapters.base import simulation_frame
                frame_no = 0
                self.connected.emit(f"{self.device.model} • {self.device.serial}")
                while not self._stop_event.is_set() and not self.isInterruptionRequested():
                    self.frame_ready.emit(simulation_frame("area", frame_no))
                    frame_no += 1
                    self.msleep(80)
                return

            # Real Hikrobot MVS path. Keep the camera open for the whole live session;
            # this avoids opening/closing the device for every preview frame.
            import hik_capture as hkc

            devices = hkc.list_devices()
            requested_index = int(getattr(self.device, "extra", {}).get("index", self.device.backend_id))
            target = next((d for d in devices if int(d.index) == requested_index), None)
            if target is None:
                raise RuntimeError(
                    f"Hikrobot camera index {requested_index} was not found. "
                    f"Available: {[d.index for d in devices]}"
                )

            from services.hardware.reliability import require_serial
            require_serial(target.serial, self.device.serial)
            if sum(d.serial == target.serial for d in devices) != 1:
                raise RuntimeError("Duplicate Hikrobot serial")
            cam = hkc._open_camera(target.pinfo)
            try:
                hkc._gige_set_optimal_packet_size(cam)
            except Exception:
                pass
            # None keeps the current camera ExposureTime/Gain values while ensuring
            # continuous acquisition, TriggerMode Off and Mono8 for this demo.
            hkc._configure(cam, None, None)

            payload = hkc.MVCC_INTVALUE()
            hkc._sdk_ok(cam.MV_CC_GetIntValue("PayloadSize", payload), "Get PayloadSize")
            buf = (ctypes.c_ubyte * payload.nCurValue)()
            info = hkc.MV_FRAME_OUT_INFO_EX()

            hkc._sdk_ok(cam.MV_CC_StartGrabbing(), "StartGrabbing")
            self.connected.emit(f"{target.name} • {target.serial}")

            last_frame = time.monotonic()
            while not self._stop_event.is_set() and not self.isInterruptionRequested():
                if time.monotonic() - last_frame > 5:
                    raise RuntimeError("Live camera frame watchdog expired (5 seconds)")
                ret = cam.MV_CC_GetOneFrameTimeout(buf, ctypes.sizeof(buf), info, 250)
                if ret != hkc.MV_OK:
                    continue

                raw = memoryview(buf)[:info.nFrameLen]
                if info.enPixelType == hkc.PIX_MONO8:
                    frame = np.frombuffer(raw, dtype=np.uint8).reshape(info.nHeight, info.nWidth).copy()
                elif info.enPixelType == hkc.PIX_BGR8:
                    bgr = np.frombuffer(raw, dtype=np.uint8).reshape(info.nHeight, info.nWidth, 3)
                    frame = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
                else:
                    continue
                last_frame = time.monotonic()
                self.frame_ready.emit(frame)

        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            if cam is not None:
                try:
                    cam.MV_CC_StopGrabbing()
                except Exception:
                    pass
                try:
                    cam.MV_CC_CloseDevice()
                except Exception:
                    pass
                try:
                    cam.MV_CC_DestroyHandle()
                except Exception:
                    pass
            self.stopped.emit()


class DemoLiveInferenceWorker(QtCore.QThread):
    """Latest-frame live inference worker.

    ``submit_frame`` replaces the pending frame instead of appending to a queue.
    This keeps the displayed AI result current when model FPS is lower than
    camera FPS.
    """

    result_ready = pyqtSignal(object, object, float)
    status = pyqtSignal(str)
    failed = pyqtSignal(str)
    stopped = pyqtSignal()

    def __init__(
        self,
        engine: DemoInferenceEngine,
        selected_mode: str,
        measurement_model: Path,
        defect_model: Path,
        measurement_confidence: float,
        defect_confidence: float,
        calibration: dict[str, float],
        parent=None,
    ):
        super().__init__(parent)
        self.engine = engine
        self.selected_mode = str(selected_mode)
        self.measurement_model = Path(measurement_model)
        self.defect_model = Path(defect_model)
        self.measurement_confidence = float(measurement_confidence)
        self.defect_confidence = float(defect_confidence)
        self.calibration = dict(calibration)

        self._stop_event = threading.Event()
        self._frame_event = threading.Event()
        self._frame_lock = threading.Lock()
        self._latest_frame: np.ndarray | None = None
        self._smoothed_fps = 0.0

    def submit_frame(self, frame: np.ndarray | None):
        if frame is None or self._stop_event.is_set():
            return
        try:
            copied = np.array(frame, copy=True)
        except Exception:
            return
        with self._frame_lock:
            self._latest_frame = copied
        self._frame_event.set()

    def stop(self):
        self._stop_event.set()
        self._frame_event.set()
        self.requestInterruption()

    def _take_latest_frame(self) -> np.ndarray | None:
        with self._frame_lock:
            frame = self._latest_frame
            self._latest_frame = None
            if self._latest_frame is None:
                self._frame_event.clear()
        return frame

    def run(self):
        try:
            self.status.emit("AI LIVE  •  Loading model(s)...")
            while not self._stop_event.is_set() and not self.isInterruptionRequested():
                self._frame_event.wait(0.20)
                if self._stop_event.is_set() or self.isInterruptionRequested():
                    break

                frame = self._take_latest_frame()
                if frame is None:
                    continue

                started = time.perf_counter()
                display, payload = self.engine.inspect_live_frame(
                    frame=frame,
                    selected_mode=self.selected_mode,
                    measurement_model=self.measurement_model,
                    defect_model=self.defect_model,
                    measurement_confidence=self.measurement_confidence,
                    defect_confidence=self.defect_confidence,
                    calibration=self.calibration,
                )
                elapsed = max(1e-6, time.perf_counter() - started)
                instant_fps = 1.0 / elapsed
                if self._smoothed_fps <= 0:
                    self._smoothed_fps = instant_fps
                else:
                    self._smoothed_fps = (self._smoothed_fps * 0.75) + (instant_fps * 0.25)
                self.result_ready.emit(display, payload, float(self._smoothed_fps))
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            self.stopped.emit()


class DemoInspectionWorker(QtCore.QThread):
    item_started = pyqtSignal(int, int, str)
    item_completed = pyqtSignal(dict)
    progress = pyqtSignal(int, int)
    failed = pyqtSignal(str)
    batch_completed = pyqtSignal(list)

    def __init__(
        self,
        engine: DemoInferenceEngine,
        image_paths: list[Path],
        first_output_number: int,
        selected_mode: str,
        measurement_model: Path,
        defect_model: Path,
        output_root: Path,
        measurement_confidence: float,
        defect_confidence: float,
        calibration: dict[str, float],
        parent=None,
    ):
        super().__init__(parent)
        self.engine = engine
        self.image_paths = [Path(p) for p in image_paths]
        self.first_output_number = int(first_output_number)
        self.selected_mode = selected_mode
        self.measurement_model = Path(measurement_model)
        self.defect_model = Path(defect_model)
        self.output_root = Path(output_root)
        self.measurement_confidence = float(measurement_confidence)
        self.defect_confidence = float(defect_confidence)
        self.calibration = dict(calibration)

    def run(self):
        payloads: list[dict[str, Any]] = []
        try:
            capture_dir = self.output_root / "captured"
            capture_dir.mkdir(parents=True, exist_ok=True)
            total = len(self.image_paths)
            for offset, source_path in enumerate(self.image_paths):
                if self.isInterruptionRequested():
                    break
                output_number = self.first_output_number + offset
                self.item_started.emit(offset + 1, total, source_path.name)

                image = cv2.imread(str(source_path), cv2.IMREAD_COLOR)
                if image is None:
                    raise RuntimeError(f"Unable to read input image: {source_path}")
                captured_path = capture_dir / f"{output_number}_C.jpg"
                if not cv2.imwrite(str(captured_path), image):
                    raise RuntimeError(f"Unable to save captured copy: {captured_path}")

                payload = self.engine.inspect(
                    captured_path=captured_path,
                    output_number=output_number,
                    selected_mode=self.selected_mode,
                    measurement_model=self.measurement_model,
                    defect_model=self.defect_model,
                    output_root=self.output_root,
                    measurement_confidence=self.measurement_confidence,
                    defect_confidence=self.defect_confidence,
                    calibration=self.calibration,
                )
                payload["source_path"] = str(source_path)
                payloads.append(payload)
                self.item_completed.emit(payload)
                self.progress.emit(offset + 1, total)
            self.batch_completed.emit(payloads)
        except Exception as exc:
            self.failed.emit(str(exc))


class _SummaryTile(QFrame):
    def __init__(self, title: str, value: str = "-", parent=None):
        super().__init__(parent)
        self.setObjectName("SummaryTile")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 11, 14, 11)
        lay.setSpacing(3)
        title_label = QLabel(title)
        title_label.setObjectName("SummaryTitle")
        self.value_label = QLabel(value)
        self.value_label.setObjectName("SummaryValue")
        lay.addWidget(title_label)
        lay.addWidget(self.value_label)



class _ResultCard(QFrame):
    image_requested = pyqtSignal(str)

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.setObjectName("DemoCard")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)
        top = QHBoxLayout()
        title_label = QLabel(title)
        title_label.setObjectName("CardTitle")
        self.status_badge = QLabel("Not processed")
        self.status_badge.setObjectName("ReadyBadge")
        top.addWidget(title_label)
        top.addStretch(1)
        top.addWidget(self.status_badge)
        lay.addLayout(top)
        self.image = PreviewLabel("No output")
        self.image.setMinimumHeight(260)
        self.image.activated.connect(self.image_requested.emit)
        lay.addWidget(self.image, 1)
        self.details = QLabel("No result available.")
        self.details.setWordWrap(True)
        self.details.setObjectName("ResultDetails")
        lay.addWidget(self.details)


class DemoInspectionPageQt6(QWidget):
    toast_requested = pyqtSignal(str, str)
    IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff"}

    def __init__(self, user: dict | None = None, parent=None):
        super().__init__(parent)
        self.current_user = user or {}
        self.config = get_config()
        self.config.ensure_runtime_directories()

        self.settings = QtCore.QSettings("EYRES AI", "Inspection Platform")
        self.demo_profiles = DEMO_PROFILES
        saved_profile = self.settings.value("demo/active_profile", DEFAULT_DEMO_PROFILE_KEY, type=str)
        if saved_profile not in self.demo_profiles:
            saved_profile = DEFAULT_DEMO_PROFILE_KEY
        self.active_profile_key = str(saved_profile)
        self.active_profile = dict(self.demo_profiles[self.active_profile_key])

        self.demo_root = self.config.data_dir / "demo_inspection" / self.active_profile_key
        self.output_root = self.demo_root / "output"
        self.capture_dir = self.output_root / "captured"
        self._ensure_runtime_folders()

        self.measurement_model_path = self._profile_model_path("measurement_model", "measurement.pt")
        self.defect_model_path = self._profile_model_path("defect_model", "defect.pt")
        self.builtin_sample_dir = self._profile_asset_path("sample_dir", "samples")

        self.source_mode = str(self.active_profile.get("default_source", "demo"))
        self.selected_mode = str(self.active_profile.get("default_mode", "both"))
        self.measurement_confidence = float(
            self.active_profile.get("measurement_confidence", DEFAULT_MEASUREMENT_CONFIDENCE)
        )
        self.defect_confidence = float(
            self.active_profile.get("defect_confidence", DEFAULT_DEFECT_CONFIDENCE)
        )
        profile_calibration = dict(self.active_profile.get("calibration", {}))
        self.calibration = {
            "c2_diameter": float(profile_calibration.get("c2_diameter", DEFAULT_MM_C2_DIA)),
            "c1_c2": float(profile_calibration.get("c1_c2", DEFAULT_MM_C1_C2)),
            "c1_c5": float(profile_calibration.get("c1_c5", DEFAULT_MM_C1_C5)),
            "c2_c5": float(profile_calibration.get("c2_c5", DEFAULT_MM_C2_C5)),
            "worst": float(profile_calibration.get("worst", DEFAULT_MM_WORST)),
            "side": float(profile_calibration.get("side", DEFAULT_MM_SIDE)),
        }

        self.image_paths: list[Path] = []
        self.current_image_index = -1
        self.input_source_name = "Not configured"
        self.engine = DemoInferenceEngine()
        self.inspection_worker: DemoInspectionWorker | None = None
        self.camera_discovery_worker: DemoCameraDiscoveryWorker | None = None
        self.camera_devices: list[Any] = []
        self.selected_camera = None
        self.live_worker: DemoLiveCameraWorker | None = None
        self.live_last_frame: np.ndarray | None = None
        self.live_connected = False
        self.live_inference_worker: DemoLiveInferenceWorker | None = None
        self.live_ai_last_payload: dict[str, Any] | None = None
        self.live_ai_fps = 0.0
        self.batch_payloads: list[dict[str, Any]] = []
        self.last_payload: dict[str, Any] | None = None
        self.result_index = -1
        self.setup_validated = False
        self.results_ready = False
        self._active_tab = "setup"

        self._build_ui()
        self._apply_style()
        self._source_mode_changed()
        self._refresh_preflight()
        self._show_tab("setup", force=True)

    def _ensure_runtime_folders(self):
        for folder in (
            self.demo_root,
            self.output_root,
            self.capture_dir,
            self.output_root / "measure",
            self.output_root / "defect",
        ):
            folder.mkdir(parents=True, exist_ok=True)

    def _profile_asset_path(self, field: str, fallback_name: str) -> Path:
        raw = str(self.active_profile.get(field, "") or "").strip()
        if raw:
            candidate = Path(raw)
            if not candidate.is_absolute():
                candidate = _project_root() / candidate
            return candidate
        return _project_root() / "Media" / "demo_inspection" / "unconfigured" / self.active_profile_key / fallback_name

    def _profile_model_path(self, field: str, fallback_name: str) -> Path:
        default_path = self._profile_asset_path(field, fallback_name)
        setting_key = f"demo/profiles/{self.active_profile_key}/{field}"
        saved = self.settings.value(setting_key, str(default_path), type=str)

        # A path selected on another PC may be stored in QSettings as an
        # absolute path. Do not let that stale path block the Demo page when
        # the profile's bundled model exists in the current EYRES project.
        saved_path = Path(str(saved or "")).expanduser()
        if saved_path.is_file():
            return saved_path

        if default_path.is_file():
            # Replace the stale per-PC override with the portable profile path.
            self.settings.remove(setting_key)
            return default_path

        # Preserve the saved path in the UI when neither location exists so
        # the operator can see exactly what is missing.
        return saved_path if str(saved or "").strip() else default_path

    def _set_profile_runtime_paths(self):
        self.demo_root = self.config.data_dir / "demo_inspection" / self.active_profile_key
        self.output_root = self.demo_root / "output"
        self.capture_dir = self.output_root / "captured"
        self._ensure_runtime_folders()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        self.tab_bar = QFrame(objectName="DemoTabBar")
        tl = QHBoxLayout(self.tab_bar)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(4)
        self.tab_buttons: dict[str, QPushButton] = {}
        for key, label, icon_name in (
            ("setup", "Inspection Setup", "maintenance"),
            ("inspection", "Inspection", "capture"),
            ("results", "Results", "diagnostics"),
        ):
            button = QPushButton(label)
            button.setObjectName("DemoTab")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setIcon(icon(icon_name, "#2868E8", 18, prefer_legacy=False))
            button.setIconSize(QtCore.QSize(18, 18))
            button.clicked.connect(lambda _checked=False, tab_key=key: self._show_tab(tab_key))
            self.tab_buttons[key] = button
            tl.addWidget(button)
        tl.addStretch(1)
        root.addWidget(self.tab_bar)

        self.stack = QStackedWidget(objectName="DemoStack")
        self.setup_page = self._build_setup_page()
        self.inspection_page = self._build_inspection_page()
        self.results_page = self._build_results_page()
        self.stack.addWidget(self.setup_page)
        self.stack.addWidget(self.inspection_page)
        self.stack.addWidget(self.results_page)
        root.addWidget(self.stack, 1)

        self.tab_buttons["inspection"].setEnabled(False)
        self.tab_buttons["results"].setEnabled(False)

    def _build_mode_segment(self, target: str) -> QWidget:
        host = QFrame(objectName="SegmentHost")
        layout = QHBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        mapping: dict[str, QPushButton] = {}
        for key, title in (("defect", "Defect"), ("measurement", "Measurement"), ("both", "Both")):
            b = QPushButton(title)
            b.setObjectName("SegmentButton")
            b.setCheckable(True)
            b.setChecked(key == self.selected_mode)
            b.clicked.connect(lambda _checked=False, mode_key=key: self.set_mode(mode_key))
            layout.addWidget(b)
            mapping[key] = b
        if target == "setup":
            self.setup_mode_buttons = mapping
        else:
            self.inspection_mode_buttons = mapping
        return host


    def _build_setup_page(self) -> QWidget:
        page = QScrollArea()
        page.setObjectName("DemoScroll")
        page.setWidgetResizable(True)
        page.setFrameShape(QFrame.Shape.NoFrame)
        host = QWidget(objectName="DemoPage")
        root = QVBoxLayout(host)
        root.setContentsMargins(0, 0, 6, 0)
        root.setSpacing(10)

        # Source + mode in one compact card.
        source_mode_card = QFrame(objectName="DemoCard")
        grid = QGridLayout(source_mode_card)
        grid.setContentsMargins(16, 14, 16, 14)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)

        title = QLabel("Inspection Setup")
        title.setObjectName("CardTitle")
        grid.addWidget(title, 0, 0, 1, 4)

        grid.addWidget(QLabel("Demo Type"), 1, 0)
        self.profile_combo = QComboBox()
        self.profile_combo.setObjectName("DemoCombo")
        active_index = 0
        for idx, (profile_key, profile) in enumerate(self.demo_profiles.items()):
            self.profile_combo.addItem(str(profile.get("display_name", profile_key)), profile_key)
            if profile_key == self.active_profile_key:
                active_index = idx
        self.profile_combo.setCurrentIndex(active_index)
        self.profile_combo.currentIndexChanged.connect(self._profile_changed)
        grid.addWidget(self.profile_combo, 1, 1, 1, 3)

        grid.addWidget(QLabel("Source"), 2, 0)
        self.source_combo = QComboBox()
        self.source_combo.setObjectName("DemoCombo")
        self._populate_source_combo()
        self.source_combo.currentIndexChanged.connect(self._source_mode_changed)
        grid.addWidget(self.source_combo, 2, 1)

        grid.addWidget(QLabel("Mode"), 2, 2)
        grid.addWidget(self._build_mode_segment("setup"), 2, 3)

        # Kept for existing state updates, intentionally hidden to reduce detail.
        self.source_help = QLabel()
        self.source_help.hide()
        self.selected_mode_label = QLabel("Selected mode: Both")
        self.selected_mode_label.hide()
        root.addWidget(source_mode_card)

        # Camera selection is shown only when Live Camera is selected.
        self.camera_setup_card = QFrame(objectName="DemoCard")
        cg = QGridLayout(self.camera_setup_card)
        cg.setContentsMargins(16, 12, 16, 12)
        cg.setHorizontalSpacing(10)
        cg.setVerticalSpacing(8)
        camera_title = QLabel("Live Camera")
        camera_title.setObjectName("CardTitle")
        cg.addWidget(camera_title, 0, 0)

        self.camera_combo = QComboBox()
        self.camera_combo.setObjectName("DemoCombo")
        self.camera_combo.currentIndexChanged.connect(self._camera_selection_changed)
        cg.addWidget(self.camera_combo, 0, 1)

        self.scan_camera_btn = QPushButton("Scan")
        self.scan_camera_btn.setObjectName("SecondaryButton")
        self.scan_camera_btn.clicked.connect(self._scan_live_cameras)
        cg.addWidget(self.scan_camera_btn, 0, 2)

        self.camera_setup_status = QLabel("Select Live Camera to scan for Hikrobot devices.")
        self.camera_setup_status.setObjectName("ModelStatus")
        cg.addWidget(self.camera_setup_status, 1, 0, 1, 3)
        self.camera_setup_card.setVisible(False)
        root.addWidget(self.camera_setup_card)

        model_card = QFrame(objectName="DemoCard")
        mg = QGridLayout(model_card)
        mg.setContentsMargins(16, 14, 16, 14)
        mg.setHorizontalSpacing(10)
        mg.setVerticalSpacing(10)

        mt = QLabel("Models")
        mt.setObjectName("CardTitle")
        mg.addWidget(mt, 0, 0, 1, 3)

        self.measurement_model_edit = QLineEdit(str(self.measurement_model_path))
        self.measurement_model_edit.setObjectName("PathField")
        self.measurement_model_edit.setReadOnly(True)
        bm = QPushButton("Browse")
        bm.setObjectName("SecondaryButton")
        bm.clicked.connect(self._browse_measurement_model)
        mg.addWidget(QLabel("Measurement"), 1, 0)
        mg.addWidget(self.measurement_model_edit, 1, 1)
        mg.addWidget(bm, 1, 2)

        self.defect_model_edit = QLineEdit(str(self.defect_model_path))
        self.defect_model_edit.setObjectName("PathField")
        self.defect_model_edit.setReadOnly(True)
        bd = QPushButton("Browse")
        bd.setObjectName("SecondaryButton")
        bd.clicked.connect(self._browse_defect_model)
        mg.addWidget(QLabel("Defect"), 2, 0)
        mg.addWidget(self.defect_model_edit, 2, 1)
        mg.addWidget(bd, 2, 2)

        self.model_status_detail = QLabel()
        self.model_status_detail.setObjectName("ModelStatus")
        self.model_status_detail.setWordWrap(False)
        mg.addWidget(self.model_status_detail, 3, 0, 1, 3)
        root.addWidget(model_card)

        params_card = QFrame(objectName="DemoCard")
        pg = QGridLayout(params_card)
        pg.setContentsMargins(16, 14, 16, 14)
        pg.setHorizontalSpacing(12)
        pg.setVerticalSpacing(8)

        pt = QLabel("Parameters")
        pt.setObjectName("CardTitle")
        pg.addWidget(pt, 0, 0, 1, 6)

        self.measure_conf_spin = self._spin(self.measurement_confidence, 0.01, 1.0, 0.01, 2)
        self.defect_conf_spin = self._spin(self.defect_confidence, 0.01, 1.0, 0.01, 2)
        pg.addWidget(QLabel("Measure conf."), 1, 0)
        pg.addWidget(self.measure_conf_spin, 1, 1)
        pg.addWidget(QLabel("Defect conf."), 1, 2)
        pg.addWidget(self.defect_conf_spin, 1, 3)

        self.calibration_spins: dict[str, QDoubleSpinBox] = {}
        calibration_fields = (
            ("c2_diameter", "C2 Dia.", self.calibration["c2_diameter"]),
            ("c1_c2", "C1-C2", self.calibration["c1_c2"]),
            ("c1_c5", "C1-C5", self.calibration["c1_c5"]),
            ("c2_c5", "C2-C5", self.calibration["c2_c5"]),
            ("worst", "Worst", self.calibration["worst"]),
            ("side", "Side", self.calibration["side"]),
        )
        for idx, (key, label, value) in enumerate(calibration_fields):
            row = 2 + idx // 3
            col = (idx % 3) * 2
            spin = self._spin(value, 0.001, 10.0, 0.001, 3)
            spin.setSuffix(" mm/px")
            self.calibration_spins[key] = spin
            pg.addWidget(QLabel(label), row, col)
            pg.addWidget(spin, row, col + 1)
        root.addWidget(params_card)

        ready_card = QFrame(objectName="DemoCard")
        rl = QHBoxLayout(ready_card)
        rl.setContentsMargins(16, 12, 16, 12)

        self.preflight_label = QLabel("Checking setup...")
        self.preflight_label.setObjectName("PreflightStatus")

        self.refresh_preflight_btn = QPushButton("Check")
        self.refresh_preflight_btn.setObjectName("SecondaryButton")
        self.refresh_preflight_btn.clicked.connect(self._refresh_preflight)

        self.continue_btn = QPushButton("Continue")
        self.continue_btn.setObjectName("PrimaryButton")
        self.continue_btn.clicked.connect(self._continue_to_inspection)

        rl.addWidget(self.preflight_label, 1)
        rl.addWidget(self.refresh_preflight_btn)
        rl.addWidget(self.continue_btn)
        root.addWidget(ready_card)
        root.addStretch(1)

        page.setWidget(host)
        return page


    def _build_inspection_page(self) -> QWidget:
        page = QWidget(objectName="DemoPage")
        layout = QHBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        preview_card = QFrame(objectName="DemoCard")
        pl = QVBoxLayout(preview_card)
        pl.setContentsMargins(12, 12, 12, 12)
        pl.setSpacing(8)

        header = QHBoxLayout()
        title = QLabel("Inspection")
        title.setObjectName("CardTitle")
        self.image_counter_label = QLabel("No image loaded")
        self.image_counter_label.setObjectName("MutedStrong")
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(self.image_counter_label)
        pl.addLayout(header)

        self.input_preview = PreviewLabel("Complete setup to begin")
        pl.addWidget(self.input_preview, 1)

        # Large status/progress strip directly below the image so running state is obvious.
        self.run_strip = QFrame(objectName="RunStrip")
        run_layout = QHBoxLayout(self.run_strip)
        run_layout.setContentsMargins(12, 8, 12, 8)
        run_layout.setSpacing(10)
        self.processing_status = QLabel("Ready")
        self.processing_status.setObjectName("RunStatus")
        self.processing_status.setWordWrap(False)
        self.progress_bar = QtWidgets.QProgressBar()
        self.progress_bar.setObjectName("DemoProgress")
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        run_layout.addWidget(self.processing_status, 1)
        run_layout.addWidget(self.progress_bar, 1)
        pl.addWidget(self.run_strip)

        nav = QHBoxLayout()
        self.prev_btn = QPushButton("Previous")
        self.prev_btn.setObjectName("SecondaryButton")
        self.prev_btn.clicked.connect(self._previous_image)
        self.next_btn = QPushButton("Next")
        self.next_btn.setObjectName("SecondaryButton")
        self.next_btn.clicked.connect(self._next_image)
        self.selected_name_label = QLabel("No image selected")
        self.selected_name_label.setObjectName("MutedStrong")
        nav.addWidget(self.prev_btn)
        nav.addWidget(self.next_btn)
        nav.addWidget(self.selected_name_label, 1)
        pl.addLayout(nav)

        control = QFrame(objectName="DemoCard")
        control.setMinimumWidth(310)
        control.setMaximumWidth(390)
        cl = QVBoxLayout(control)
        cl.setContentsMargins(16, 14, 16, 14)
        cl.setSpacing(9)

        ct = QLabel("Controls")
        ct.setObjectName("CardTitle")
        cl.addWidget(ct)

        self.setup_summary = QLabel("Setup not completed")
        self.setup_summary.setObjectName("CompactSummary")
        self.setup_summary.setWordWrap(True)
        cl.addWidget(self.setup_summary)

        self.load_builtin_btn = QPushButton("Reload Demo Images")
        self.load_builtin_btn.setObjectName("SecondaryButton")
        self.load_builtin_btn.clicked.connect(lambda: self._load_builtin_demo_set(silent=False))
        cl.addWidget(self.load_builtin_btn)

        self.upload_image_btn = QPushButton("Upload Images")
        self.upload_image_btn.setObjectName("SecondaryButton")
        self.upload_image_btn.clicked.connect(self._upload_images)
        cl.addWidget(self.upload_image_btn)

        self.upload_folder_btn = QPushButton("Upload Folder")
        self.upload_folder_btn.setObjectName("SecondaryButton")
        self.upload_folder_btn.clicked.connect(self._upload_folder)
        cl.addWidget(self.upload_folder_btn)

        self.live_placeholder = QLabel("Camera ready")
        self.live_placeholder.setObjectName("ModelStatus")
        self.live_placeholder.setWordWrap(True)
        cl.addWidget(self.live_placeholder)

        self.start_live_btn = QPushButton("Start Live")
        self.start_live_btn.setObjectName("SecondaryButton")
        self.start_live_btn.clicked.connect(self._start_live_camera)
        cl.addWidget(self.start_live_btn)

        self.stop_live_btn = QPushButton("Stop Live")
        self.stop_live_btn.setObjectName("SecondaryButton")
        self.stop_live_btn.clicked.connect(self._stop_live_camera)
        cl.addWidget(self.stop_live_btn)

        self.capture_live_btn = QPushButton("Capture && Inspect")
        self.capture_live_btn.setObjectName("PrimaryButton")
        self.capture_live_btn.clicked.connect(self._capture_live_and_inspect)
        cl.addWidget(self.capture_live_btn)

        self.live_inspect_btn = QPushButton("Live Inspect")
        self.live_inspect_btn.setObjectName("PrimaryButton")
        self.live_inspect_btn.setToolTip("Continuously run AI on the newest live camera frame")
        self.live_inspect_btn.clicked.connect(self._start_live_inspection)
        cl.addWidget(self.live_inspect_btn)

        self.stop_live_inspect_btn = QPushButton("Stop Live Inspect")
        self.stop_live_inspect_btn.setObjectName("SecondaryButton")
        self.stop_live_inspect_btn.clicked.connect(self._stop_live_inspection)
        cl.addWidget(self.stop_live_inspect_btn)

        divider = QFrame(objectName="Divider")
        divider.setFixedHeight(1)
        cl.addWidget(divider)

        self.inspect_current_btn = QPushButton("Inspect Current")
        self.inspect_current_btn.setObjectName("PrimaryButton")
        self.inspect_current_btn.clicked.connect(self._inspect_current)
        cl.addWidget(self.inspect_current_btn)

        self.inspect_all_btn = QPushButton("Inspect All")
        self.inspect_all_btn.setObjectName("SecondaryButton")
        self.inspect_all_btn.clicked.connect(self._inspect_all)
        cl.addWidget(self.inspect_all_btn)

        back = QPushButton("Back to Setup")
        back.setObjectName("SecondaryButton")
        back.clicked.connect(self._back_to_setup)
        cl.addWidget(back)
        cl.addStretch(1)

        layout.addWidget(preview_card, 8)
        layout.addWidget(control, 2)
        return page


    def _build_results_page(self) -> QWidget:
        page = QWidget(objectName="DemoPage")
        root = QVBoxLayout(page)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        summary = QFrame(objectName="DemoCard")
        sl = QHBoxLayout(summary)
        sl.setContentsMargins(10, 8, 10, 8)
        sl.setSpacing(8)
        self.summary_status = _SummaryTile("Status", "Not processed")
        self.summary_source = _SummaryTile("Source", "-")
        self.summary_mode = _SummaryTile("Mode", "Both")
        self.summary_counter = _SummaryTile("Result", "-")
        for tile in (self.summary_status, self.summary_source, self.summary_mode, self.summary_counter):
            sl.addWidget(tile, 1)
        root.addWidget(summary)

        cards = QHBoxLayout()
        cards.setSpacing(10)
        self.measure_card = _ResultCard("Measurement")
        self.defect_card = _ResultCard("Defect")
        self.measure_card.image_requested.connect(self._open_result_viewer)
        self.defect_card.image_requested.connect(self._open_result_viewer)
        cards.addWidget(self.measure_card, 1)
        cards.addWidget(self.defect_card, 1)
        root.addLayout(cards, 1)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self.result_prev_btn = QPushButton("Previous")
        self.result_prev_btn.setObjectName("SecondaryButton")
        self.result_prev_btn.clicked.connect(self._previous_result)
        self.result_next_btn = QPushButton("Next")
        self.result_next_btn.setObjectName("SecondaryButton")
        self.result_next_btn.clicked.connect(self._next_result)

        self.output_path_label = QLabel("Click an output image to zoom.")
        self.output_path_label.setObjectName("ResultHint")

        back_btn = QPushButton("Back to Inspection")
        back_btn.setObjectName("SecondaryButton")
        back_btn.clicked.connect(lambda: self._show_tab("inspection", force=True))

        open_btn = QPushButton("Output Folder")
        open_btn.setObjectName("SecondaryButton")
        open_btn.clicked.connect(self._open_output_folder)

        bottom.addWidget(self.result_prev_btn)
        bottom.addWidget(self.result_next_btn)
        bottom.addWidget(self.output_path_label, 1)
        bottom.addWidget(back_btn)
        bottom.addWidget(open_btn)
        root.addLayout(bottom)
        return page

    def _open_result_viewer(self, image_path: str):
        if not image_path or not Path(image_path).is_file():
            return
        viewer = ImageViewerDialog(image_path, self)
        viewer.exec()

    def _spin(self, value, minimum, maximum, step, decimals):
        spin = QDoubleSpinBox()
        spin.setObjectName("DemoSpin")
        spin.setRange(float(minimum), float(maximum))
        spin.setSingleStep(float(step))
        spin.setDecimals(int(decimals))
        spin.setValue(float(value))
        return spin


    def _apply_style(self):
        self.setStyleSheet("""
        QWidget#DemoPage, QScrollArea#DemoScroll { background:transparent; }
        QFrame#DemoCard { background:#FFFFFF; border:1px solid #DCE4EF; border-radius:12px; }
        QFrame#DemoTabBar { background:transparent; border:none; }

        QLabel {
            color:#25324A;
            font:500 12px 'Segoe UI';
        }
        QLabel#CardTitle { color:#172033; font:700 16px 'Segoe UI'; }
        QLabel#MutedStrong { color:#475467; font:600 12px 'Segoe UI'; }
        QLabel#ModelStatus { color:#138A43; font:600 11px 'Segoe UI'; }
        QLabel#PreflightStatus { color:#2459C4; font:700 12px 'Segoe UI'; }
        QLabel#CompactSummary {
            background:#F8FAFC; color:#344054; border:1px solid #E6EBF2;
            border-radius:8px; padding:9px; font:600 11px 'Segoe UI';
        }
        QLabel#WarningText {
            background:#FFF7E6; color:#9A5A00; border:1px solid #F1D39B;
            border-radius:8px; padding:9px; font:600 11px 'Segoe UI';
        }
        QLabel#RunStatus { color:#2459C4; font:700 12px 'Segoe UI'; }
        QLabel#ReadyBadge {
            background:#EAF8EF; color:#138A43; border-radius:10px;
            padding:4px 10px; font:700 11px 'Segoe UI';
        }
        QLabel#ResultDetails {
            background:#F8FAFC; color:#25324A; border:1px solid #E6EBF2;
            border-radius:8px; padding:9px; font:600 12px 'Segoe UI';
        }
        QLabel#ResultHint { color:#667085; font:600 11px 'Segoe UI'; }
        QLabel#DemoImageSurface {
            background:#0F172A; color:#CBD5E1; border:1px solid #CBD5E1;
            border-radius:9px; font:600 13px 'Segoe UI';
        }

        QPushButton#DemoTab {
            min-height:38px; padding:0 16px; border:1px solid #D6DFEB;
            border-radius:8px; background:#FFFFFF; color:#344054; font:700 12px 'Segoe UI';
        }
        QPushButton#DemoTab:checked { background:#2F6FED; color:#FFFFFF; border-color:#2F6FED; }
        QPushButton#DemoTab:disabled { background:#F5F7FA; color:#98A2B3; border-color:#E3E7ED; }

        QFrame#SegmentHost { background:#F5F7FA; border:1px solid #D7DFE9; border-radius:8px; }
        QPushButton#SegmentButton {
            min-height:36px; border:none; background:transparent; color:#344054;
            font:700 11px 'Segoe UI'; padding:0 12px;
        }
        QPushButton#SegmentButton:checked { background:#2F6FED; color:#FFFFFF; border-radius:7px; }

        QPushButton#PrimaryButton {
            min-height:40px; border:none; border-radius:8px; background:#2F6FED;
            color:#FFFFFF; font:700 12px 'Segoe UI'; padding:0 14px;
        }
        QPushButton#PrimaryButton:hover { background:#245FCF; }
        QPushButton#PrimaryButton:disabled { background:#AFC3E9; color:#F8FAFC; }

        QPushButton#SecondaryButton {
            min-height:36px; border:1px solid #BFD0E6; border-radius:8px;
            background:#FFFFFF; color:#2459C4; font:700 11px 'Segoe UI'; padding:0 12px;
        }
        QPushButton#SecondaryButton:hover { background:#F4F8FF; }
        QPushButton#SecondaryButton:disabled { color:#98A2B3; border-color:#E0E5EC; }

        QLineEdit#PathField, QComboBox#DemoCombo, QDoubleSpinBox#DemoSpin {
            min-height:38px; background:#FFFFFF; border:1px solid #D3DCE7;
            border-radius:8px; padding:0 10px; color:#344054; font:600 11px 'Segoe UI';
        }

        QFrame#Divider { background:#E8EDF3; border:none; }
        QFrame#SummaryTile { background:#F8FAFD; border:1px solid #E1E7EF; border-radius:9px; }
        QLabel#SummaryTitle { color:#667085; font:600 10px 'Segoe UI'; }
        QLabel#SummaryValue { color:#172033; font:700 14px 'Segoe UI'; }

        QFrame#RunStrip {
            background:#EEF4FF; border:1px solid #D7E5FF; border-radius:9px;
        }
        QProgressBar#DemoProgress {
            min-height:24px; background:#FFFFFF; border:1px solid #C9D8EA;
            border-radius:7px; text-align:center; color:#344054; font:700 10px 'Segoe UI';
        }
        QProgressBar#DemoProgress::chunk { background:#2F6FED; border-radius:6px; }
        """)

    # ------------------------------------------------------------------
    # Navigation and setup
    # ------------------------------------------------------------------
    def _show_tab(self, key: str, force: bool = False):
        if key == "inspection" and not (self.setup_validated or force):
            return
        if key == "results" and not (self.results_ready or force):
            return
        if key == "setup" and self.source_mode == "live":
            self._stop_live_camera(wait=False)
        mapping = {"setup": 0, "inspection": 1, "results": 2}
        self._active_tab = key
        self.stack.setCurrentIndex(mapping.get(key, 0))
        for k, b in self.tab_buttons.items():
            b.setChecked(k == key)

    def _populate_source_combo(self):
        if not hasattr(self, "source_combo"):
            return
        current = str(self.active_profile.get("default_source", "demo"))
        allowed = list(self.active_profile.get("source_modes", ["demo", "upload", "live"]))
        labels = {
            "demo": "Built-in Demo Images",
            "upload": "Uploaded Images / Folder",
            "live": "Live Camera",
        }
        self.source_combo.blockSignals(True)
        self.source_combo.clear()
        for key in allowed:
            if key in labels:
                self.source_combo.addItem(labels[key], key)
        target = self.source_combo.findData(current)
        self.source_combo.setCurrentIndex(target if target >= 0 else 0)
        self.source_combo.blockSignals(False)
        self.source_mode = str(self.source_combo.currentData() or "demo")

    def _profile_changed(self, _index: int = -1):
        profile_key = str(self.profile_combo.currentData() or DEFAULT_DEMO_PROFILE_KEY)
        if profile_key not in self.demo_profiles or profile_key == self.active_profile_key:
            return

        self._stop_live_camera(wait=True)
        self.active_profile_key = profile_key
        self.active_profile = dict(self.demo_profiles[profile_key])
        self.settings.setValue("demo/active_profile", profile_key)
        self._set_profile_runtime_paths()

        self.measurement_model_path = self._profile_model_path("measurement_model", "measurement.pt")
        self.defect_model_path = self._profile_model_path("defect_model", "defect.pt")
        self.builtin_sample_dir = self._profile_asset_path("sample_dir", "samples")
        self.measurement_model_edit.setText(str(self.measurement_model_path))
        self.defect_model_edit.setText(str(self.defect_model_path))

        self.measurement_confidence = float(
            self.active_profile.get("measurement_confidence", DEFAULT_MEASUREMENT_CONFIDENCE)
        )
        self.defect_confidence = float(
            self.active_profile.get("defect_confidence", DEFAULT_DEFECT_CONFIDENCE)
        )
        self.measure_conf_spin.setValue(self.measurement_confidence)
        self.defect_conf_spin.setValue(self.defect_confidence)

        profile_cal = dict(self.active_profile.get("calibration", {}))
        fallback = {
            "c2_diameter": DEFAULT_MM_C2_DIA,
            "c1_c2": DEFAULT_MM_C1_C2,
            "c1_c5": DEFAULT_MM_C1_C5,
            "c2_c5": DEFAULT_MM_C2_C5,
            "worst": DEFAULT_MM_WORST,
            "side": DEFAULT_MM_SIDE,
        }
        for key, spin in self.calibration_spins.items():
            value = float(profile_cal.get(key, fallback[key]))
            self.calibration[key] = value
            spin.setValue(value)

        self._populate_source_combo()
        self.set_mode(str(self.active_profile.get("default_mode", "both")))
        self.camera_devices = []
        self.selected_camera = None
        self.camera_combo.clear()
        self._clear_images(silent=True)
        self.results_ready = False
        self.tab_buttons["results"].setEnabled(False)
        self.setup_validated = False
        self.tab_buttons["inspection"].setEnabled(False)
        self._source_mode_changed()
        self._refresh_preflight()

    def set_mode(self, mode: str):
        if mode not in {"defect", "measurement", "both"}:
            return
        self.selected_mode = mode
        for mapping in (getattr(self, "setup_mode_buttons", {}), getattr(self, "inspection_mode_buttons", {})):
            for key, b in mapping.items():
                b.setChecked(key == mode)
        label = {"defect": "Defect", "measurement": "Measurement", "both": "Both"}[mode]
        self.selected_mode_label.setText(f"Selected mode: {label}")
        self.summary_mode.value_label.setText(label)
        self.setup_validated = False
        self.tab_buttons["inspection"].setEnabled(False)
        self._refresh_preflight()

    def _source_mode_changed(self):
        self.source_mode = str(self.source_combo.currentData() or "demo")
        descriptions = {
            "demo": "Use the five built-in captured images bundled with EYRES.",
            "upload": "Load previously captured images or an image folder on the Inspection page.",
            "live": "Use a Hikrobot MVS area camera for live preview, capture and inspection.",
        }
        self.source_help.setText(descriptions[self.source_mode])
        if hasattr(self, "camera_setup_card"):
            self.camera_setup_card.setVisible(self.source_mode == "live")
        self.setup_validated = False
        self.tab_buttons["inspection"].setEnabled(False)
        if self.source_mode == "live" and not self.camera_devices:
            QtCore.QTimer.singleShot(0, self._scan_live_cameras)
        self._refresh_preflight()

    def _scan_live_cameras(self):
        if self.camera_discovery_worker is not None and self.camera_discovery_worker.isRunning():
            return
        self.selected_camera = None
        self.camera_devices = []
        self.camera_combo.clear()
        self.camera_setup_status.setText("Scanning Hikrobot cameras...")
        self.scan_camera_btn.setEnabled(False)
        self.camera_discovery_worker = DemoCameraDiscoveryWorker(self)
        self.camera_discovery_worker.completed.connect(self._camera_scan_completed)
        self.camera_discovery_worker.failed.connect(self._camera_scan_failed)
        self.camera_discovery_worker.finished.connect(lambda: self.scan_camera_btn.setEnabled(True))
        self.camera_discovery_worker.start()

    def _camera_scan_completed(self, devices: list):
        self.camera_devices = list(devices or [])
        self.camera_combo.blockSignals(True)
        self.camera_combo.clear()
        for device in self.camera_devices:
            label = f"{getattr(device, 'model', 'Hikrobot Camera')} • {getattr(device, 'serial', '')}"
            self.camera_combo.addItem(label)
        self.camera_combo.blockSignals(False)
        if self.camera_devices:
            self.camera_combo.setCurrentIndex(0)
            self.selected_camera = self.camera_devices[0]
            self.camera_setup_status.setText(f"{len(self.camera_devices)} camera(s) found • Ready")
        else:
            self.selected_camera = None
            self.camera_setup_status.setText("No Hikrobot camera detected. Check MVS SDK, USB/GigE connection and camera access.")
        self.setup_validated = False
        self.tab_buttons["inspection"].setEnabled(False)
        self._refresh_preflight()

    def _camera_scan_failed(self, message: str):
        self.selected_camera = None
        self.camera_devices = []
        self.camera_combo.clear()
        self.camera_setup_status.setText(f"Camera scan failed: {message}")
        self.setup_validated = False
        self.tab_buttons["inspection"].setEnabled(False)
        self._refresh_preflight()

    def _camera_selection_changed(self, index: int):
        if 0 <= index < len(self.camera_devices):
            self.selected_camera = self.camera_devices[index]
            self.camera_setup_status.setText(
                f"Ready • {getattr(self.selected_camera, 'model', 'Camera')} • "
                f"{getattr(self.selected_camera, 'serial', '')}"
            )
        else:
            self.selected_camera = None
        self.setup_validated = False
        self.tab_buttons["inspection"].setEnabled(False)
        self._refresh_preflight()

    def _browse_measurement_model(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select measurement model",
            str(self.measurement_model_path.parent),
            "PyTorch model (*.pt)",
        )
        if path:
            self.measurement_model_path = Path(path)
            self.measurement_model_edit.setText(path)
            self.settings.setValue(f"demo/profiles/{self.active_profile_key}/measurement_model", path)
            self.setup_validated = False
            self._refresh_preflight()

    def _browse_defect_model(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select defect model",
            str(self.defect_model_path.parent),
            "PyTorch model (*.pt)",
        )
        if path:
            self.defect_model_path = Path(path)
            self.defect_model_edit.setText(path)
            self.settings.setValue(f"demo/profiles/{self.active_profile_key}/defect_model", path)
            self.setup_validated = False
            self._refresh_preflight()

    def _capture_setup_values(self):
        self.measurement_confidence = float(self.measure_conf_spin.value())
        self.defect_confidence = float(self.defect_conf_spin.value())
        for key, spin in self.calibration_spins.items():
            self.calibration[key] = float(spin.value())

    def _models_ready_for_mode(self) -> tuple[bool, str]:
        if not bool(self.active_profile.get("configured", False)):
            return False, f"Demo profile '{self.active_profile.get('display_name', self.active_profile_key)}' is not configured"
        if self.selected_mode in {"measurement", "both"} and not self.measurement_model_path.is_file():
            return False, f"Measurement model missing: {self.measurement_model_path}"
        if self.selected_mode in {"defect", "both"} and not self.defect_model_path.is_file():
            return False, f"Defect model missing: {self.defect_model_path}"
        return True, "Required model files found"

    def _refresh_preflight(self):
        self.source_mode = str(self.source_combo.currentData() or "demo") if hasattr(self, "source_combo") else self.source_mode
        models_ok, models_text = self._models_ready_for_mode()
        ultra_ok, ultra_text = ultralytics_preflight()
        camera_ok = self.source_mode != "live" or self.selected_camera is not None
        profile_ok = bool(self.active_profile.get("configured", False))
        ok = profile_ok and models_ok and ultra_ok and camera_ok

        if not profile_ok:
            self.preflight_label.setText("Demo profile is not configured")
            self.preflight_label.setToolTip(
                f"Configure '{self.active_profile.get('display_name', self.active_profile_key)}' "
                "in pages/demo/demo_profiles.py."
            )
        elif not models_ok:
            self.preflight_label.setText("Model missing • check Models section")
            self.preflight_label.setToolTip(models_text)
        elif not ultra_ok:
            self.preflight_label.setText("Model environment not ready • click Check")
            self.preflight_label.setToolTip(ultra_text)
        elif self.source_mode == "live" and not camera_ok:
            self.preflight_label.setText("Select a live camera")
            self.preflight_label.setToolTip("Scan and select one Hikrobot camera.")
        else:
            self.preflight_label.setText("Ready to continue")
            self.preflight_label.setToolTip("")

        self.continue_btn.setEnabled(ok)

        if hasattr(self, "model_status_detail"):
            if self.selected_mode in {"measurement", "both"}:
                measure_state = "Measurement ✓" if self.measurement_model_path.is_file() else "Measurement missing"
            else:
                measure_state = "Measurement —"

            if self.selected_mode in {"defect", "both"}:
                defect_state = "Defect ✓" if self.defect_model_path.is_file() else "Defect missing"
            else:
                defect_state = "Defect —"

            env_state = "Environment ✓" if ultra_ok else "Environment issue"
            camera_state = (
                "   •   Camera ✓"
                if self.source_mode == "live" and camera_ok
                else ("   •   Camera missing" if self.source_mode == "live" else "")
            )
            self.model_status_detail.setText(
                f"{measure_state}   •   {defect_state}   •   {env_state}{camera_state}"
            )
            detail_tooltip = []
            if not models_ok:
                detail_tooltip.append(models_text)
            if not ultra_ok:
                detail_tooltip.append(ultra_text)
            if self.source_mode == "live" and not camera_ok:
                detail_tooltip.append("No live camera selected.")
            self.model_status_detail.setToolTip("\n".join(detail_tooltip))

        return ok

    def _continue_to_inspection(self):
        self._capture_setup_values()
        if not self._refresh_preflight():
            return
        self.setup_validated = True
        self.tab_buttons["inspection"].setEnabled(True)
        self.results_ready = False
        self.tab_buttons["results"].setEnabled(False)
        self.batch_payloads = []
        self.last_payload = None
        self.result_index = -1

        if self.source_mode == "demo":
            self._load_builtin_demo_set(silent=True)
            self.input_source_name = "Built-in Demo Images"
        elif self.source_mode == "upload":
            self._clear_images(silent=True)
            self.input_source_name = "Uploaded Images"
        else:
            self._clear_images(silent=True)
            self.input_source_name = "Live Camera"
            self.live_last_frame = None

        mode_label = {"defect": "Defect", "measurement": "Measurement", "both": "Both"}[self.selected_mode]
        source_label = {
            "demo": "Built-in Demo Images",
            "upload": "Uploaded Images / Folder",
            "live": "Live Camera",
        }[self.source_mode]
        profile_label = str(self.active_profile.get("display_name", self.active_profile_key))
        self.setup_summary.setText(
            f"{profile_label}  •  {source_label}  •  {mode_label}\n"
            f"Measure {self.measurement_confidence:.2f}  •  Defect {self.defect_confidence:.2f}"
        )
        self._configure_inspection_controls()
        self.processing_status.setText("Ready to inspect")
        self._show_tab("inspection", force=True)
        self._update_action_state()
        if self.source_mode == "live":
            QtCore.QTimer.singleShot(120, self._start_live_camera)

    # ------------------------------------------------------------------
    # Input handling on Inspection page
    # ------------------------------------------------------------------
    def _configure_inspection_controls(self):
        demo = self.source_mode == "demo"
        upload = self.source_mode == "upload"
        live = self.source_mode == "live"
        self.load_builtin_btn.setVisible(demo)
        self.upload_image_btn.setVisible(upload)
        self.upload_folder_btn.setVisible(upload)
        self.live_placeholder.setVisible(live)
        self.start_live_btn.setVisible(live)
        self.stop_live_btn.setVisible(live)
        self.capture_live_btn.setVisible(live)
        self.live_inspect_btn.setVisible(live)
        self.stop_live_inspect_btn.setVisible(live)
        self.inspect_current_btn.setVisible(not live)
        self.inspect_all_btn.setVisible(not live)
        self.prev_btn.setVisible(not live)
        self.next_btn.setVisible(not live)
        if live:
            self.input_preview.clear_image("Starting live camera...")
            if self.selected_camera is not None:
                serial = getattr(self.selected_camera, "serial", "")
                model = getattr(self.selected_camera, "model", "Hikrobot Camera")
                self.image_counter_label.setText(serial or "Live Camera")
                self.selected_name_label.setText(f"Live Camera • {model}")
                self.live_placeholder.setText("Camera selected • Start Live to preview")
            else:
                self.image_counter_label.setText("Camera not selected")
                self.selected_name_label.setText("Return to Setup and scan cameras")
                self.live_placeholder.setText("No camera selected")
        else:
            self._stop_live_camera(wait=False)
        self._update_action_state()

    def _start_live_camera(self):
        if self.source_mode != "live" or self.selected_camera is None:
            return
        if self.live_worker is not None and self.live_worker.isRunning():
            return
        if self.inspection_worker is not None and self.inspection_worker.isRunning():
            return

        self.live_last_frame = None
        self.live_connected = False
        self.processing_status.setText("CONNECTING  •  Opening live camera...")
        self.progress_bar.setRange(0, 0)
        self.live_placeholder.setText("Connecting...")
        self.live_worker = DemoLiveCameraWorker(self.selected_camera, self)
        self.live_worker.connected.connect(self._live_camera_connected)
        self.live_worker.frame_ready.connect(self._live_frame_received)
        self.live_worker.failed.connect(self._live_camera_failed)
        self.live_worker.stopped.connect(self._live_camera_stopped)
        self.live_worker.finished.connect(self._update_action_state)
        self.live_worker.start()
        self._update_action_state()

    def _stop_live_camera(self, _checked=False, wait: bool = True):
        self._stop_live_inspection(wait=wait)
        worker = self.live_worker
        if worker is None:
            return
        if worker.isRunning():
            worker.stop()
            if wait:
                worker.wait(1600)
        self.live_connected = False
        self._update_action_state()

    def _live_camera_connected(self, label: str):
        self.live_connected = True
        self.live_placeholder.setText(f"LIVE • {label}")
        self.processing_status.setText("LIVE  •  Ready to capture")
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(1)
        self.progress_bar.setFormat("LIVE")
        self._update_action_state()

    def _live_frame_received(self, frame):
        if frame is None:
            return
        try:
            self.live_last_frame = np.array(frame, copy=True)
        except Exception:
            return

        ai_worker = self.live_inference_worker
        if ai_worker is not None and ai_worker.isRunning():
            # Keep only the newest pending frame. The raw camera stream must not
            # overwrite the annotated AI frame while Live Inspect is active.
            ai_worker.submit_frame(self.live_last_frame)
        else:
            self.input_preview.set_frame(self.live_last_frame)
        self._update_action_state()

    def _start_live_inspection(self):
        if self.source_mode != "live" or not self.setup_validated:
            return
        if self.live_worker is None or not self.live_worker.isRunning() or not self.live_connected:
            self.processing_status.setText("Start the live camera before Live Inspect.")
            return
        if self.live_last_frame is None:
            self.processing_status.setText("Waiting for the first live camera frame...")
            return
        if self.inspection_worker is not None and self.inspection_worker.isRunning():
            return
        if self.live_inference_worker is not None and self.live_inference_worker.isRunning():
            return

        ok, text = ultralytics_preflight()
        if not ok:
            self.processing_status.setText(text)
            return
        models_ok, models_text = self._models_ready_for_mode()
        if not models_ok:
            self.processing_status.setText(models_text)
            return

        self.live_ai_last_payload = None
        self.live_ai_fps = 0.0
        self.processing_status.setText("AI LIVE  •  Starting...")
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setFormat("AI LIVE")

        self.live_inference_worker = DemoLiveInferenceWorker(
            engine=self.engine,
            selected_mode=self.selected_mode,
            measurement_model=self.measurement_model_path,
            defect_model=self.defect_model_path,
            measurement_confidence=self.measurement_confidence,
            defect_confidence=self.defect_confidence,
            calibration=self.calibration,
            parent=self,
        )
        self.live_inference_worker.result_ready.connect(self._live_ai_result_ready)
        self.live_inference_worker.status.connect(self.processing_status.setText)
        self.live_inference_worker.failed.connect(self._live_ai_failed)
        self.live_inference_worker.stopped.connect(self._live_ai_stopped)
        self.live_inference_worker.finished.connect(self._update_action_state)
        self.live_inference_worker.start()
        self.live_inference_worker.submit_frame(self.live_last_frame)
        self._update_action_state()

    def _stop_live_inspection(self, _checked=False, wait: bool = True):
        worker = self.live_inference_worker
        if worker is None:
            return
        if worker.isRunning():
            worker.stop()
            if wait:
                worker.wait(2200)
        self.live_ai_fps = 0.0
        if self.source_mode == "live" and self.live_last_frame is not None:
            self.input_preview.set_frame(self.live_last_frame)
        self._update_action_state()

    def _live_ai_result_ready(self, frame, payload, fps: float):
        if frame is None:
            return
        self.live_ai_last_payload = dict(payload or {})
        self.live_ai_fps = float(fps or 0.0)
        self.input_preview.set_frame(frame)

        measurements = len(self.live_ai_last_payload.get("measurements") or [])
        defects = len(self.live_ai_last_payload.get("defects") or [])
        mode = self.selected_mode
        if mode == "defect":
            detail = f"{defects} defect(s)"
        elif mode == "measurement":
            detail = f"{measurements} measurement(s)"
        else:
            detail = f"{defects} defect(s) • {measurements} measurement(s)"

        self.processing_status.setText(f"AI LIVE  •  {detail}  •  {self.live_ai_fps:.1f} FPS")
        self.live_placeholder.setText(f"CAMERA LIVE • AI LIVE • {self.live_ai_fps:.1f} FPS")
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(1)
        self.progress_bar.setFormat("AI LIVE")
        self._update_action_state()

    def _live_ai_failed(self, message: str):
        self.processing_status.setText(f"AI LIVE ERROR  •  {message}")
        self.live_placeholder.setText("Camera live • AI stopped")
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self.toast_requested.emit("Live inspection stopped", message)
        self._update_action_state()

    def _live_ai_stopped(self):
        self.live_ai_fps = 0.0
        if self.source_mode == "live" and self.live_connected:
            self.live_placeholder.setText("CAMERA LIVE • AI stopped")
            self.processing_status.setText("LIVE  •  Ready to capture or start Live Inspect")
            self.progress_bar.setRange(0, 1)
            self.progress_bar.setValue(1)
            self.progress_bar.setFormat("LIVE")
        self._update_action_state()

    def _live_camera_failed(self, message: str):
        import logging
        logging.getLogger(__name__).error("Demo camera fault: %s", message)
        self.live_connected = False
        self._stop_live_inspection(wait=False)
        self.live_last_frame = None
        self.input_preview.clear_image("Live camera unavailable")
        self.live_placeholder.setText(f"Camera error: {message}")
        self.processing_status.setText("CAMERA ERROR")
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self._update_action_state()

    def _live_camera_stopped(self):
        self.live_connected = False
        if self.source_mode == "live" and not (
            self.inspection_worker is not None and self.inspection_worker.isRunning()
        ):
            self.live_placeholder.setText("Camera stopped")
            self.processing_status.setText("Camera stopped • Start Live to resume")
            self.progress_bar.setRange(0, 1)
            self.progress_bar.setValue(0)
        self._update_action_state()

    def _capture_live_and_inspect(self):
        if self.source_mode != "live":
            return
        self._stop_live_inspection(wait=True)
        if self.live_last_frame is None:
            self.processing_status.setText("No live frame available yet.")
            return
        frame = np.array(self.live_last_frame, copy=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        source_dir = self.demo_root / "live_captures"
        source_dir.mkdir(parents=True, exist_ok=True)
        source_path = source_dir / f"live_{stamp}.jpg"
        if not cv2.imwrite(str(source_path), frame):
            self.processing_status.setText("Could not save live capture.")
            return

        self.input_preview.set_frame(frame)
        self.selected_name_label.setText(f"Captured • {source_path.name}")
        self.image_counter_label.setText("Captured frame")
        self._stop_live_camera(wait=True)
        self.input_source_name = "Live Camera"
        self._start_inspection([source_path])

    def _back_to_setup(self):
        self._stop_live_camera(wait=False)
        self._show_tab("setup", force=True)

    def _load_builtin_demo_set(self, silent: bool = False):
        paths = []
        if self.builtin_sample_dir.is_dir():
            paths = sorted(
                p for p in self.builtin_sample_dir.iterdir()
                if p.is_file() and p.suffix.lower() in self.IMAGE_EXTENSIONS
            )
        if not paths:
            if not silent:
                QMessageBox.warning(self, "Demo Inspection", f"Built-in demo images are missing:\n{self.builtin_sample_dir}")
            return
        self.input_source_name = "Built-in Demo Images"
        self._set_image_paths(paths)
        self.inspect_all_btn.setText(f"Inspect All {len(paths)} Demo Images")
        if not silent:
            self.toast_requested.emit("Demo images loaded", f"{len(paths)} built-in images are ready.")

    def _upload_images(self):
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Select inspection image(s)",
            str(Path.home()),
            "Images (*.png *.jpg *.jpeg *.bmp *.tif *.tiff)",
        )
        if files:
            self.input_source_name = "Uploaded Images"
            self._set_image_paths([Path(p) for p in files])
            self.inspect_all_btn.setText("Inspect All Loaded Images")

    def _upload_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Select folder containing inspection images", str(Path.home()))
        if not folder:
            return
        base = Path(folder)
        paths = sorted(
            p for p in base.rglob("*")
            if p.is_file() and p.suffix.lower() in self.IMAGE_EXTENSIONS
        )
        if not paths:
            QMessageBox.information(self, "Demo Inspection", "No supported image files were found in that folder.")
            return
        self.input_source_name = "Uploaded Folder"
        self._set_image_paths(paths)
        self.inspect_all_btn.setText("Inspect All Loaded Images")

    def _set_image_paths(self, paths: list[Path]):
        unique: list[Path] = []
        seen: set[str] = set()
        for path in paths:
            if not path.is_file():
                continue
            try:
                key = str(path.resolve()).lower()
            except Exception:
                key = str(path).lower()
            if key in seen:
                continue
            seen.add(key)
            unique.append(path)
        self.image_paths = unique
        self.current_image_index = 0 if unique else -1
        self.progress_bar.setRange(0, max(1, len(unique)))
        self.progress_bar.setValue(0)
        self._show_current_input()
        self._update_action_state()

    def _clear_images(self, silent: bool = False):
        if self.inspection_worker is not None and self.inspection_worker.isRunning():
            return
        self.image_paths = []
        self.current_image_index = -1
        self.input_preview.clear_image("Load or select an inspection image")
        self.selected_name_label.setText("No image selected")
        self.image_counter_label.setText("0 images loaded")
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        if not silent:
            self.processing_status.setText("No images loaded.")
        self._update_action_state()

    def _show_current_input(self):
        count = len(self.image_paths)
        if not count or self.current_image_index < 0:
            self.input_preview.clear_image("Load or select an inspection image")
            self.selected_name_label.setText("No image selected")
            self.image_counter_label.setText("0 images loaded")
            return
        self.current_image_index = max(0, min(self.current_image_index, count - 1))
        path = self.image_paths[self.current_image_index]
        self.input_preview.set_image(path)
        self.selected_name_label.setText(f"{self.input_source_name} • {path.name}")
        self.image_counter_label.setText(f"{self.current_image_index + 1} / {count} images")
        self.prev_btn.setEnabled(self.current_image_index > 0)
        self.next_btn.setEnabled(self.current_image_index < count - 1)

    def _previous_image(self):
        if self.current_image_index > 0:
            self.current_image_index -= 1
            self._show_current_input()

    def _next_image(self):
        if self.current_image_index + 1 < len(self.image_paths):
            self.current_image_index += 1
            self._show_current_input()

    # ------------------------------------------------------------------
    # Inference: always stays on Inspection until complete.
    # ------------------------------------------------------------------
    def _next_output_number(self) -> int:
        maximum = 0
        for folder in (self.capture_dir, self.output_root / "measure", self.output_root / "defect"):
            if not folder.is_dir():
                continue
            for path in folder.iterdir():
                stem = path.stem.split("_")[0]
                if stem.isdigit():
                    maximum = max(maximum, int(stem))
        return maximum + 1

    def _inspect_current(self):
        if self.image_paths and self.current_image_index >= 0:
            self._start_inspection([self.image_paths[self.current_image_index]])

    def _inspect_all(self):
        if self.image_paths:
            self._start_inspection(list(self.image_paths))

    def _start_inspection(self, paths: list[Path]):
        if self.inspection_worker is not None and self.inspection_worker.isRunning():
            return
        if not self.setup_validated:
            self.processing_status.setText("Return to Inspection Setup and validate configuration first.")
            return
        ok, text = ultralytics_preflight()
        if not ok:
            self.processing_status.setText(
                text + f"\nRun: python -m pip install --upgrade ultralytics=={REQUIRED_ULTRALYTICS_VERSION}"
            )
            return
        models_ok, models_text = self._models_ready_for_mode()
        if not models_ok:
            self.processing_status.setText(models_text)
            return
        if not paths:
            self.processing_status.setText("No images selected for inspection.")
            return

        self.results_ready = False
        self.tab_buttons["results"].setEnabled(False)
        self.batch_payloads = []
        self.last_payload = None
        self.result_index = -1
        self.progress_bar.setRange(0, 0)
        self.processing_status.setText(f"RUNNING  •  Preparing {len(paths)} image(s)...")
        self._show_tab("inspection", force=True)

        self.inspection_worker = DemoInspectionWorker(
            engine=self.engine,
            image_paths=paths,
            first_output_number=self._next_output_number(),
            selected_mode=self.selected_mode,
            measurement_model=self.measurement_model_path,
            defect_model=self.defect_model_path,
            output_root=self.output_root,
            measurement_confidence=self.measurement_confidence,
            defect_confidence=self.defect_confidence,
            calibration=self.calibration,
            parent=self,
        )
        self.inspection_worker.item_started.connect(self._inspection_item_started)
        self.inspection_worker.item_completed.connect(self._inspection_item_completed)
        self.inspection_worker.progress.connect(self._inspection_progress)
        self.inspection_worker.failed.connect(self._inspection_failed)
        self.inspection_worker.batch_completed.connect(self._inspection_batch_completed)
        self.inspection_worker.finished.connect(self._inspection_worker_finished)
        self._update_action_state()
        self.inspection_worker.start()

    def _inspection_item_started(self, index: int, total: int, name: str):
        self.processing_status.setText(f"RUNNING  •  {index}/{total}  •  {name}")
        self.progress_bar.setRange(0, 0)

    def _inspection_progress(self, done: int, total: int):
        self.progress_bar.setRange(0, max(1, total))
        self.progress_bar.setValue(done)
        self.progress_bar.setFormat(f"{done} / {total}")

    def _inspection_item_completed(self, payload: dict):
        self.batch_payloads.append(dict(payload or {}))
        self.last_payload = dict(payload or {})

    def _inspection_batch_completed(self, payloads: list):
        if not payloads:
            return
        self.batch_payloads = [dict(x or {}) for x in payloads]
        self.last_payload = self.batch_payloads[-1]
        self.result_index = 0
        self.results_ready = True
        self.tab_buttons["results"].setEnabled(True)
        total = len(self.batch_payloads)
        self.processing_status.setText(f"COMPLETE  •  {total}/{total} image(s)")
        self.progress_bar.setRange(0, max(1, total))
        self.progress_bar.setValue(total)
        self.summary_status.value_label.setText("Complete")
        self.summary_source.value_label.setText(self.input_source_name)
        self._display_result_index(0)
        self.toast_requested.emit("Demo inspection complete", f"{total} image(s) processed successfully.")
        self._show_tab("results", force=True)

    def _inspection_failed(self, message: str):
        # Stay on the Inspection page; do not open Results on failure.
        friendly = message
        if "Segment26" in message:
            friendly = (
                "The supplied measurement model requires Ultralytics Segment26, but the installed Ultralytics build is too old.\n\n"
                f"Fix command:\npython -m pip install --upgrade ultralytics=={REQUIRED_ULTRALYTICS_VERSION}"
            )
        self.results_ready = False
        self.tab_buttons["results"].setEnabled(False)
        self.processing_status.setText("FAILED  •  Check setup/model compatibility")
        self.toast_requested.emit("Demo inspection failed", friendly)
        self._update_action_state()

    def _inspection_worker_finished(self):
        self._update_action_state()

    # ------------------------------------------------------------------
    # Results display
    # ------------------------------------------------------------------
    def _display_result_index(self, index: int):
        if not self.batch_payloads:
            return
        self.result_index = max(0, min(index, len(self.batch_payloads) - 1))
        payload = self.batch_payloads[self.result_index]
        self._display_payload(payload)
        self.summary_counter.value_label.setText(f"{self.result_index + 1} / {len(self.batch_payloads)}")
        self.result_prev_btn.setEnabled(self.result_index > 0)
        self.result_next_btn.setEnabled(self.result_index + 1 < len(self.batch_payloads))

    def _previous_result(self):
        self._display_result_index(self.result_index - 1)

    def _next_result(self):
        self._display_result_index(self.result_index + 1)

    def _display_payload(self, payload: dict):
        mode = str(payload.get("mode") or self.selected_mode)
        mode_label = {"defect": "Defect", "measurement": "Measurement", "both": "Both"}.get(mode, mode.title())
        self.summary_mode.value_label.setText(mode_label)
        self.summary_status.value_label.setText("Complete")
        self.summary_source.value_label.setText(self.input_source_name)

        measure_path = str(payload.get("measure_path") or "")
        defect_path = str(payload.get("defect_path") or "")
        measurements = list(payload.get("measurements") or [])
        defects = list(payload.get("defects") or [])

        if measure_path:
            self.measure_card.show()
            self.measure_card.image.set_image(measure_path)
            self.measure_card.status_badge.setText("Generated")
            self.measure_card.details.setText(
                "   •   ".join(
                    f"{item.get('name', 'Measurement')} {float(item.get('value_mm', 0.0)):.2f} mm"
                    for item in measurements
                ) if measurements else "No measurement detected"
            )
        else:
            self.measure_card.setVisible(mode != "defect")
            self.measure_card.image.clear_image("Measurement not selected")
            self.measure_card.status_badge.setText("Not selected")
            self.measure_card.details.setText("Measurement mode was not selected.")

        if defect_path:
            self.defect_card.show()
            self.defect_card.image.set_image(defect_path)
            self.defect_card.status_badge.setText(f"{len(defects)} detection(s)")
            self.defect_card.details.setText(
                "   •   ".join(
                    f"{item.get('class_name', 'Defect')}  {float(item.get('confidence', 0.0)):.2f}"
                    for item in defects[:6]
                ) if defects else "No defect detected"
            )
        else:
            self.defect_card.setVisible(mode != "measurement")
            self.defect_card.image.clear_image("Defect detection not selected")
            self.defect_card.status_badge.setText("Not selected")
            self.defect_card.details.setText("Defect mode was not selected.")

        source = Path(str(payload.get("source_path") or payload.get("captured_path") or "")).name
        self.output_path_label.setText(f"{source}  •  Click output image to zoom")

    def _open_output_folder(self):
        self.output_root.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(self.output_root)))

    def _update_action_state(self):
        busy = self.inspection_worker is not None and self.inspection_worker.isRunning()
        live_running = self.live_worker is not None and self.live_worker.isRunning()
        live_ai_running = self.live_inference_worker is not None and self.live_inference_worker.isRunning()
        has_images = bool(self.image_paths)
        can_inspect = self.setup_validated and self.source_mode != "live" and has_images and not busy
        if hasattr(self, "inspect_current_btn"):
            self.inspect_current_btn.setEnabled(can_inspect)
            self.inspect_all_btn.setEnabled(can_inspect)
            self.prev_btn.setEnabled(has_images and self.current_image_index > 0 and not busy)
            self.next_btn.setEnabled(has_images and self.current_image_index + 1 < len(self.image_paths) and not busy)
            self.load_builtin_btn.setEnabled(not busy and not live_running and not live_ai_running)
            self.upload_image_btn.setEnabled(not busy and not live_running and not live_ai_running)
            self.upload_folder_btn.setEnabled(not busy and not live_running and not live_ai_running)
            self.start_live_btn.setEnabled(
                self.setup_validated and self.source_mode == "live" and self.selected_camera is not None
                and not live_running and not live_ai_running and not busy
            )
            self.stop_live_btn.setEnabled(self.source_mode == "live" and live_running)
            self.capture_live_btn.setEnabled(
                self.setup_validated and self.source_mode == "live" and live_running
                and self.live_last_frame is not None and not live_ai_running and not busy
            )
            self.live_inspect_btn.setEnabled(
                self.setup_validated and self.source_mode == "live" and live_running
                and self.live_connected and self.live_last_frame is not None
                and not live_ai_running and not busy
            )
            self.stop_live_inspect_btn.setEnabled(
                self.source_mode == "live" and live_ai_running
            )
        if hasattr(self, "continue_btn"):
            self._refresh_preflight_safe()

    def _refresh_preflight_safe(self):
        # Avoid recursive action-state updates; only recompute button state.
        models_ok, _ = self._models_ready_for_mode()
        ultra_ok, _ = ultralytics_preflight()
        camera_ok = self.source_mode != "live" or self.selected_camera is not None
        self.continue_btn.setEnabled(models_ok and ultra_ok and camera_ok)

    # ------------------------------------------------------------------
    # Shell lifecycle
    # ------------------------------------------------------------------
    def refresh_context(self):
        self._refresh_preflight()
        if self._active_tab == "inspection":
            self._show_current_input()
        self._update_action_state()

    def deactivate(self):
        # Release live AI and camera whenever the operator leaves the Demo page.
        self._stop_live_inspection(wait=False)
        self._stop_live_camera(wait=False)

    def shutdown(self):
        try:
            self._stop_live_inspection(wait=True)
        except Exception:
            pass
        try:
            self._stop_live_camera(wait=True)
        except Exception:
            pass
        try:
            if self.camera_discovery_worker is not None and self.camera_discovery_worker.isRunning():
                self.camera_discovery_worker.requestInterruption()
                self.camera_discovery_worker.wait(800)
        except Exception:
            pass
        try:
            if self.inspection_worker is not None and self.inspection_worker.isRunning():
                self.inspection_worker.requestInterruption()
                self.inspection_worker.wait(1800)
        except Exception:
            pass

