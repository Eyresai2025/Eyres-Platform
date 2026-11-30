"""SQLite outbox for the Qt6 live inspection path (no Qt or Mongo imports).

Call from a single background executor. The SQLite commit precedes the remote
write; a row is removed only after the writer acknowledges it. Replays use the
same immutable inspection identity and payload, including both image blobs.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Callable
from uuid import UUID

MAX_IMAGE_BYTES = 64 * 1024 * 1024
MAX_PENDING_BYTES = 256 * 1024 * 1024
MAX_PENDING_ROWS = 32


def scoped_outbox_path(data_dir: Path, uri: str, database: str) -> Path:
    # Never replay records automatically into a differently configured target.
    scope = hashlib.sha256((uri + '\0' + database).encode()).hexdigest()
    return Path(data_dir) / 'inspection_outbox' / (scope + '.sqlite3')


def _read_image(path: str, remaining: int) -> bytes:
    with Path(path).open('rb') as handle:
        data = handle.read(remaining + 1)
    if not data:
        raise ValueError('Empty inspection image')
    if len(data) > remaining:
        raise ValueError('Inspection images exceed local outbox size limit; originals retained')
    return data


def _digest(metadata: str, input_bytes: bytes, output_bytes: bytes) -> str:
    digest = hashlib.sha256()
    for part in (metadata.encode('utf-8'), input_bytes, output_bytes):
        digest.update(len(part).to_bytes(8, 'big'))
        digest.update(part)
    return digest.hexdigest()


class InspectionOutbox:
    def __init__(self, path: Path, writer: Callable[[dict], None]):
        self.path = Path(path)
        self.writer = writer

    @contextmanager
    def _connection(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.path), timeout=3.0)
        try:
            conn.execute('PRAGMA synchronous=FULL')
            conn.execute('PRAGMA secure_delete=ON')
            conn.execute('''CREATE TABLE IF NOT EXISTS pending (
                sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                inspection_id TEXT NOT NULL UNIQUE,
                metadata TEXT NOT NULL,
                input_image BLOB NOT NULL,
                output_image BLOB NOT NULL,
                fingerprint TEXT NOT NULL
            )''')
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def enqueue(self, metadata: dict, input_path: str, output_path: str) -> str:
        """Durably snapshot a valid result; never overwrite an existing ID."""
        metadata = dict(metadata)
        identity = metadata['inspection_id']
        if not isinstance(identity, str) or str(UUID(identity)) != identity:
            raise ValueError('Invalid inspection identity')
        if type(metadata.get('is_ng')) is not bool or str(metadata.get('score_text', '')).startswith('ERROR:'):
            raise ValueError('Invalid inspection decision')
        if not isinstance(metadata.get('inspection_datetime'), datetime):
            raise ValueError('Inspection timestamp is required')
        metadata['inspection_datetime'] = metadata['inspection_datetime'].isoformat()
        encoded = json.dumps(metadata, sort_keys=True, separators=(',', ':'), allow_nan=False)
        input_bytes = _read_image(input_path, MAX_IMAGE_BYTES)
        output_bytes = _read_image(output_path, MAX_IMAGE_BYTES - len(input_bytes))
        fingerprint = _digest(encoded, input_bytes, output_bytes)
        with self._connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            existing = conn.execute('SELECT fingerprint FROM pending WHERE inspection_id=?', (identity,)).fetchone()
            if existing:
                if existing[0] != fingerprint:
                    raise ValueError('Inspection identity reused with different data')
                return identity
            count, size = conn.execute('SELECT COUNT(*), COALESCE(SUM(length(metadata)+length(input_image)+length(output_image)),0) FROM pending').fetchone()
            if count >= MAX_PENDING_ROWS or size + len(encoded.encode()) + len(input_bytes) + len(output_bytes) > MAX_PENDING_BYTES:
                raise RuntimeError('Local inspection outbox is full; originals retained')
            conn.execute('INSERT INTO pending(inspection_id,metadata,input_image,output_image,fingerprint) VALUES (?,?,?,?,?)',
                         (identity, encoded, input_bytes, output_bytes, fingerprint))
        return identity

    def deliver_next(self) -> bool:
        """Deliver oldest row. No SQLite write lock is held over network I/O."""
        with self._connection() as conn:
            row = conn.execute('SELECT inspection_id,metadata,input_image,output_image,fingerprint FROM pending ORDER BY sequence LIMIT 1').fetchone()
        if row is None:
            return False
        identity, encoded, input_bytes, output_bytes, fingerprint = row
        if _digest(encoded, input_bytes, output_bytes) != fingerprint:
            raise RuntimeError('Inspection outbox payload integrity check failed')
        doc = json.loads(encoded)
        if doc.get('inspection_id') != identity:
            raise RuntimeError('Inspection outbox identity mismatch')
        doc['inspection_datetime'] = datetime.fromisoformat(doc['inspection_datetime'])
        doc.update(input_image=input_bytes, output_image=output_bytes, payload_sha256=fingerprint)
        self.writer(doc)  # must raise on any unacknowledged/failed write
        with self._connection() as conn:
            conn.execute('DELETE FROM pending WHERE inspection_id=? AND fingerprint=?', (identity, fingerprint))
        return True

    def flush(self) -> int:
        delivered = 0
        # Bounded work per recovery, including when another process enqueues.
        while delivered < MAX_PENDING_ROWS and self.deliver_next():
            delivered += 1
        if self.pending_count():
            raise RuntimeError('Inspection outbox still has pending records')
        return delivered

    def persist(self, metadata: dict, input_path: str, output_path: str) -> None:
        self.enqueue(metadata, input_path, output_path)
        self.flush()

    def pending_count(self) -> int:
        with self._connection() as conn:
            return int(conn.execute('SELECT COUNT(*) FROM pending').fetchone()[0])
