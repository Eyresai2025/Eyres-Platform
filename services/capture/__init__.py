"""Camera acquisition services; legacy worker exports are loaded on demand."""
from importlib import import_module

__all__ = ["CaptureWorker", "HikCaptureWorker"]


def __getattr__(name):
    if name in __all__:
        return getattr(import_module(".backend", __name__), name)
    raise AttributeError(name)
