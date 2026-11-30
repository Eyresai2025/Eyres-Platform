"""Phase 2 persistence tests using real SQLite and a simulated remote store."""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase, mock
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
from threading import Event, get_ident
import sqlite3
from contextlib import closing
from services.inspection import outbox as module
from services.inspection.outbox import InspectionOutbox, scoped_outbox_path
from test_critical_audit_regression import method


class OutboxTests(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.input = self.root / 'input.png'
        self.output = self.root / 'overlay.png'
        self.input.write_bytes(b'input-image')
        self.output.write_bytes(b'output-image')
        self.path = self.root / 'outbox.sqlite3'
        self.writer = mock.Mock()
        self.box = InspectionOutbox(self.path, self.writer)
        self.doc = self.new_doc()

    def new_doc(self):
        return {'inspection_id': str(uuid4()), 'inspection_datetime': datetime(2026, 11, 30, 12),
                'is_ng': False, 'score_text': 'GOOD', 'project_id': 'p1'}

    def enqueue(self, doc=None):
        return self.box.enqueue(doc or self.doc, str(self.input), str(self.output))

    def test_durable_before_remote_write_and_ack_removes_row(self):
        self.writer.side_effect = lambda doc: self.assertEqual(self.box.pending_count(), 1)
        self.box.persist(self.doc, str(self.input), str(self.output))
        self.assertEqual(self.box.pending_count(), 0)
        sent = self.writer.call_args.args[0]
        self.assertEqual(sent['input_image'], b'input-image')
        self.assertEqual(sent['output_image'], b'output-image')
        self.assertEqual(sent['inspection_datetime'], self.doc['inspection_datetime'])

    def test_restart_replays_snapshot_even_if_source_files_missing(self):
        self.writer.side_effect = OSError('Mongo offline')
        with self.assertRaises(OSError):
            self.box.persist(self.doc, str(self.input), str(self.output))
        self.input.unlink(); self.output.unlink()
        recovered = mock.Mock()
        new_box = InspectionOutbox(self.path, recovered)
        self.assertEqual(new_box.flush(), 1)
        self.assertEqual(recovered.call_args.args[0]['inspection_id'], self.doc['inspection_id'])
        self.assertEqual(recovered.call_args.args[0]['input_image'], b'input-image')
        self.assertEqual(new_box.pending_count(), 0)

    def test_lost_ack_replay_reuses_identity_and_digest(self):
        remote = {}
        def write(doc):
            key = doc['inspection_id']
            if key not in remote:
                remote[key] = doc
                raise OSError('ack lost after server commit')
            self.assertEqual(remote[key], doc)
        self.box.writer = write
        with self.assertRaises(OSError):
            self.box.persist(self.doc, str(self.input), str(self.output))
        self.assertEqual(self.box.flush(), 1)
        self.assertEqual(len(remote), 1)
        self.assertEqual(self.box.pending_count(), 0)

    def test_duplicate_pending_identity_same_payload_is_noop(self):
        self.enqueue(); self.enqueue()
        self.assertEqual(self.box.pending_count(), 1)

    def test_duplicate_pending_identity_different_payload_rejected(self):
        self.enqueue()
        with self.assertRaises(ValueError):
            self.enqueue({**self.doc, 'is_ng': True})
        self.assertEqual(self.box.pending_count(), 1)

    def test_invalid_decision_rejected_without_remote_write(self):
        for doc in ({**self.doc, 'is_ng': None}, {**self.doc, 'score_text': 'ERROR: bad'}, {**self.doc, 'inspection_id': 'bad'}):
            with self.assertRaises(ValueError): self.enqueue(doc)
        self.assertEqual(self.box.pending_count(), 0)
        self.writer.assert_not_called()

    def test_missing_image_rejected_without_remote_write(self):
        self.output.unlink()
        with self.assertRaises(FileNotFoundError): self.enqueue()
        self.assertEqual(self.box.pending_count(), 0)
        self.writer.assert_not_called()

    def test_row_capacity_fail_closed(self):
        with mock.patch.object(module, 'MAX_PENDING_ROWS', 1):
            self.enqueue()
            with self.assertRaises(RuntimeError): self.enqueue(self.new_doc())
        self.assertEqual(self.box.pending_count(), 1)
        self.assertTrue(self.input.exists())

    def test_byte_capacity_fail_closed(self):
        with mock.patch.object(module, 'MAX_PENDING_BYTES', 10):
            with self.assertRaises(RuntimeError): self.enqueue()
        self.assertEqual(self.box.pending_count(), 0)

    def test_image_size_cap(self):
        with mock.patch.object(module, 'MAX_IMAGE_BYTES', 10):
            with self.assertRaises(ValueError): self.enqueue()
        self.assertEqual(self.box.pending_count(), 0)

    def test_fifo_failure_keeps_all_rows(self):
        second = self.new_doc()
        self.enqueue(); self.enqueue(second)
        self.writer.side_effect = OSError('offline')
        with self.assertRaises(OSError): self.box.flush()
        self.assertEqual(self.box.pending_count(), 2)
        self.writer.reset_mock(side_effect=True)
        self.assertEqual(self.box.flush(), 2)
        self.assertEqual([c.args[0]['inspection_id'] for c in self.writer.call_args_list],
                         [self.doc['inspection_id'], second['inspection_id']])

    def test_corrupt_payload_retained_and_not_sent(self):
        self.enqueue()
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute('UPDATE pending SET input_image=?', (b'corrupt',))
        with self.assertRaises(RuntimeError): self.box.flush()
        self.writer.assert_not_called()
        self.assertEqual(self.box.pending_count(), 1)

    def test_database_scope_isolation(self):
        a = scoped_outbox_path(self.root, 'mongodb://a', 'db')
        b = scoped_outbox_path(self.root, 'mongodb://b', 'db')
        c = scoped_outbox_path(self.root, 'mongodb://a', 'other')
        self.assertEqual(len({a,b,c}), 3)
        self.assertNotIn('mongodb:', str(a))


class StorageCallbackTests(TestCase):
    def test_worker_executes_off_caller_thread(self):
        fn = method('pages/live/page_qt6.py', '_submit_storage', 'LivePageQt6')
        notified = Event(); running = Event(); release = Event(); calls = []
        caller = get_ident()
        def emit(*args): calls.append(args); notified.set()
        def task(): running.set(); release.wait(2); return get_ident()
        with ThreadPoolExecutor(max_workers=1) as pool:
            page = NS(_storage_future=None, _storage_pool=pool, _closing=False, storage_result=NS(emit=emit))
            fn(page, 'context', task)
            try:
                self.assertTrue(running.wait(1))
                self.assertFalse(page._storage_future.done())
                with self.assertRaises(RuntimeError): fn(page, 'other', task)
            finally: release.set()
            self.assertTrue(notified.wait(2))
        self.assertEqual(calls[0][0], 'context')
        self.assertNotEqual(calls[0][1], caller)
        self.assertIsNone(calls[0][2])

    def test_stale_ack_does_not_repaint(self):
        fn = method('pages/live/page_qt6.py', '_apply_storage_result', 'LivePageQt6')
        p = NS(_closing=False, _generation=3, _inflight=True, _storage_future=object(),
               _storage_ready=True, _maybe_recover_storage=mock.Mock(), good=7, bad=2)
        fn(p, (2,0,'x',False,'GOOD','None',1,8,2), None, None)
        self.assertEqual((p.good,p.bad), (7,2))
        self.assertFalse(p._storage_ready)
        p._maybe_recover_storage.assert_called_once()

    def test_recovery_restores_authoritative_counts(self):
        fn = method('pages/live/page_qt6.py', '_apply_storage_result', 'LivePageQt6')
        p = NS(_closing=False, _storage_future=object(), _storage_ready=False,
               _refresh_summary=mock.Mock(), current_result=NS(text=lambda:'ERROR'), current_result_meta=mock.Mock())
        fn(p,None,{'good':12,'bad':3},None)
        self.assertEqual((p.good,p.bad,p._storage_ready,p._storage_backoff), (12,3,True,2.0))

    def test_retry_backoff_bounded(self):
        import time
        fn = method('pages/live/page_qt6.py', '_storage_failed', 'LivePageQt6')
        # source helper supplies datetime.time; replace for this method only
        fn.__globals__['time'] = time
        p = NS(_storage_ready=True,_storage_backoff=32.0,_inspection_fault=mock.Mock())
        fn(p,'offline')
        self.assertFalse(p._storage_ready)
        self.assertEqual(p._storage_backoff,60.0)
        self.assertGreater(p._storage_retry_at,time.monotonic())

    def test_mongo_idempotent_upsert_and_ack(self):
        from contextlib import nullcontext
        coll = mock.Mock(); coll.with_options.return_value = coll
        coll.update_one.return_value.acknowledged = True
        pymongo = NS(write_concern=NS(WriteConcern=mock.Mock()), timeout=lambda _:nullcontext())
        fn = method('db.py','insert_live_record',mongo=NS(collection=lambda _:coll),pymongo=pymongo,
                    BSON=NS(encode=lambda _:b'x'),get_config=lambda:NS(service_timeout_ms=2000),
                    DatabaseUnavailableError=RuntimeError)
        doc = {'inspection_id':'id','payload_sha256':'digest','is_ng':False,'inspection_datetime':datetime.now()}
        fn(doc); fn(doc)
        self.assertEqual(coll.update_one.call_args_list[0],coll.update_one.call_args_list[1])
        self.assertEqual(coll.update_one.call_args.args[0],{'_id':'id','inspection_id':'id','payload_sha256':'digest'})
        self.assertTrue(coll.update_one.call_args.kwargs['upsert'])
        self.assertEqual(coll.update_one.call_args.args[1]['$setOnInsert']['_id'],'id')
        coll.update_one.return_value.acknowledged = False
        with self.assertRaises(RuntimeError): fn(doc)

    def test_mongo_oversize_does_not_write(self):
        coll=mock.Mock(); coll.with_options.return_value=coll
        pymongo=NS(write_concern=NS(WriteConcern=mock.Mock()))
        fn=method('db.py','insert_live_record',mongo=NS(collection=lambda _:coll),pymongo=pymongo,
                  BSON=NS(encode=lambda _:b'x'*(16*1024*1024+1)),get_config=lambda:NS(service_timeout_ms=2000))
        with self.assertRaises(ValueError): fn({'inspection_id':'id','payload_sha256':'digest'})
        coll.update_one.assert_not_called()
