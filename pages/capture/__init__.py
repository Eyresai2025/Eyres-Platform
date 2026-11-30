"""Lazy page exports: the supported Qt6 launcher does not import legacy Qt widgets."""
from importlib import import_module

__all__ = ["CameraWidget", "CapturePageQt6"]


def __getattr__(name):
    if name == "CameraWidget":
        return getattr(import_module(".page", __name__), name)
    if name == "CapturePageQt6":
        return getattr(import_module(".page_qt6", __name__), name)
    raise AttributeError(name)
