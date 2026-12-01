"""Document export and verification; recovery only to a new isolated database.

This is not a point-in-time MongoDB backup. Stop all writers and drain the
inspection outbox before exporting. Native backup tools are required for
indexes, collection options, and deployment-wide recovery.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from urllib.parse import urlsplit
import zipfile
# Support both python -m tools.backup_restore and the legacy direct invocation.
import sys
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app_core.audit import record_audit_event
from app_core.config import get_config

LOG = logging.getLogger(__name__)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def client_db():
    from pymongo import MongoClient
    c = get_config()
    client = MongoClient(c.mongodb_uri, serverSelectionTimeoutMS=c.service_timeout_ms)
    try:
        client.admin.command("ping")
        return client, client[c.mongodb_database]
    except BaseException:
        client.close()
        raise


def collection_file(name):
    if not isinstance(name, str) or not name or name in {".", ".."} or any(c in name for c in "/\\\x00"):
        raise ValueError("Invalid collection name in backup")
    return f"collections/{name}.jsonl"


def _manifest(archive):
    names = archive.namelist()
    if len(names) != len(set(names)):
        raise ValueError("Duplicate ZIP members")
    if archive.getinfo("manifest.json").file_size > 4 * 1024 * 1024:
        raise ValueError("Backup manifest too large")
    manifest = json.loads(archive.read("manifest.json"))
    if not isinstance(manifest, dict) or manifest.get("format") != 1:
        raise ValueError("Unsupported backup format")
    collections, files = manifest.get("collections"), manifest.get("files")
    if not isinstance(collections, dict) or not isinstance(files, dict):
        raise ValueError("Missing backup metadata")
    expected = {collection_file(name) for name in collections}
    if set(files) != expected or set(names) != expected | {"manifest.json"}:
        raise ValueError("Backup member inventory mismatch")
    for count in collections.values():
        if type(count) is not int or count < 0:
            raise ValueError("Invalid collection count")
    return manifest


def _verify(archive, require_ids=False):
    manifest = _manifest(archive)
    for name, expected_count in manifest["collections"].items():
        filename = collection_file(name)
        checksum = hashlib.sha256()
        count = 0
        with archive.open(filename) as stream:
            for line in stream:
                checksum.update(line)
                row = json.loads(line)
                if not isinstance(row, dict) or (require_ids and "_id" not in row):
                    raise ValueError(f"Invalid document in {filename}")
                if require_ids:
                    from bson import json_util
                    json_util.loads(line.decode("utf-8"))
                count += 1
        if checksum.hexdigest() != manifest["files"][filename]:
            raise ValueError(f"Checksum failed: {filename}")
        if count != expected_count:
            raise ValueError(f"Document count mismatch: {filename}")
    return manifest


def inspect_backup(path):
    with zipfile.ZipFile(path) as archive:
        return _verify(archive)


def create_backup(label="manual", keep=10):
    from bson import json_util
    if not isinstance(label, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", label):
        raise ValueError("Invalid backup label")
    if type(keep) is not int or keep < 1:
        raise ValueError("Backup retention must be positive")
    cfg = get_config()
    root = cfg.data_dir / "backups"
    root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = root / f"eyres_backup_{stamp}_{label}_{uuid4().hex[:12]}.zip"
    temporary = target.with_suffix(".tmp")
    endpoint = urlsplit(cfg.mongodb_uri)
    # Never include credentials in the scope identifier. Legacy unscoped
    # backups are intentionally not pruned by the new rotation logic.
    scope_id = digest((endpoint.scheme + "://" + endpoint.netloc.rsplit("@", 1)[-1].lower() + "\0" + cfg.mongodb_database).encode())
    manifest = {"format": 1, "created_utc": datetime.now(timezone.utc).isoformat(),
                "database": cfg.mongodb_database, "scope_id": scope_id, "collections": {}, "files": {},
                "scope": "documents_only_not_point_in_time"}
    client, db = client_db()
    try:
        with temporary.open("xb") as output:
            if os.name != "nt":
                os.chmod(temporary, 0o600)
            with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
                for name in sorted(db.list_collection_names()):
                    filename = collection_file(name)
                    checksum = hashlib.sha256()
                    count = 0
                    with archive.open(filename, "w", force_zip64=True) as stream:
                        for document in db[name].find({}, batch_size=16):
                            line = (json_util.dumps(document, json_options=json_util.CANONICAL_JSON_OPTIONS) + "\n").encode("utf-8")
                            stream.write(line)
                            checksum.update(line)
                            count += 1
                    manifest["collections"][name] = count
                    manifest["files"][filename] = checksum.hexdigest()
                archive.writestr("manifest.json", json.dumps(manifest, indent=2))
            output.flush()
            os.fsync(output.fileno())
        inspect_backup(temporary)
        os.replace(temporary, target)
    finally:
        client.close()
        temporary.unlink(missing_ok=True)
    record_audit_event("backup_created", details={"file": target.name, "collections": len(manifest["collections"])})
    # Keep the existing backup-only retention policy, but never prune if the
    # new backup failed verification. The just-created archive is always kept.
    backups = sorted((p for p in root.glob("eyres_backup_*.zip") if p != target),
                     key=lambda p: p.stat().st_mtime, reverse=True)
    retained = 1
    for old in backups:
        try:
            # Do not prune another database's backups in a shared data dir.
            if inspect_backup(old).get("scope_id") == scope_id:
                if retained < keep:
                    retained += 1
                else:
                    old.unlink()
        except Exception:
            LOG.warning("Older backup retained because verification or cleanup failed")
    return target


def restore(path, apply=False, confirmation="", target_database=""):
    if not apply:
        return {"mode": "preview", **inspect_backup(path)}
    if confirmation != "RESTORE INTO EMPTY TEST DATABASE":
        raise ValueError("Exact isolated recovery confirmation is required")
    cfg = get_config()
    if cfg.environment != "test" or not re.fullmatch(r"eyres_recovery_[A-Za-z0-9_]{1,40}", target_database):
        raise ValueError("Recovery requires EYRES_ENV=test and a new eyres_recovery_ database")
    if target_database == cfg.mongodb_database:
        raise ValueError("Recovery target cannot be the configured application database")
    from bson import json_util
    # Validate all payloads before opening a database connection. Keep the
    # archive open so the bytes being restored are the verified archive.
    with zipfile.ZipFile(path) as archive:
        manifest = _verify(archive, require_ids=True)
        if target_database == manifest.get("database"):
            raise ValueError("Recovery target cannot be the original database")
        client, _ = client_db()
        try:
            db = client[target_database]
            if db.list_collection_names():
                raise ValueError("Recovery target must contain no collections")
            for name, count in manifest["collections"].items():
                collection = db.create_collection(name)
                batch = []
                with archive.open(collection_file(name)) as stream:
                    for line in stream:
                        batch.append(json_util.loads(line.decode("utf-8")))
                        # Each batch is also bounded by bytes in the driver.
                        if len(batch) >= 16:
                            if not collection.insert_many(batch, ordered=True).acknowledged:
                                raise RuntimeError("Recovery write was not acknowledged")
                            batch.clear()
                    if batch:
                        if not collection.insert_many(batch, ordered=True).acknowledged:
                            raise RuntimeError("Recovery write was not acknowledged")
                if collection.count_documents({}) != count:
                    raise RuntimeError("Recovery document count mismatch")
        finally:
            client.close()
    record_audit_event("database_recovery_rehearsed", details={"backup": Path(path).name, "target": target_database})
    return {"mode": "rehearsal", "target_database": target_database, **manifest}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    backup = sub.add_parser("backup"); backup.add_argument("--keep", type=int, default=10)
    verify = sub.add_parser("verify"); verify.add_argument("backup")
    recovery = sub.add_parser("restore"); recovery.add_argument("backup")
    recovery.add_argument("--apply", action="store_true")
    recovery.add_argument("--confirm", default="")
    recovery.add_argument("--target-database", default="")
    args = parser.parse_args()
    if args.command == "backup": print(create_backup(keep=args.keep))
    elif args.command == "verify": print(json.dumps(inspect_backup(args.backup), indent=2))
    else: print(json.dumps(restore(args.backup, args.apply, args.confirm, args.target_database), indent=2))


if __name__ == "__main__":
    main()
