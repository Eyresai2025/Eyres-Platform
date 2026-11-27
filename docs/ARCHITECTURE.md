# EYRES project organization

Supported launcher: `python Main_GUI.py`. The shell uses lazy page loading. Keep
legacy root modules and `ocr_engine/` until a separate migration validates all
imports, scripts, external integrations and deployment configurations.

| Folder | Responsibility |
| --- | --- |
| `app_core/` | Configuration, audit, RBAC and platform services |
| `pages/` | Feature UI and page-specific controllers |
| `ui/qt6/`, `ui/theme/`, `ui/assets/` | Shared shell, viewport, components, visual assets |
| `services/` | Reusable OCR and capture backend implementation |
| `Media/` | Existing demo data and application media |
| `ocr_engine/` | Legacy OCR compatibility implementation; not the active shell OCR |
| `dashboard_models/` | Existing dashboard helpers |
| `deployment/` | Dependency profiles and Windows installation/verification scripts |
| `tools/` | Maintenance utilities, including dry-run cleanup |
| `tests/` | Automated tests |
| `docs/` | Documentation |
| `reports/` | Existing dependency reports |
| `captures/` | Included simulation data, intentionally retained |

Operational data belongs outside the source tree (configured by
`EYRES_DATA_DIR`, normally `C:\EyresAI_Data` in the example configuration).
Keep real credentials in local `.env` files. Virtual environments are local;
`.ocr_gpu_venv` and `.ocr_venv` must remain separate from the main PyTorch environment.
The active OCR model is in `services/ocr/engine/models/` and is copied to a
verified shared model directory. Do not remove it to save space.

## UI rules

Use native Qt layouts and stretch factors. Avoid hard minimums for whole
windows; image views may have meaningful minimum sizes. The shell hosts each
page in a resizable `PageViewport` so wide or tall forms remain scrollable.
Pages may implement `set_viewport_size(QSize)` for custom reflow (OCR does).
Existing nested scroll areas remain intact. Do not globally shrink fonts or
apply fixed pixel scaling; Qt works in logical pixels under Windows DPI scaling.
The compact shell engages below 1360 logical width or 760 logical height and
reduces margins and header height. The OCR page stacks its inspector below the
preview at viewport widths below 900 logical pixels.
