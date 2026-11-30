"""Multi-brand camera adapters for the EYRES Qt6 capture runtime."""
from .base import CameraDevice, CameraSettings
from .registry import adapter_infos, get_adapter
from importlib import import_module

__all__ = [
    "CameraDevice", "CameraSettings", "adapter_infos", "get_adapter",
    "DiscoveryWorker", "SettingsWorker", "PreviewWorker", "CaptureSessionWorker",
]


def __getattr__(name):
    if name in {"CaptureSessionWorker", "DiscoveryWorker", "PreviewWorker", "SettingsWorker"}:
        return getattr(import_module(".workers", __name__), name)
    raise AttributeError(name)
