# EYRES AI Inspection Platform — Regression stabilization

**Baseline:** user-provided `EYRES_Latest_Phase3.zip`, exported from commit `ec31506` as reported in the preceding terminal output. The archive itself is not a Git repository. This is a test-contract stabilization patch, not Phase 4.

## Executive result

The 22 failures reported on Windows are attributable to assertions targeting obsolete implementation details. The active native Qt6 source was inspected before adapting these contracts. The delivered patch changes 15 existing test modules, adds one test helper, and adds this report. No production source or configuration file has been changed. Critical Phase 1, Phase 2 and Phase 3 tests continue to pass. Real Qt, MongoDB, hardware and OAuth behavior are not certified by isolated source-level testing.

## Evidence and decisions

| Area | Old expectation | Verified current implementation / replacement |
|---|---|---|
| Page registration | Hard-coded `_add_page("key", ...)` | `PAGE_SPECS` and `PAGE_LOADERS`; `_ensure_page` imports concrete class, passes user, connects signals, registers and caches widget. AST plus isolated actual method execution checks each mapping and permission. |
| Startup | Direct imports of legacy auth/dashboard/capture | `Main_GUI.py` imports native login; session validation precedes lazy shell import. Dashboard and capture resolve through current registry. |
| Augmentation | Legacy launcher index-based theme restoration | Native page owns its stylesheet and shell refreshes its context; retain legacy widget-specific assertions. |
| Shell | Legacy page adaptation; fixed 42px brand / 248px max | `PageViewport`, stack selection and fade; current compact/expanded widths 78/244 and aspect-ratio-preserving logo scaling. |
| Live button | Old variable and tint helper | Actual primary icon refresh calls `_tint` with white; test both active and inactive icon paths, plus normal/hover/pressed text colors. |
| Training | Legacy training tool geometry, step indicators and old labels | Native rail, light workspace, selectable card layout, four modes, actual next/back and dataset validation, Detectron configuration routing, review/start signal connections. |
| Demo | Old Lifelong title/class, fixed filenames in page, video-only workflow | `Demo Inspection`, profile registry, portable path resolution, existing calibration and confidence values, explicit source selection, guarded camera start, shutdown through shell lifecycle. |

Training's fifth, previously passing legacy assertion was also migrated to the active Qt6 code so the suite tests one coherent workflow. Two obsolete demo checks that previously passed on Windows were redirected: the retired asset directory check now verifies active profile assets; the retired bundled-video requirement is replaced by the active live camera entry guard. Existing active demo asset and model compatibility tests remain intact. No failed tests were marked skip, xfail, or removed. The test count stays 216 on a fully provisioned system.

## Regression evidence

| Run | Passed | Failed | Skipped | Notes |
|---|---:|---:|---:|---|
| User Windows baseline | 194 | 22 | 0 | 216 collected; seven subtests passed |
| Untouched archive, Linux | 184 | 26 | 5 | Backup module excluded because BSON unavailable |
| Updated archive, Linux | 207 | 3 | 5 | Same exclusion; all 22 user-reported failures absent |
| Updated targeted suite, Linux | 57 | 0 | 0 | Seven subtests passed |

Environment: Python 3.13.5, pytest 9.0.2, Linux. PyQt6 and PyMongo/BSON unavailable. The unrestricted full run stopped during collection of `tests/test_backup_contract.py` due to missing BSON. The comparable broad runs excluded that one test module, not a source change. Two tests skipped for missing PyMongo and three for missing PyQt6. The updated broad run has 16 warnings, principally Python 3.13 datetime deprecations. The targeted suite has 14 warnings. These are not fixed in this patch.

### Remaining three failures

- `tests/test_qt6_demo_inspection_flow_contract.py::DemoInspectionFlowContract::test_builtin_samples`
- `tests/test_qt6_demo_inspection_flow_contract.py::DemoInspectionFlowContract::test_models_and_compatibility`
- `tests/test_qt6_lifelong_builtin_demo_contract.py::test_media_files_present`

All relate to files absent from the uploaded Git archive. `.gitignore` explicitly excludes `Media/demo_inspection/`, `Media/lifelong_demo/` and `pages/demo/assets/`. The active `lifelong` profile requires:

```
Media/demo_inspection/models/LL_MM.pt
Media/demo_inspection/models/LL_defect.pt
Media/demo_inspection/samples/captured/  # five *_C.jpg images
```

The Windows report confirms the existing active asset tests passed on the user's PC. Preserve those original assets when extracting the patch. Do not create dummy weights or remove checks. The complete source ZIP is complete relative to the uploaded archive, not a standalone runtime distribution. Model inference validity and binary compatibility require target-system verification.

## Integration (Windows CMD)

From the clean `fix-phase2-sqlite-cleanup` branch at ec31506:

```bat
cd /d D:\Eyres
git status
git log -1 --oneline
git switch -c fix-regression-contracts-qt6
powershell -NoProfile -Command "Expand-Archive -LiteralPath 'D:\EYRES_Regression_Changed_Files.zip' -DestinationPath 'D:\Eyres' -Force"
git status
git diff --check
set PYTHONUTF8=1
python -m pytest tests\test_critical_audit_regression.py tests\test_inspection_outbox.py tests\test_phase3_auth_security.py -q
python -m pytest tests -q
```

Adjust the ZIP location to the actual download path. Expected targeted result: 57 passed, 7 subtests passed. Expected Windows full-suite result if assets, dependencies and tests behave as in the original PC report: 216 passed, 7 subtests passed. This is an expectation, not an observed Windows result. Stop if failures persist; do not commit or merge until reviewed. Avoid applying the old Phase 2 stash.

## Target-system integration acceptance (not executed here)

Use an isolated test database, separate runtime directory and offline/safely isolated hardware. Never disconnect a production PLC or database on an operating machine. Preserve original configuration and restore it after testing. Existing `EYRES_MONGODB_URI`, `EYRES_MONGODB_DATABASE`, `EYRES_DATA_DIR`, `EYRES_LOG_DIR` are configurable; do not expose real credentials in logs.

### Phase 2

1. Start with test MongoDB reachable. Run known GOOD and NG samples. Verify each record has one UUID and matching input/output images; counters update only after acknowledged remote storage.
2. Simulate a write failure after inference in isolated environment. Expect pending snapshot retained, ERROR displayed, no increment for the unacknowledged result and inspection stopped.
3. Reconnect the same database. Verify bounded retries drain the outbox, each ID exists once and authoritative counts reconcile. Recovery must not start a new inspection automatically; operator explicitly starts a new session.
4. Restart application with pending rows; verify snapshots replay even when original image files are missing. Confirm different target database uses a distinct queue. Verify queue limits fail closed, corrupt payload retained and not sent, and graceful shutdown.
5. Inject inference failure; never persist or count it as GOOD. Confirm normal pages remain responsive. Test hardware fault behavior separately with equipment safely isolated; no automatic machine resume.

The actual outbox in this baseline uses 32 pending rows, 256 MiB pending payload limit, 64 MiB combined image bytes per record, `PRAGMA synchronous=FULL`, scoped SHA-256 database identity, and storage backoff starting at 2 seconds capped at 60. Remote acknowledgement precedes count acceptance (unlike the older ZIP approach).

### Phase 3

1. Use controlled test accounts: administrator, engineer and operator. Confirm correct access and denial of unauthorized pages and backend account actions.
2. Verify wrong-password lockout, disabled accounts, admin demotion, password reset, session revision revocation and no security-question-only recovery.
3. Validate Google sign-in using approved test OAuth credentials; ensure verified provider identity binding, no silent account replacement or unapproved enrollment. Test cancel/failure handling. Never share OAuth secrets.
4. Verify login/logout, navigation, application close, safe audit logging and privacy-safe diagnostics. Confirm actual feature pages load and preserve existing design; test training, annotation, capture, augmentation, demo and PLC pages in isolated mode.

Only after successful target tests, review and commit the stabilization changes separately, then merge via normal reviewed workflow. Phase 4 remains out of scope.

## Changed files

- `tests/test_augmentation_ui_contract.py`
- `tests/test_capture_architecture_contract.py`
- `tests/test_qt6_annotation_contract.py`
- `tests/test_qt6_augmentation_contract.py`
- `tests/test_qt6_lifelong_builtin_demo_contract.py`
- `tests/test_qt6_lifelong_demo_contract.py`
- `tests/test_qt6_live_contract.py`
- `tests/test_qt6_live_ui_v2_contract.py`
- `tests/test_qt6_plc_live_contract.py`
- `tests/test_qt6_system_maintenance_contract.py`
- `tests/test_qt6_training_contract.py`
- `tests/test_qt6_user_management_contract.py`
- `tests/test_training_ui_contract.py`
- `tests/test_ui_architecture_contract.py`
- `tests/test_ui_phase2_contract.py`
- `tests/qt6_contract_helpers.py`
- `docs/REGRESSION_STABILIZATION.md`
