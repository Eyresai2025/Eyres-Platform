"""Offline release and recovery contracts; never connect to production services."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace as NS, ModuleType
from unittest.mock import Mock
import sys
import zipfile

import pytest

from app_core.config import AppConfig
from app_core.version import VERSION
from deployment.windows import launcher
from tools import backup_restore, release_preflight, stage_release, generate_sbom

ROOT = Path(__file__).resolve().parents[1]


def fixture_assets(root):
    names = [*release_preflight.MODELS, "ui/assets/app.ico", "Main_GUI.py", "requirements.txt"]
    names += [f"Media/demo_inspection/samples/captured/{i}_C.jpg" for i in range(5)]
    for name in names:
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"synthetic-test-asset")
    return names


def archive(path, data=b'{"_id":1}\n', count=1, extra=None, manifest_updates=None):
    manifest = {"format": 1, "database": "source", "collections": {"items": count},
                "files": {"collections/items.jsonl": hashlib.sha256(data).hexdigest()}}
    manifest.update(manifest_updates or {})
    with zipfile.ZipFile(path, "w") as out:
        out.writestr("collections/items.jsonl", data)
        out.writestr("manifest.json", json.dumps(manifest))
        if extra:
            out.writestr(extra, b"unexpected")
    return path


def test_assets_missing_and_git_lfs_pointer(tmp_path):
    assert release_preflight.asset_errors(tmp_path)
    fixture_assets(tmp_path)
    assert not release_preflight.asset_errors(tmp_path)
    (tmp_path / release_preflight.MODELS[0]).write_bytes(b"version https://git-lfs.github.com/spec/v1\n")
    assert any("Git LFS pointer" in x for x in release_preflight.asset_errors(tmp_path))


def test_production_configuration_rejects_unsafe_flags(tmp_path):
    cfg = AppConfig("EYRES", "production", tmp_path, tmp_path / "logs", "mongodb://user:secret@localhost", "eyres", 2000, 75, 5, 15, 15)
    assert not release_preflight.configuration_errors(cfg, {})
    errors = release_preflight.configuration_errors(cfg, {"EYRES_PLC_SIMULATION": "1", "EYRES_ALLOW_SELF_ENROLLMENT": "1", "EYRES_BOOTSTRAP_ADMIN_PASSWORD": "sensitive"})
    assert len(errors) == 3 and "sensitive" not in str(errors) and "user:secret" not in str(errors)


def test_release_staging_excludes_local_data_and_secrets(tmp_path):
    root = tmp_path / "root"; root.mkdir()
    names = fixture_assets(root)
    for name in (".env", "reports/dependencies/current.json", "captures/part.png", "Eyres App.lnk", "pages/credentials/token.txt"):
        p = root / name; p.parent.mkdir(parents=True, exist_ok=True); p.write_text("private")
        names.append(name)
    target = tmp_path / "stage"
    m = stage_release.stage(root, target, names + [""], "abc")
    assert m["source_commit"] == "abc" and m["version"] == VERSION
    assert stage_release.verify(target, strict=True) == len(m["files"])
    (target / "extra.txt").touch()
    with pytest.raises(ValueError, match="Unexpected"):
        stage_release.verify(target, strict=True)
    (target / "extra.txt").unlink()
    for name in (".env", "reports/dependencies/current.json", "captures/part.png", "Eyres App.lnk", "pages/credentials/token.txt"):
        assert not (target / name).exists()
    (target / "Main_GUI.py").write_text("changed")
    with pytest.raises(ValueError, match="mismatch"):
        stage_release.verify(target)


@pytest.mark.parametrize("name", ["", "../secret.py", "/abs.py", "C:/abs.py", "pages/../a.py", "pages\\file.py", "pages/.env", "pages/outputs/a.png"])
def test_stage_rejects_unsafe_paths(name):
    assert not stage_release.allowed(name)


def test_stage_no_overwrite(tmp_path):
    root = tmp_path / "root"; root.mkdir(); names = fixture_assets(root)
    target = tmp_path / "stage"; target.mkdir(); (target / "sentinel").write_text("keep")
    with pytest.raises(ValueError, match="new"):
        stage_release.stage(root, target, names, "abc")
    assert (target / "sentinel").read_text() == "keep"


def test_launcher_uses_real_python_and_preserves_arguments(tmp_path):
    root = tmp_path / "with spaces"; root.mkdir(); (root / "Main_GUI.py").touch()
    py = root / ".venv/Scripts/python.exe"; py.parent.mkdir(parents=True); py.touch()
    assert launcher.command(root, {}) == [str(py), "-s", str(root / "Main_GUI.py")]
    with pytest.raises(ValueError): launcher.command(root, {"EYRES_PLATFORM_PYTHON": "python"})


def test_launcher_checks_version_before_launch(tmp_path, monkeypatch):
    (tmp_path / "Main_GUI.py").touch(); py = tmp_path / "python.exe"; py.touch()
    run = Mock(return_value=NS(returncode=2)); popen = Mock()
    monkeypatch.setattr(launcher.subprocess, "run", run); monkeypatch.setattr(launcher.subprocess, "Popen", popen)
    env = {"EYRES_PLATFORM_PYTHON": str(py), "PYTHONPATH": "untrusted"}
    with pytest.raises(ValueError, match="3.11"): launcher.launch(tmp_path, env)
    popen.assert_not_called()
    run.return_value = NS(returncode=0)
    launcher.launch(tmp_path, env)
    assert popen.call_args.kwargs["cwd"] == tmp_path
    assert "PYTHONPATH" not in popen.call_args.kwargs["env"] and popen.call_args.kwargs["shell"] is False


@pytest.mark.parametrize("data,count,extra", [(b'{"_id":1}\n', 2, None), (b'not-json\n', 1, None), (b'[]\n', 1, None), (b'{"_id":1}\n', 1, "extra.txt")])
def test_backup_rejects_invalid_inventory_or_documents(tmp_path, data, count, extra):
    with pytest.raises(ValueError): backup_restore.inspect_backup(archive(tmp_path / "b.zip", data, count, extra))


def test_backup_preview_without_database(tmp_path, monkeypatch):
    client = Mock(); monkeypatch.setattr(backup_restore, "client_db", client)
    result = backup_restore.restore(archive(tmp_path / "b.zip"))
    assert result["mode"] == "preview" and result["collections"] == {"items": 1}
    client.assert_not_called()


def fake_bson(monkeypatch):
    # Test orchestration only; real BSON/PyMongo round-trip is a Windows gate.
    bson = ModuleType("bson")
    bson.json_util = NS(loads=json.loads, dumps=lambda value, **kw: json.dumps(value), CANONICAL_JSON_OPTIONS=object())
    monkeypatch.setitem(sys.modules, "bson", bson)


def test_backup_publishes_only_verified_archive(tmp_path, monkeypatch):
    fake_bson(monkeypatch)
    cfg = NS(data_dir=tmp_path, mongodb_database="source", mongodb_uri="mongodb://localhost:27017")
    collection = NS(find=lambda q, **kw: iter([{"_id": 1}, {"_id": 2}]))
    class DB:
        def list_collection_names(self): return ["items"]
        def __getitem__(self, name): return collection
    client = Mock()
    monkeypatch.setattr(backup_restore, "get_config", lambda: cfg)
    monkeypatch.setattr(backup_restore, "client_db", lambda: (client, DB()))
    monkeypatch.setattr(backup_restore, "record_audit_event", Mock())
    target = backup_restore.create_backup()
    assert backup_restore.inspect_backup(target)["collections"] == {"items": 2}
    assert not list(target.parent.glob("*.tmp")); client.close.assert_called_once()
    def broken(q, **kw):
        yield {"_id": 1}
        raise RuntimeError("disconnected")
    collection.find = broken
    with pytest.raises(RuntimeError): backup_restore.create_backup()
    assert list(target.parent.glob("*.zip")) == [target] and not list(target.parent.glob("*.tmp"))


def test_restore_refuses_non_test_before_database(tmp_path, monkeypatch):
    client = Mock(); monkeypatch.setattr(backup_restore, "client_db", client)
    monkeypatch.setattr(backup_restore, "get_config", lambda: NS(environment="production", mongodb_database="source"))
    with pytest.raises(ValueError): backup_restore.restore(tmp_path / "x.zip", True, "RESTORE INTO EMPTY TEST DATABASE", "eyres_recovery_test")
    client.assert_not_called()


def test_recovery_uses_new_database_and_never_deletes(tmp_path, monkeypatch):
    fake_bson(monkeypatch)
    cfg = NS(environment="test", mongodb_database="source")
    db = Mock(); db.list_collection_names.return_value = []; db.create_collection.return_value.count_documents.return_value = 1
    client = Mock(); client.__getitem__ = Mock(return_value=db)
    monkeypatch.setattr(backup_restore, "get_config", lambda: cfg)
    monkeypatch.setattr(backup_restore, "client_db", lambda: (client, Mock()))
    monkeypatch.setattr(backup_restore, "record_audit_event", Mock())
    path = archive(tmp_path / "backup.zip")
    result = backup_restore.restore(path, True, "RESTORE INTO EMPTY TEST DATABASE", "eyres_recovery_trial")
    assert result["mode"] == "rehearsal"
    client.__getitem__.assert_called_once_with("eyres_recovery_trial")
    db.create_collection.return_value.insert_many.assert_called_once_with([{"_id": 1}], ordered=True)
    db.create_collection.return_value.delete_many.assert_not_called()
    db.list_collection_names.return_value = ["existing"]
    db.create_collection.reset_mock()
    with pytest.raises(ValueError, match="no collections"):
        backup_restore.restore(path, True, "RESTORE INTO EMPTY TEST DATABASE", "eyres_recovery_trial")
    db.create_collection.assert_not_called()


def test_restore_checks_entire_payload_before_connecting(tmp_path, monkeypatch):
    fake_bson(monkeypatch)
    client = Mock(); monkeypatch.setattr(backup_restore, "client_db", client)
    monkeypatch.setattr(backup_restore, "get_config", lambda: NS(environment="test", mongodb_database="source"))
    path = archive(tmp_path / "b.zip", b'{"not_id":1}\n')
    with pytest.raises(ValueError): backup_restore.restore(path, True, "RESTORE INTO EMPTY TEST DATABASE", "eyres_recovery_trial")
    client.assert_not_called()


def test_recorded_qt_pins_and_version():
    req = generate_sbom.read_requirements(ROOT / "requirements.txt")
    assert {name: req[name]["required_version"] for name in ("pyqt6", "pyqt6-qt6", "pyqt6-sip")} == {"pyqt6": "6.11.0", "pyqt6-qt6": "6.11.2", "pyqt6-sip": "13.12.0"}
    bom, _ = generate_sbom.build(ROOT / "requirements.txt")
    assert bom["metadata"]["component"]["version"] == VERSION


def test_dependency_reports_external_to_checkout():
    for name in ("pages/maintenance/page_qt6.py", "pages/administration/maintenance.py"):
        source = (ROOT / name).read_text(encoding="utf-8")
        assert 'get_config().data_dir / "reports" / "dependencies"' in source
        assert 'output = project_root / "reports" / "dependencies"' not in source
        assert 'path = _root() / "reports" / "dependencies"' not in source


def test_backup_rotation_preserves_other_database_and_legacy(tmp_path, monkeypatch):
    fake_bson(monkeypatch)
    cfg = NS(data_dir=tmp_path, mongodb_database="source", mongodb_uri="mongodb://host-a:27017")
    class DB:
        def list_collection_names(self): return []
    monkeypatch.setattr(backup_restore, "get_config", lambda: cfg)
    monkeypatch.setattr(backup_restore, "client_db", lambda: (Mock(), DB()))
    monkeypatch.setattr(backup_restore, "record_audit_event", Mock())
    a = backup_restore.create_backup(keep=1)
    legacy = archive(a.parent / "eyres_backup_legacy.zip")
    cfg.mongodb_uri = "mongodb://host-b:27017"
    b = backup_restore.create_backup(keep=1)
    assert a.exists() and b.exists() and legacy.exists()
    cfg.mongodb_uri = "mongodb://different-user:secret@host-a:27017"
    newest = backup_restore.create_backup(keep=1)
    assert not a.exists() and b.exists() and legacy.exists() and newest.exists()


def test_real_extended_json_roundtrip(tmp_path, monkeypatch):
    pytest.importorskip("bson")
    from bson import Binary, ObjectId
    from bson import json_util
    from datetime import datetime
    sample = {"_id": ObjectId(), "image": Binary(b"\x00\xff", subtype=128), "created_at": datetime(2026, 12, 1)}
    cfg = NS(data_dir=tmp_path, mongodb_database="source", mongodb_uri="mongodb://localhost:27017")
    class DB:
        def list_collection_names(self): return ["items"]
        def __getitem__(self, name): return NS(find=lambda q, **kw: iter([sample]))
    monkeypatch.setattr(backup_restore, "get_config", lambda: cfg)
    monkeypatch.setattr(backup_restore, "client_db", lambda: (Mock(), DB()))
    monkeypatch.setattr(backup_restore, "record_audit_event", Mock())
    path = backup_restore.create_backup()
    with zipfile.ZipFile(path) as z:
        decoded = json_util.loads(z.read("collections/items.jsonl").decode("utf-8"))
    assert decoded == sample
