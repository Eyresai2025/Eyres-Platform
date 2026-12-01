# Phase 6 — Production readiness (release candidate 1.1.7-rc.1)

Baseline: Phase 5 commit `62b953354bd70a44ba677daf1c9bb4601bdb8bcd`, with 258 Windows regression tests and seven subtests previously passed by the operator. This change does not authorize deployment to an operating machine. The full Windows suite, installer, native SDKs, live recovery, and physical qualification remain release gates.

## 1. Deployment architecture

- Install versioned application source and approved models in a writable, access-controlled Windows user application folder. Default installer path: `%LOCALAPPDATA%\Programs\EYRES\1.1.7-rc.1`.
- `EYRES.exe` is a small launcher. It invokes a real Python 3.11 interpreter from the installation's `.venv` or the explicit absolute `EYRES_PLATFORM_PYTHON` process variable. This preserves training commands (`sys.executable -m ultralytics`, temporary Python scripts) and OCR subprocess isolation. It does **not** bundle Python, Qt, Torch or the camera drivers into a single frozen application. The existing direct launch (`python Main_GUI.py`) and legacy machine-specific source batch remain unchanged in behavior.
- Keep MongoDB and machine-specific vendor SDKs independently provisioned. The installer does not start, install or reconfigure them. The existing dedicated OCR environments (`.ocr_venv`, `.ocr_gpu_venv`) remain separate; install/validate via `deployment/windows/setup_ocr_runtime.ps1` or an approved `EYRES_OCR_PYTHON` environment override. GPU OCR qualification is separate.
- External runtime storage uses existing `EYRES_DATA_DIR`, `EYRES_LOG_DIR`, and `.env` configuration. Do not place it under a versioned program folder. Reuse approved DB settings and explicitly provision credentials on the target; never ship the real `.env`. Configuration via process environment still overrides `.env`. New generated SBOM/report files are under `EYRES_DATA_DIR/reports/dependencies`, not the repository. Old committed reports remain historical snapshots only.
- This deployment is a source-runtime release candidate, not a locked appliance. Restrict installation/configuration access to authorized maintainers and keep production workers on a dedicated account. No automatic machine start, camera reconnection start, schema migration, inspection retention deletion, or credential migration is added.

## 2. Changes and preserved behavior

| File/component | Purpose and correction |
|---|---|
| `app_core/version.py`, `Main_GUI.py` | Central candidate version and startup/audit build identifier. Existing controller/GUI behavior unchanged. |
| `requirements.txt`, `requirements-dev.txt` | Candidate PyQt6/Qt6/sip exact pins from recorded SBOM; separate pytest declaration based on the validated Windows test environment. Do not silently downgrade the actual environment if versions differ. |
| `.env.example`, `.env.template` | Correct OAuth keys to those read by `pages/auth/google_auth.py`; bootstrap password remains commented until intentional provisioning. Existing `.env` not replaced. |
| `tools/generate_sbom.py`, `pages/maintenance/page_qt6.py`, `pages/administration/maintenance.py` | Preserve current audit and UI actions, but move generated files and the Open Folder action to external runtime data; use candidate version in SBOM. No source tree churn from maintenance checks. |
| `app_core/diagnostics.py` | Include Qt6 and Qt6 runtime/sip versions in support snapshot. |
| `tools/backup_restore.py` | Streaming canonical Extended JSON export, emitted document counts, checksum and inventory checks, verification before atomic publication, scoped backup-only rotation. Existing GUI preview and verify unchanged. CLI apply is intentionally limited to a new isolated recovery database, never deletes source records. |
| `tools/release_preflight.py` | Windows/Python/dependency/assets gate; optional config, writable storage, read-only DB ping and import probe. Never start inspection or call camera/PLC APIs. |
| `tools/stage_release.py` | Clean tracked-source staging plus explicit approved demo media. Reject missing files, LFS pointers, links and unsafe paths. SHA-256 manifest and strict staged-file verification. No real .env, report snapshots, captures, or local venv. |
| `deployment/windows/launcher.py` | Builds only a small launcher executable. Checks Python 3.11; clears conflicting Python import environment and restores Windows DLL search path before launching real Python. |
| `deployment/windows/provision_runtime.ps1` | Provisions a new separate runtime, refuses existing `.venv`, checks pip and preflight. No silent auto-install at app startup. |
| `deployment/windows/validate_release.ps1` | Full Windows test, pip, SBOM, preflight gate; optional read-only runtime probe. |
| `deployment/windows/build_release.ps1`, `release_installer.iss` | Build launcher/installer on Windows, separate build-only Python environment; clean-source gate, manifest check, build/runtime package inventories and installer SHA-256. No bundling vendor installers or secrets. |
| `.github/workflows/release-checks.yml` | Hosted Linux source syntax and portable release/recovery contract tests on push and PR; not a claim of a full Windows/hardware CI run. |
| `tests/test_phase6_release.py` | New offline regression coverage, including optional real BSON codec round-trip when installed; prior test files are unchanged. |
| `README.md`, this document | Deployment and qualification instructions. |

## 3. Windows software acceptance (existing development environment)

Run from `D:\Eyres` in the validated `eyres_env` after applying the changed files. Compare the actual versions before changing any packages:

```cmd
python -c "from importlib.metadata import version; print({n:version(n) for n in ('PyQt6','PyQt6-Qt6','PyQt6-sip')})"
python -m pip check
set PYTHONUTF8=1
python -m pytest tests\test_phase6_release.py tests\test_backup_contract.py tests\test_sbom_contract.py -q
python -m pytest tests -q
python -m tools.generate_sbom --strict
python -m tools.release_preflight
```

The candidate Qt pins are 6.11.0 / 6.11.2 / 13.12.0 respectively, from the historical committed SBOM (not a fresh measurement of your current environment). If the version audit returns REVIEW, inspect the differences; do not install/downgrade automatically. `--strict` exits 2 for missing, mismatched or unpinned dependencies. Correct pins only after confirming and testing the intended runtime. The requirements are direct-package pins, not a complete cryptographically hashed wheel lock. Verify the CUDA driver and vendor wheels separately. Production/offline supply-chain approval is still required.

For the optional runtime gate after configuration and bootstrap provisioning, with actuators isolated:

```cmd
python -m tools.release_preflight --runtime
set EYRES_SHOW_CONSOLE=1
python Main_GUI.py
```

Verify all existing pages, login/logout and role restrictions, folder-based inference, maintenance reports and logs, normal shutdown. Ensure production simulation and self-enrollment flags are off; remove bootstrap password after provisioning the initial admin. Report generation must not dirty the checkout. The preflight checks a 1 GiB minimum free-space floor, not a production storage-capacity sizing guarantee. It checks core imports and MongoDB ping, not GPU throughput or actual hardware. The source archive lacks demo models and five local samples (they are intentionally Git-ignored). Retain the actual local files; do not use placeholders for release. Any preflight REVIEW is a blocker for packaging.

## 4. Build the Windows release candidate (after successful tests and a clean commit)

Keep existing demo models, samples and actual LFS content in your working directory. Confirm the staged model files are approved for redistribution. Install an approved Inno Setup 6.3+ toolchain separately. Use a separate Python 3.11 build environment, not the active platform environment; install and review PyInstaller there. Example commands in CMD (choose a new build-tool directory):

```cmd
py -3.11 -m venv D:\EYRES_BuildTools
D:\EYRES_BuildTools\Scripts\python.exe -m pip install pyinstaller
D:\EYRES_BuildTools\Scripts\python.exe -m PyInstaller --version
powershell -NoProfile -ExecutionPolicy RemoteSigned -File deployment\windows\build_release.ps1 -Python python -BuildPython "D:\EYRES_BuildTools\Scripts\python.exe" -ISCC "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
```

Use the actual `ISCC.exe` path. If downloaded scripts are blocked, inspect and unblock only the reviewed scripts or execute them under your organization's policy. Do not globally change execution policy. Build script stops on test/preflight errors and dirty tracked source; requires Git and real model assets. Output under `build/release_<timestamp>/`: staged payload, `launcher/EYRES.exe`, `installer/EYRES_Setup_1.1.7-rc.1.exe`, versioned source manifest, package inventories, and installer hash JSON. The launcher and installer are not prebuilt in this delivery; compile and verify them on Windows. Compiler versions and code signing are part of qualification. The hash manifest detects file corruption but does not authenticate the publisher; signing/trusted distribution are separate release requirements.

Install first on an isolated Windows qualification host with no production credentials or machine access. Open PowerShell in the installed root and run `deployment\windows\provision_runtime.ps1 -IncludeDev` for a fresh `.venv`. This requires approved Python 3.11 and reachable package sources/local vendor wheels. Existing venvs are not deleted or overwritten. For an externally provisioned validated runtime, set `EYRES_PLATFORM_PYTHON` to its full Python executable path before launching. For Conda or SDK-specific DLL resolution, launch from the correctly activated environment or use an independently qualified local venv. No external runtime is copied automatically. Configure the installation's local `.env` or approved process environment, provision MongoDB/driver/SDK/OCR dependencies, and run `python -m tools.stage_release <installed-root> --verify` using the installed runtime and `deployment/windows/validate_release.ps1 -Python <python.exe> -Runtime`. The verify mode checks included source hashes; local `.env`, runtime data, launcher and installed venv are not part of the source manifest.

Check launcher EXE opens a real Python GUI, training subprocesses, OCR subprocesses, login, demo assets, shutdown, uninstall/reinstall, rollback and configuration retention. Uninstall should remove installed payload files, not separately provisioned `.env`, database or runtime data. Use a clean host for upgrade/uninstall acceptance. Keep previous version and a verified backup; stop inspection, drain the outbox, close the application, install side-by-side, test before switching. Never launch two versions against live hardware or a shared runtime simultaneously. Do not assume application/schema rollback compatibility without testing.

## 5. Database recovery validation (no production writes)

The application's existing ZIP format remains readable for valid historical archives. New document-only exports are streamed with canonical Extended JSON, actual emitted counts, SHA-256, verification and unique names before atomic publication. A failed export leaves no published new backup. The backup-only retention limit remains 10 by default; new archives rotate only verified archives of the same endpoint/database scope. Historical unscoped or corrupt files are retained for review. There is no new image deletion policy. Backup files may contain sensitive account/inspection records: restrict filesystem ACLs, encrypt backup storage, and store verified copies off the IPC. The existing checksums are integrity checks, not signatures.

This is not a transactionally consistent snapshot while writes are active, and does not preserve indexes, validators, views, collection options, roles, outbox files or audit keys. Quiesce all writers and flush pending SQLite inspection records before production backup. Use your approved native MongoDB backup/restore procedure for full-fidelity disaster recovery and document RPO/RTO. Back up runtime/configuration/model/audit/outbox data under an approved separate procedure. Never copy a live SQLite file without the appropriate SQLite backup procedure.

For a **disposable isolated test MongoDB instance**, not the production server, open a separate CMD and use an already provisioned test MongoDB instance on port 27018 (the port is an example; set actual test endpoint and a dedicated test database with representative non-production data):

```cmd
set EYRES_ENV=test
set EYRES_MONGODB_URI=mongodb://127.0.0.1:27018
set EYRES_MONGODB_DATABASE=eyres_fixture
set EYRES_DATA_DIR=C:\EyresAI_TestData
set EYRES_LOG_DIR=C:\EyresAI_TestData\logs
python -m tools.backup_restore backup --keep 10
```

Use the exact returned ZIP path:

```cmd
python -m tools.backup_restore verify "C:\EyresAI_TestData\backups\ACTUAL_BACKUP.zip"
python -m tools.backup_restore restore "C:\EyresAI_TestData\backups\ACTUAL_BACKUP.zip"
python -m tools.backup_restore restore "C:\EyresAI_TestData\backups\ACTUAL_BACKUP.zip" --apply --target-database eyres_recovery_trial001 --confirm "RESTORE INTO EMPTY TEST DATABASE"
```

The recovery target must be new/empty, start with `eyres_recovery_`, differ from configured and original source DB, and run with `EYRES_ENV=test`. It never deletes source documents or promotes a recovery database. It checks actual acknowledged insert counts; compare restored ObjectIds, dates, binary images and document fields using representative fixture data. A failed rehearsal may leave a partial **new** database for investigation; use a new unique target for retry. Do not automatically delete it. The previous destructive apply CLI has deliberately been replaced. The maintenance UI still previews only. Closing the separate CMD removes temporary overrides; do not start normal production app in that test session.

## 6. Release qualification and handoff gates

| Gate | Evidence required | State in delivered candidate |
|---|---|---|
| Baseline Git commit | Clean source and commit ID | Input archive verified; Phase 6 not committed by assistant |
| Software regression | All prior and new tests on Windows | Linux comparison completed; Windows pending |
| Environment | `pip check`, strict SBOM and runtime preflight | Windows pending; Qt pins are historical candidates |
| Packaging | Build EXE/setup, installer hash and signed release as required | Build inputs provided; binaries not built |
| Fresh-host install | GUI, training, OCR, upgrade, uninstall and rollback | Pending |
| Backup/recovery | Representative isolated MongoDB restore and native disaster recovery rehearsal | Mock/format checks only; live pending |
| Security | Existing role/session/lockout/OAuth tests plus operational recheck | Regression coverage retained; target recheck pending |
| Hardware | Commissioned serials, disconnect/reconnect, complete PLC read cycles, manual restart and machine interlock acceptance | Phase 4 software passed; physical qualification deferred |
| Throughput | Actual cameras, PLC, GPU, realistic load; long-duration memory, disk, latency and failure rates | Phase 5 offline metrics passed; production load pending |
| Retention | Approved image/record/log policies and capacity budget | Report-only image inventory; no automatic data deletion |
| Operational sign-off | Authorized owner approval, rollback plan, monitoring, support/training | Pending |

For machine qualification, keep actuators isolated while testing faults, verify hardware E-stop/safety PLC independently, confirm no automatic machine restart and never treat a failed inference as GOOD. Application watchdogs are not safety-rated machine interlocks. The independent PLC monitor does not constitute machine stop wiring. Record actual hardware, serials, firmware, driver versions and approved PLC handshake. Do not release to production until all applicable gates are signed off.
