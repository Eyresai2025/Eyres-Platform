# EYRES Lifelong Inspection Demo integration

This page is a PyQt6 port of the supplied `life_long` standalone demo.

## Sidebar

A new **Demo** page is added to the EYRES Qt6 sidebar after **PLC Live**.
The page reuses the existing `live` RBAC permission, so every role that can use
Live can open the Demo page.

## Required model files

Copy the two lifelong YOLO weights into:

```text
pages/demo/models/LL_MM.pt
pages/demo/models/LL_defect.pt
```

The supplied `life_long.zip` in this conversation was truncated at the end:
`lifelong_vid.mp4` and the source code were recoverable, but the model payload was
not complete and `LL_MM.pt` was not present in the recoverable portion.  The
integration therefore does not bundle model weights.

You can also choose model files from the **Inspection Mode** tab at runtime.
The selected paths are saved with `QSettings`.

Optional environment overrides:

```env
EYRES_DEMO_MEASUREMENT_MODEL=D:\models\LL_MM.pt
EYRES_DEMO_DEFECT_MODEL=D:\models\LL_defect.pt
EYRES_DEMO_VIDEO=D:\videos\lifelong_vid.mp4
```

## Input source

The page supports:

1. **Demo Video** - bundled `assets/lifelong_vid.mp4`, loops continuously.
2. **Hikrobot MVS** - uses the existing EYRES `hik_capture.py` / MVS installation.
3. **EYRES simulation** - if `EYRES_CAMERA_SIMULATION=1`, the Hikrobot source uses
   virtual frames instead of physical hardware.

## Outputs

Outputs are written below the configured EYRES runtime data directory:

```text
<EYRES_DATA_DIR>/lifelong_demo/output/captured
<EYRES_DATA_DIR>/lifelong_demo/output/measure
<EYRES_DATA_DIR>/lifelong_demo/output/defect
```

Naming is retained from the standalone demo:

```text
1_C.jpg
1_M.jpg
1_D.jpg
```

## Inference preserved from life_long

Measurement constants:

```text
MM_C2_DIA = 0.14
MM_C1_C2  = 0.13
MM_C1_C5  = 0.12
MM_C2_C5  = 0.11
MM_WORST  = 0.11
MM_SIDE   = 0.068
```

Measurement confidence remains `0.25`.  Defect confidence remains `0.10` from
`live.py`.

The Results page reports actual generated measurements/detections.  It does not
invent PASS/FAIL tolerances because no measurement acceptance limits were defined
in the supplied lifelong source.
