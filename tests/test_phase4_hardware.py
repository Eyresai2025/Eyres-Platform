"""Hardware fault injection without physical hardware or Qt event loop."""
from types import SimpleNamespace as NS
from unittest.mock import Mock
from datetime import datetime
import logging
import time as clock
import pytest
from services.hardware.reliability import HardwareFault, bind_cameras, require_serial, validated_values, reconnect_manual
from test_critical_audit_regression import method


def device(index, serial):
    return NS(index=index, serial=serial)


def response(tag, value=0, status='Success'):
    return NS(TagName=tag, Value=value, Status=status)


def test_camera_reorder_preserves_configured_serial_order():
    assert [d.index for d in bind_cameras([device(0,'B'), device(1,'A')], 2, ('A','B'))] == [1,0]


@pytest.mark.parametrize('devices,count,configured', [([],1,()), ([device(0,'A')],2,()), ([device(0,'A')],1,('B',)), ([device(0,'')],1,()), ([device(0,'A'),device(1,'A')],1,()), ([device(0,'A')],1,('A','B'))])
def test_camera_binding_rejects_bad_discovery(devices,count,configured):
    with pytest.raises(HardwareFault): bind_cameras(devices,count,configured)


def test_camera_mismatch_rejected_before_sdk_open(tmp_path):
    # Execute the real capture entry point with a re-enumerated device.
    opener=Mock()
    capture=method('hik_capture.py','capture_multi', list_devices=lambda:[device(0,'wrong')], _open_camera=opener)
    with pytest.raises(HardwareFault): capture([0],1,str(tmp_path),expected_serials={0:'expected'})
    opener.assert_not_called()


@pytest.mark.parametrize('responses', [[response('a')], [response('a'),response('a')], [response('a'),response('c')], [response('a'),response('b',None)], [response('a'),response('b',status='Timeout')], [response('a'),response('b'),response('c')]])
def test_plc_rejects_invalid_batch(responses):
    with pytest.raises(HardwareFault): validated_values(['a','b'],responses)


def test_plc_zero_false_and_reordered_results_are_valid():
    assert validated_values(['a','b'],[response('b',False),response('a',0)]) == {'a':0,'b':False}


def plc_fixture(results):
    return NS(plc=NS(Read=Mock(side_effect=results)), simulation=False, _faulted=False, _shutdown_requested=False, is_reading=True, batch_size=1, data_received=Mock(), error_signal=Mock(), _read_fault=Mock())


def cycle_method():
    fn=method('pages/plc/backend.py','read_single_cycle','PLCWorker',validated_values=validated_values)
    fn.__globals__['time']=clock
    return fn


def test_plc_late_batch_failure_never_publishes_partial_cycle():
    page=plc_fixture([[response('a',1)], [response('b',status='Timeout')]])
    cycle_method()(page,['a','b'])
    page.data_received.emit.assert_not_called()
    page._read_fault.assert_called_once()


def test_plc_complete_cycle_emitted_once():
    page=plc_fixture([[response('a',1)], [response('b',2)]])
    cycle_method()(page,['a','b'])
    assert page.data_received.emit.call_args.args[0]['values']=={'a':1,'b':2}
    page._read_fault.assert_not_called()


def test_plc_fault_disconnects_and_latches():
    fn=method('pages/plc/backend.py','_read_fault','PLCWorker',logging=logging)
    page=NS(_faulted=False,disconnect_plc=Mock(),hardware_fault=Mock())
    fn(page,'timeout')
    assert page._faulted
    page.disconnect_plc.assert_called_once()
    page.hardware_fault.emit.assert_called_once_with('timeout')


def test_plc_start_refuses_latched_fault():
    fn=method('pages/plc/backend.py','start_reading','PLCWorker')
    page=NS(_shutdown_requested=False,_faulted=True,plc=object(),simulation=False,is_reading=False,error_signal=Mock())
    assert fn(page,['a'],100,1) is False
    assert not page.is_reading


def test_reconnect_bounded_and_cancelled():
    connect=Mock(return_value=False); wait=Mock(return_value=False)
    assert not reconnect_manual(connect,lambda:False,wait)
    assert connect.call_count==3
    assert [c.args[0] for c in wait.call_args_list]==[1,2]
    connect.reset_mock(); wait.return_value=True
    assert not reconnect_manual(connect,lambda:False,wait)
    assert connect.call_count==1


def test_plc_reconnect_success_never_starts_reading():
    fn=method('pages/plc/backend.py','reconnect_plc','PLCWorker',reconnect_manual=reconnect_manual)
    fn.__globals__['time']=clock
    page=NS(connect_plc=Mock(return_value=True),_shutdown_requested=False,_shutdown_event=NS(wait=Mock()),_faulted=True,is_reading=False,simulation=False)
    assert fn(page,'127.0.0.1',0)
    assert not page._faulted and not page.is_reading


def test_live_fault_invokes_existing_fail_closed_path():
    fn=method('pages/live/page_qt6.py','_hardware_fault','LivePageQt6')
    page=NS(_hardware_faulted=False,_inspection_fault=Mock(),_set_live_running=Mock(),health_capture=Mock())
    fn(page,'camera unplugged')
    assert page._hardware_faulted
    page._inspection_fault.assert_called_once_with('camera unplugged')
    page._set_live_running.assert_called_once_with(False)


def test_worker_fault_blocks_inference_before_persistence():
    fn=method('pages/live/page_qt6.py','_apply_infer_result','LivePageQt6')
    page=NS(_inflight=True,_closing=False,_generation=1,_cap_worker=NS(fault_message='camera lost'),_hardware_fault=Mock(),_submit_storage=Mock())
    fn(page,1,0,'x.png',False,'GOOD')
    page._hardware_fault.assert_called_once_with('camera lost')
    page._submit_storage.assert_not_called()


def test_idle_heartbeat_failure_latches_fault():
    fn=method('pages/plc/backend.py','check_idle_health','PLCWorker')
    fn.__globals__['time']=clock
    page=NS(plc=NS(GetPLCTime=Mock(return_value=NS(Status='Timeout'))),simulation=False,is_reading=False,_last_health_check=clock.monotonic()-6,_read_fault=Mock())
    fn(page)
    page._read_fault.assert_called_once()
