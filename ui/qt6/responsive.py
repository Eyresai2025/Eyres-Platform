"""Shared page viewport: native layout first, scrolling when minimums do not fit."""
from PyQt6 import QtCore, QtWidgets


class PageViewport(QtWidgets.QScrollArea):
    """Keep large feature pages from inflating the main window minimum size.

    QScrollArea respects child layout minimums while resizing flexible pages to
    the viewport. Nested image views, tables and existing scroll areas retain
    their own normal event handling.
    """

    def __init__(self, page, parent=None):
        super().__init__(parent)
        self.setObjectName('ResponsivePageViewport')
        self.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignTop)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Expanding)
        self.setWidget(page)
        self.setStyleSheet('QScrollArea#ResponsivePageViewport { background: transparent; border: 0; }')
        self.viewport().setAutoFillBackground(False)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        page = self.widget()
        adapt = getattr(page, "set_viewport_size", None)
        if callable(adapt):
            adapt(self.viewport().size())

    def minimumSizeHint(self):
        return QtCore.QSize(0, 0)

    def sizeHint(self):
        return QtCore.QSize(900, 560)


def compact_shell(width, height):
    """Qt dimensions are logical pixels, not physical monitor pixels."""
    return width < 1360 or height < 760
