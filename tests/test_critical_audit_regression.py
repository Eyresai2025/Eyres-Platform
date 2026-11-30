"""Isolated source-level behavioral regressions; no camera, PLC, Qt or Mongo required.

Extracting methods with AST avoids importing unavailable platform dependencies.
Qt signal delivery and vendor SDK compatibility still need integration tests.
"""
from __future__ import annotations

import ast
import ctypes
from datetime import datetime, time, timedelta
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
from unittest import TestCase, mock
from collections import deque
from threading import BoundedSemaphore
from uuid import uuid4
import logging

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]


def method(file, name, cls=None, **namespace):
    tree = ast.parse((ROOT / file).read_text(encoding="utf-8"))
    body = tree.body if cls is None else next(n.body for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls)
    node = next(n for n in body if isinstance(n, ast.FunctionDef) and n.name == name)
    node.decorator_list = []
    future = ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0)
    mod = ast.fix_missing_locations(ast.Module(body=[future, node], type_ignores=[]))
    namespace.update(Path=Path, datetime=datetime, time=time, timedelta=timedelta,
                     os=os, ctypes=ctypes, np=np, cv2=cv2, logger=logging.getLogger('audit-test'))
    exec(compile(mod, str(ROOT / file), 'exec'), namespace)
    return namespace[name]


class CriticalRegression(TestCase):
    def test_failed_inference_never_persists_or_counts(self):
        persist = mock.Mock()
        apply = method('pages/live/page_qt6.py', '_apply_infer_result', 'LivePageQt6', insert_live_record=persist)
        page = NS(_inflight=True, _closing=False, _generation=2, _inspection_fault=mock.Mock(), good=5, bad=4)
        apply(page, 2, 0, 'x.png', None, 'ERROR: simulated model fault')
        page._inspection_fault.assert_called_once_with('ERROR: simulated model fault')
        persist.assert_not_called()
        self.assertEqual((page.good, page.bad, page._inflight), (5, 4, False))

    def test_stale_callback_ignored_even_if_valid(self):
        persist = mock.Mock()
        apply = method('pages/live/page_qt6.py', '_apply_infer_result', 'LivePageQt6', insert_live_record=persist)
        page = NS(_inflight=True, _closing=False, _generation=3, _kick_next_inference=mock.Mock(), good=5, bad=4)
        apply(page, 2, 0, 'x.png', False, 'GOOD')
        page._kick_next_inference.assert_called_once()
        persist.assert_not_called()
        self.assertEqual((page.good, page.bad, page._inflight), (5, 4, False))

    def _result_fixture(self, directory, persistence):
        image = Path(directory) / 'sample.png'
        image.write_bytes(b'sample-image')
        apply = method('pages/live/page_qt6.py', '_apply_infer_result', 'LivePageQt6',
                       uuid4=uuid4)
        complete = method('pages/live/page_qt6.py', '_apply_storage_result', 'LivePageQt6',
                          QtCore=NS(QTimer=NS(singleShot=mock.Mock())))
        card = mock.Mock()
        page = NS(_inflight=True, _closing=False, _generation=2, _dev_map={0:0}, cards=[card],
                  _parse_score=lambda *a: ('Dimension','0.9',0.9), good=5, bad=4,
                  _current_input={0:str(image)}, cycle_count=2, _infer_cfg={'backend':'yolo'},
                  selected_project_id='p1', project_selector=NS(currentText=lambda:'Project'),
                  _inspection_fault=mock.Mock(), current_result_meta=mock.Mock(),
                  _set_current_result=mock.Mock(), _refresh_summary=mock.Mock(), _kick_next_inference=mock.Mock())
        page._outbox = NS(persist=persistence)
        page._storage_failed = lambda msg: page._inspection_fault(msg)
        def submit(context, task, doc, input_path, output_path):
            page._test_completion = (context, task, doc)
        page._submit_storage = submit
        def finish():
            context, task, doc = page._test_completion
            try:
                task(doc)
            except Exception as exc:
                complete(page, context, None, str(exc))
            else:
                complete(page, context, None, None)
        page._finish_storage = finish
        return apply, page, image, card

    def test_db_failure_never_counts_success(self):
        with tempfile.TemporaryDirectory() as d:
            persist = mock.Mock(side_effect=OSError('Mongo unreachable'))
            apply, page, image, card = self._result_fixture(d, persist)
            apply(page, 2, 0, str(image), False, 'GOOD')
            self.assertEqual((page.good, page.bad), (5,4))
            page._finish_storage()
            self.assertEqual((page.good, page.bad), (5,4))
            page._inspection_fault.assert_called_once()
            card.set_result.assert_not_called()

    def test_valid_result_persists_before_count(self):
        with tempfile.TemporaryDirectory() as d:
            persist = mock.Mock()
            apply, page, image, card = self._result_fixture(d, persist)
            persist.side_effect = lambda doc: self.assertEqual((page.good,page.bad), (5,4))
            apply(page, 2, 0, str(image), True, 'BAD 0.9')
            self.assertEqual((page.good, page.bad), (5,4))
            persist.assert_not_called()
            page._finish_storage()
            self.assertEqual((page.good,page.bad), (5,5))
            self.assertIs(persist.call_args.args[0]['is_ng'], True)
            card.set_result.assert_called_once()

    def test_pending_overflow_fails_closed(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'frame.png'; path.touch()
            sender = NS(release_notification=mock.Mock())
            page = NS(sender=lambda:sender, _cap_worker=sender, _closing=False, _capture_running=True,
                      _pending=deque([(0,'x')]*32), _pending_limit=32, _inspection_fault=mock.Mock(),
                      _kick_next_inference=mock.Mock())
            fn = method('pages/live/page_qt6.py','_on_frame_captured_and_enqueue','LivePageQt6')
            fn(page, 0, 1, str(path))
            self.assertEqual(len(page._pending),32)
            page._inspection_fault.assert_called_once()
            page._kick_next_inference.assert_not_called()
            sender.release_notification.assert_called_once()

    def test_detectron_model_reused_and_class_change_reloads(self):
        with tempfile.TemporaryDirectory() as d:
            weights = Path(d)/'model.pth'; weights.write_bytes(b'test')
            infer = NS(_resolve_device=lambda *a, **k:'cpu', UniversalDetectron2Inferencer=mock.Mock(),
                       detectron_predict_single=mock.Mock(return_value=('x',False,'GOOD')))
            run = method('pages/live/page_qt6.py','_run_inference_on_image','LivePageQt6', _load_inference_module=lambda:infer)
            page = NS(_detectron_key=None, _detectron_cache=None)
            for _ in range(2):
                run(page,'detectron',str(weights),'i','o',2,'cuda')
            self.assertEqual(infer.UniversalDetectron2Inferencer.call_count,1)
            self.assertEqual(infer.detectron_predict_single.call_count,2)
            run(page,'detectron',str(weights),'i','o',3,'cuda')
            self.assertEqual(infer.UniversalDetectron2Inferencer.call_count,2)

    def _grab(self, fmt, data, width, height, filled=None, incomplete=False):
        from services.capture.adapters.lucid_arena import LucidArenaAdapter
        raw = (ctypes.c_ubyte*len(data)).from_buffer_copy(data)
        buf = NS(width=width,height=height,pbytes=raw,size_filled=len(data) if filled is None else filled,is_incomplete=incomplete)
        dev = NS(get_buffer=mock.Mock(return_value=buf), requeue_buffer=mock.Mock(), nodemap={'PixelFormat':NS(value=fmt)})
        factory = NS(copy=mock.Mock(return_value=buf), destroy=mock.Mock())
        try:
            return LucidArenaAdapter._grab(dev,factory)
        finally:
            dev.requeue_buffer.assert_called_once_with(buf)
            factory.destroy.assert_called_once_with(buf)

    def test_lucid_mono8(self):
        np.testing.assert_array_equal(self._grab('Mono8',bytes([0,1,127,255]),2,2), [[0,1],[127,255]])

    def test_lucid_mono16_retains_high_bytes(self):
        expected=np.array([[0,1024],[32768,65535]],dtype='<u2')
        result=self._grab('Mono16',expected.tobytes(),2,2)
        self.assertEqual(result.dtype,np.uint16)
        np.testing.assert_array_equal(result,expected)

    def test_lucid_rgb8_to_bgr(self):
        np.testing.assert_array_equal(self._grab('RGB8',bytes([255,0,1,10,20,30]),2,1), [[[1,0,255],[30,20,10]]])

    def test_lucid_invalid_payload_is_not_decoded(self):
        from services.capture.adapters.base import CameraAdapterError
        with self.assertRaises(CameraAdapterError):
            self._grab('Mono16',bytes(3),2,2)
        with self.assertRaises(CameraAdapterError):
            self._grab('Mono8',bytes(4),2,2,incomplete=True)
        with self.assertRaises(CameraAdapterError):
            self._grab('Unsupported',bytes(4),2,2)

    def _plc(self, status):
        plc = NS(GetPLCTime=mock.Mock(return_value=NS(Status=status)),Close=mock.Mock())
        page = NS(_shutdown_requested=False, plc=None, simulation=False, disconnect_plc=mock.Mock(),
                  status_signal=mock.Mock(), error_signal=mock.Mock())
        fn = method('pages/plc/backend.py','connect_plc','PLCWorker')
        return plc,page,fn

    def test_plc_failure_does_not_enable_simulation_by_default(self):
        plc,page,fn=self._plc('Timeout')
        with mock.patch.dict(os.environ,{'EYRES_PLC_SIMULATION':'0'}), mock.patch.dict(sys.modules,{'pylogix':NS(PLC=lambda:plc)}):
            self.assertFalse(fn(page,'127.0.0.1',0))
        self.assertFalse(page.simulation)
        self.assertIsNone(page.plc)
        plc.Close.assert_called_once()

    def test_plc_simulation_requires_opt_in(self):
        plc,page,fn=self._plc('Timeout')
        with mock.patch.dict(os.environ,{'EYRES_PLC_SIMULATION':'1'}), mock.patch.dict(sys.modules,{'pylogix':NS(PLC=lambda:plc)}):
            self.assertFalse(fn(page,'127.0.0.1',0))
        self.assertTrue(page.simulation)
        plc.Close.assert_called_once()

    def test_real_plc_connection_remains_real(self):
        plc,page,fn=self._plc('Success')
        with mock.patch.dict(os.environ,{'EYRES_PLC_SIMULATION':'1'}), mock.patch.dict(sys.modules,{'pylogix':NS(PLC=lambda:plc)}):
            self.assertTrue(fn(page,'127.0.0.1',0))
        self.assertIs(page.plc,plc)
        self.assertFalse(page.simulation)
        plc.Close.assert_not_called()

    def test_disconnected_plc_loop_never_generates_fake_samples(self):
        fn=method('pages/plc/backend.py','run','PLCWorker')
        page=NS(_shutdown_requested=False,is_reading=True,tags_to_read=['x'],plc=None,simulation=False,
                read_sim_cycle=mock.Mock(),read_single_cycle=mock.Mock(),error_signal=mock.Mock(),read_interval=100)
        page._shutdown_event=NS(wait=lambda *a:setattr(page,'_shutdown_requested',True))
        fn(page)
        page.read_sim_cycle.assert_not_called()
        page.error_signal.emit.assert_called_once()
        self.assertFalse(page.is_reading)

    def test_counts_use_database_aggregation_not_binary_image_reads(self):
        coll=mock.Mock(); coll.count_documents.side_effect=[7,3]
        fn=method('db.py','get_today_live_counts',MongoDB=NS(get_instance=lambda:NS(db={'live':coll})))
        self.assertEqual(fn(),{'good':7,'bad':3,'total':10})
        coll.find.assert_not_called()
        for call in coll.count_documents.call_args_list:
            self.assertIn('$lt',call.args[0]['inspection_datetime'])
            self.assertIn('score_text',call.args[0])

    def test_db_write_failure_propagates(self):
        coll=mock.Mock(); coll.insert_one.side_effect=OSError('Mongo down')
        fn=method('db.py','insert_live_record',mongo=NS(collection=lambda _:coll))
        with self.assertRaises(OSError):
            fn({'is_ng':False})

    def test_disabled_admin_is_not_reactivated_on_startup(self):
        users=mock.Mock(); users.find_one.return_value={'_id':'a','active':False,'role':'admin'}
        fn=method('db.py','_create_default_users','MongoDB')
        fn(NS(db=NS(users=users)))
        users.update_one.assert_not_called()
        users.insert_one.assert_not_called()

    def test_one_failed_shutdown_does_not_skip_other_pages(self):
        fn=method('ui/qt6/shell.py','_shutdown_pages','MainShellWindow',QtCore=NS(QThread=object))
        first=NS(shutdown=mock.Mock(side_effect=RuntimeError('busy')))
        second=NS(shutdown=mock.Mock())
        page=NS(ocr_page=first,capture_page=second,findChildren=lambda _:[],toast_message=mock.Mock())
        self.assertEqual(fn(page),['ocr'])
        second.shutdown.assert_called_once()
