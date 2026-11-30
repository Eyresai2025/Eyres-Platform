"""Lazy page exports: the supported Qt6 launcher does not import legacy Qt widgets."""
from importlib import import_module

__all__ = ["DashboardPage", "DashboardPageQt6"]


def __getattr__(name):
    if name == "DashboardPage":
        return getattr(import_module(".page", __name__), name)
    if name == "DashboardPageQt6":
        return getattr(import_module(".page_qt6", __name__), name)
    raise AttributeError(name)
