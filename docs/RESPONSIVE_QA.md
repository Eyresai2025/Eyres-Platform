# Cleanup and responsive UI update

## Installation on the existing project (recommended)

Close EYRES. Back up the project source. Extract the responsive patch into the
existing project root (e.g. `D:\Eyres`) and overwrite matching files. The patch
assumes all earlier OCR UI, GPU and logout patches have already been applied.
Do not copy or recreate the main or OCR virtual environments.

From CMD, with the main environment activated:

```cmd
cd /d D:\Eyres
python tools\clean_project.py
python tools\clean_project.py --apply
python -m unittest discover -s tests -p test_clean_project.py -v
python -m unittest discover -s tests -p test_responsive_viewport.py -v
python Main_GUI.py
```

The first cleanup command previews candidates. The second moves them to a
sibling `Eyres_cleanup_backup_...` directory, preserving relative paths.
Restore by copying files back. Close EYRES before applying the cleanup. The
script avoids virtual environments, models (except the verified redundant
`.tmp` copy), captured data, media and secrets. It intentionally does not
remove legacy source, demo assets or user data. It does not delete backups.

## Full archive alternative

Extract the full clean archive to a new directory, not over the live project.
It includes the supplied snapshot with the three earlier OCR patches and the
responsive changes applied. Use your existing main Python environment and
configure OCR runtime paths for the new root or install the isolated runtimes
there. The original database and operational data are not part of this archive.

## What was audited

Original snapshot: 150 `.pyc` files, a stale shell backup, a pytest cache and
three identical CRAFT weight copies (83,152,330 bytes each). Only the `.tmp`
copy is considered removable because it is not referenced by the active OCR
model store and its SHA-256 matches the active checkpoint. The legacy `.pth`
copy remains because the legacy OCR implementation uses its own model folder.
The two demo asset trees and simulation captures remain untouched. Root legacy
scripts remain until deployment and import dependencies are validated.

## Resolution acceptance matrix (physical pixels)

Run on Windows, ideally using actual displays and scaling settings. Logical
workspace size is smaller than physical resolution at 125% or 150% scaling;
window chrome and taskbar further reduce it. These are test targets, not passed
results. Min main window: 740 x 440 logical pixels.

| Resolution | Windows scale | Required check |
| --- | --- | --- |
| 1024 x 600 | 100% | Scroll fallback, login and navigation |
| 1280 x 720 | 100% | Compact header/sidebar, all controls reachable |
| 1366 x 768 | 100%, 125%, 150% | Laptop layouts and OCR reflow |
| 1600 x 900 | 100%, 125% | Resize and navigation |
| 1920 x 1080 | 100%, 125%, 150% | Full workspace and high DPI |
| 2560 x 1440 | 100%, 125%, 150% | Expanded workspace |
| 3840 x 2160 | 150%, 200% | Large high-DPI display |

For every resolution verify login and recovery, navigate each page, collapse
and expand sidebar, maximize/restore, drag between differently scaled screens,
check keyboard focus, scroll to all controls, and open relevant dialogs.
Use authorized test accounts and safe offline fixtures; do not trigger live
production equipment just to test geometry.

| Page | Specific acceptance checks |
| --- | --- |
| Dashboard | Cards, navigation, charts |
| Machines | Cards, filters, add/edit dialog |
| Projects | Cards, filters, add/edit dialog |
| Image Capturing | Camera controls, preview, log, gallery |
| Annotation | Canvas, tool rail, inspector, thumbnails |
| Augmentation | Transformation controls, previews and logs |
| Training | Configuration, model selection, training log |
| Live | Camera previews, summary, anomaly controls |
| OCR | Metric grid, stacked/side-by-side splitter, ROI coordinates, results, settings, activity, export |
| Measurement | Image canvas, splitter, controls and detail panel |
| PLC Live | Connection controls, tag list, monitoring controls |
| Demo Inspection | Source setup, model controls, results |
| User Management | Filters, table, account dialogs |
| System Maintenance | Sections, backup/restore controls |
| Diagnostics | Filters, logs, export, support reports |

Existing fixed-size controls may need individual reflow. The shared scroll
fallback prevents page minimums from expanding the window, but it does not
redesign every dense workflow or make every modal dialog fit. Report any page
or dialog where controls remain inaccessible. Test actual hardware separately.

## Validation status

Source syntax checked; cleanup preservation test passed; prior OCR isolation
suite passed (real CPU CRAFT with mocked recognition, GPU failure simulation,
model reuse and export). Qt rendering tests are included but were skipped
because PyQt6 is unavailable in the build environment. All Windows GUI,
resolution and hardware checks remain pending.
