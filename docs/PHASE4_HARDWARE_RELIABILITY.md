# EYRES Phase 4 — Hardware reliability implementation and qualification

Baseline: git archive commit `fd9dfc31dbd26a8a0f4b929d9be1e39fc7012419`. Operator confirmed six previous-phase runtime checks. Phase 4 is a candidate implementation, not a production-qualified release.

## Changes and rationale

| File | Purpose / before | After / preserved behavior |
|---|---|---|
| `services/hardware/reliability.py` and `__init__.py` | New independent hardware validation helpers | Unique serial binding, exact PLC response validation, bounded operator-requested reconnect; no SDK or UI imports |
| `hik_capture.py` | MVS low-level capture used mutable enumeration indices; failed image save could still notify | Optional expected serial verified against the actual enumeration before opening; duplicate identities rejected; unsuccessful image writes raise. Legacy callers without expected serial retain their interface |
| `pages/live/page_qt6.py` | Native live inspection, asynchronous inference and outbox; camera count silently reduced | Required count and unique serial binding, frame count and watchdog checks, fault status and existing fail-closed generation invalidation; stale worker faults cannot repaint a valid result. No stylesheet/layout changes. Existing storage worker and inference decisions preserved |
| `pages/plc/backend.py` | Allen-Bradley monitor accepted partial and error-valued batches | Entire requested read cycle accepted only after all batches succeed; idle heartbeat, disconnect/latch on fault, operator-triggered bounded reconnect; no simulation fallback following real hardware fault |
| `pages/plc/page_qt6.py` | Existing PLC monitoring UI | Updates existing status controls on fault, stops collection, checks start return value; manual Connect then Start required |
| `pages/demo/page_qt6.py` | Demo Hikrobot live preview could continue on repeated timeouts | Identity verification, five-second no-valid-frame watchdog, stop demo live AI on camera fault; layout unchanged |
| `services/capture/adapters/hikrobot_mvs.py` | Preview/settings used mutable index | Pass selected serial through to open/read/preview, reject duplicate serial |
| `services/capture/adapters/genicam_harvesters.py` | GenTL index-only open | Verify exact unique serial against current enumeration before creation (including inherited Teledyne adapter) |
| `services/capture/adapters/lucid_arena.py`, `basler_pylon.py`, `flir_spinnaker.py` | Existing serial lookup could select first match or use fallback identity | Reject missing or ambiguous serials, preserve SDK-specific acquisition |
| `services/capture/adapters/workers.py` | Batch capture could report completion with fewer frames | Reject incomplete, duplicate-path or missing-file results unless manually stopped |
| `tests/test_phase4_hardware.py` | New | 24 fault-injection checks; existing tests untouched |

## Decisions and behavior

* Live camera sessions require the selected number of real cameras, with unique nonempty serials. Optional `EYRES_LIVE_CAMERA_SERIALS` is a comma-separated, ordered list of commissioned serial numbers. Set it in the launch environment for production. Without this setting the first explicit Start binds the discovered cameras in enumeration order for the page lifetime; reconfiguration explicitly clears that binding. This is not persisted across process restart. No automatic device substitution after a fault. If enumeration indices change while index-based overrides exist, the current page refuses restart until explicit reconfiguration; verify settings against the physical cameras before reconfiguring. The pre-existing index-based override storage is not migrated to serial keys.
* MVS live mode requests one frame per camera per cycle. A missing frame, capture error, failed write or 15-second no-progress watchdog stops the inspection via the existing fault handler. The worker is retained if an SDK call cannot stop within the original 2.2-second join timeout. A new live worker is blocked until the old one stops. A GUI timer watchdog is not a real-time safety controller. Vendor calls can still block; no thread is forcibly terminated.
* Previously acknowledged valid inspections remain durable. A fault invalidates the generation and clears pending work. A MongoDB write already in progress cannot be recalled; it may finish for a previously valid image, but stale acknowledgements must not repaint a new session. No new GOOD classification is introduced. Camera recovery is a fresh explicit Start with serial verification, not automatic capture retry. Folder mode remains an explicit offline action.
* PLC monitor validates one successful, non-null response for each requested tag, accepting legitimate 0/False values and arbitrary response order. Missing, duplicate, unexpected, failed and null responses reject the whole cycle. This checks configured readable tags, not unmapped display placeholders or atomic PLC scan snapshots. It does not invent data. Initial opt-in simulation remains unchanged; real-device fault recovery cannot switch to simulation. Idle heartbeat is attempted after five seconds without successful reading/heartbeat, using the existing driver lock. After fault, explicit Connect performs at most three attempts, with waits of one and two seconds; a successful connection does not initiate reads. Driver calls remain subject to SDK timeouts. Operator must explicitly start collection again.
* The active PLC Live page uses pylogix/Allen-Bradley, and the live camera inspection is independent of that monitor. No existing machine-specific PLC trigger/reject interlock links the two. This patch does not add machine stop outputs, cross-page interlocks, safety-rated functions, generic Siemens/Modbus monitor migration, or change legacy Qt5 workflows. Those require an approved PLC contract and separate hardware qualification. Do not treat a software fault stop as a physical emergency stop.
* Demo watchdog is checked between SDK calls, so a blocked native call cannot be interrupted by it. Capture adapters retain their existing vendor timeout behavior. No universal adapter-level automatic reconnect is introduced. No Phase 5 or 6 implementation.

## Before / after examples

* Cameras A and B are required; B disappears. Previously Start could silently run A only. Now Start rejects insufficient discovery. If another camera occupies B's index during capture, expected serial mismatch raises before open. Restore B, verify settings, then explicitly Start.
* PLC asks for A,B,C in two batches. A,B succeed; C times out. Previously a partial cycle with an error field could reach storage. Now no sample is emitted for that cycle, the session disconnects and collection stops. Connect again, then press Start.
* Camera frame save fails. Previously callback could announce a nonexistent or stale image. Now write raises and fault handling rejects pending work. Failed AI inference remains covered by the original critical tests.

## Automated validation

Linux Python 3.13.5 sandbox, no PyMongo/BSON, PyQt6 or vendor hardware. Baseline comparable run: 207 passed, 3 failed, 5 skipped, 7 subtests passed. Updated comparable run: 231 passed, 3 failed, 5 skipped, 7 subtests passed. All 24 new tests and all 57 critical/Phase 2/Phase 3 tests pass in targeted execution (81 total, 7 subtests). Three identical failures concern absent demo models and images excluded from the user's Git archive. Both comparable runs excluded `tests/test_backup_contract.py` because BSON was unavailable. Five tests skip based on unavailable dependencies. Tests are helper/AST fault injection, not actual Qt signal scheduling or vendor SDK execution. All changed Python files syntax-compiled. Existing 216 Windows tests are expected to remain passing, but not yet verified for Phase 4. Expected Windows total: 240 plus seven subtests if the prior environment is unchanged.

## Integration and acceptance commands (Windows CMD)

1. In `D:\Eyres`, activate the existing `eyres_env`, verify `git status` and `git log -1 --oneline` (expected fd9dfc3), then `git switch -c phase-4-hardware-reliability`.
2. Extract the changed-files ZIP into the existing project root. Do not replace your local environment, `.env`, data directory or Media demo assets. Complete source ZIP is a Git-archive-based source snapshot, not a standalone deployment bundle.
3. `git diff --check` and `git status`; verify the listed changes only.
4. `set PYTHONUTF8=1`
5. `python -m pytest tests\test_phase4_hardware.py tests\test_critical_audit_regression.py tests\test_inspection_outbox.py tests\test_phase3_auth_security.py -q`
6. `python -m pytest tests -q`
7. Configure the actual commissioned serial list, e.g. `set EYRES_LIVE_CAMERA_SERIALS=ACTUAL_SERIAL_1,ACTUAL_SERIAL_2` (replace placeholders; number must match configured camera count). Leave unset only for noncommissioned bench discovery. `set EYRES_SHOW_CONSOLE=1` and `python Main_GUI.py`.

## Isolated bench qualification (required before merge or Phase 5)

Use a non-production PLC and cameras with physical actuators isolated. Do not unplug or fault production equipment. Capture baseline GOOD/NG and counts; verify existing pages, login, MongoDB and OCR behavior. Test missing camera at Start, wrong serial, reordered enumeration with overrides, unplug during inspection, invalid/missing frame, write failure, watchdog and delayed native call. Confirm ERROR/FAULT, no unexpected GOOD, no stale repaint, no automatic restart, and explicit Start required after verified reconnect. Confirm prior valid persisted records are retained. Test each deployed vendor adapter settings/preview/batch capture with serial mismatch and missing frames. Test PLC complete read, missing/duplicate/unexpected response, invalid status, cable loss during read, idle heartbeat failure, retry exhaustion, reconnect and manual start. Verify no partial CSV/Mongo sample on failed cycle; check logs and no automatic simulated fallback. Test shutdown during active hardware calls. Document actual SDK versions and results, inspect fault logs, and confirm no UI regression at target DPI. Phase 4 production qualification remains blocked until these tests pass; do not merge or start Phase 5 before acceptance. If machine-level PLC interlock is required, provide the controller's validated tag/handshake specification before it is implemented.
