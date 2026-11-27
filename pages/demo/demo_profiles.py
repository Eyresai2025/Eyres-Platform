"""Demo inspection profile registry.

Add or edit demo applications here. The Demo page reads this registry and
automatically loads models, defaults, source modes, calibration and samples.
Paths may be absolute or relative to the EYRES project root.
"""
from __future__ import annotations

DEFAULT_DEMO_PROFILE_KEY = "lifelong"

_DEMO_CALIBRATION = {
    "c2_diameter": 0.140,
    "c1_c2": 0.130,
    "c1_c5": 0.120,
    "c2_c5": 0.110,
    "worst": 0.110,
    "side": 0.068,
}

DEMO_PROFILES = {
    "lifelong": {
        "display_name": "Lifelong Inspection",
        "configured": True,
        "measurement_model": "Media/demo_inspection/models/LL_MM.pt",
        "defect_model": "Media/demo_inspection/models/LL_defect.pt",
        "sample_dir": "Media/demo_inspection/samples/captured",
        "source_modes": ["demo", "upload", "live"],
        "default_source": "demo",
        "default_mode": "both",
        "measurement_confidence": 0.25,
        "defect_confidence": 0.10,
        "calibration": dict(_DEMO_CALIBRATION),
    },
    "demo_2": {
        "display_name": "Demo 2",
        "configured": False,
        "measurement_model": "",
        "defect_model": "",
        "sample_dir": "",
        "source_modes": ["demo", "upload", "live"],
        "default_source": "demo",
        "default_mode": "both",
        "measurement_confidence": 0.25,
        "defect_confidence": 0.10,
        "calibration": dict(_DEMO_CALIBRATION),
    },
    "demo_3": {
        "display_name": "Demo 3",
        "configured": False,
        "measurement_model": "",
        "defect_model": "",
        "sample_dir": "",
        "source_modes": ["demo", "upload", "live"],
        "default_source": "demo",
        "default_mode": "both",
        "measurement_confidence": 0.25,
        "defect_confidence": 0.10,
        "calibration": dict(_DEMO_CALIBRATION),
    },
    "demo_4": {
        "display_name": "Demo 4",
        "configured": False,
        "measurement_model": "",
        "defect_model": "",
        "sample_dir": "",
        "source_modes": ["demo", "upload", "live"],
        "default_source": "demo",
        "default_mode": "both",
        "measurement_confidence": 0.25,
        "defect_confidence": 0.10,
        "calibration": dict(_DEMO_CALIBRATION),
    },
}
