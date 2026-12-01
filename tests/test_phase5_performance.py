"""Offline performance contracts; no physical hardware or Qt required."""
import os
import json
import shutil
import time
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock
import cv2
import numpy as np
import pytest
from app_core.runtime_metrics import RuntimeMonitor, snapshot
from services.capture.adapters.base import CameraDevice, CameraAdapterError, save_frame
from tools.phase5_benchmark import benchmark, inventory
from test_critical_audit_regression import method


def test_snapshot(tmp_path):
    p = NS(memory_info=lambda:NS(rss=123),cpu_percent=lambda _:12.5,num_threads=lambda:3)
    result=snapshot(p,tmp_path)
    assert result['rss_bytes']==123 and result['cpu_percent']==12.5 and result['threads']==3
    assert result['disk_free_bytes']>0


def test_monitor_rotates_and_stops(tmp_path):
    pytest.importorskip('psutil')
    monitor=RuntimeMonitor(tmp_path,tmp_path,interval=.01,max_bytes=512,backups=2)
    monitor.start()
    try:
        deadline=time.monotonic()+3
        while not list(tmp_path.glob('*.jsonl.2')) and time.monotonic()<deadline:
            time.sleep(.02)
    finally:
        monitor.stop()
    assert not monitor._thread.is_alive()
    files=list(tmp_path.glob('runtime_metrics_*'))
    assert len(files)==3
    for file in files:
        for line in file.read_text().splitlines(): assert 'rss_bytes' in json.loads(line)


@pytest.mark.parametrize('level',[0,1,3,9])
@pytest.mark.parametrize('dtype',[np.uint8,np.uint16])
def test_png_roundtrip(tmp_path,monkeypatch,level,dtype):
    monkeypatch.setenv('EYRES_CAPTURE_PNG_LEVEL',str(level))
    image=np.arange(1024,dtype=dtype).reshape(32,32)
    path=save_frame(tmp_path,CameraDevice('x','1','s','m','v'),image,1)
    decoded=cv2.imread(path,cv2.IMREAD_UNCHANGED)
    assert decoded.dtype==dtype and np.array_equal(image,decoded)


def test_invalid_png_level(tmp_path,monkeypatch):
    monkeypatch.setenv('EYRES_CAPTURE_PNG_LEVEL','10')
    with pytest.raises(CameraAdapterError): save_frame(tmp_path,CameraDevice('x','1','s','m','v'),np.zeros((2,2),np.uint8),1)
    assert not list(tmp_path.glob('*.png'))


def test_benchmark_pixel_exact():
    assert all(row['pixel_exact'] for row in benchmark(np.arange(64,dtype=np.uint16).reshape(8,8)))


def test_inventory_read_only(tmp_path):
    p=tmp_path/'old.png'; p.write_bytes(b'123'); os.utime(p,(1,1))
    q=tmp_path/'inspection_outbox'; q.mkdir(); (q/'protected.png').write_bytes(b'12345')
    result=inventory(tmp_path,1,now=100000)
    assert result['candidate_images']==1 and result['candidate_bytes']==3
    assert p.exists() and (q/'protected.png').exists()


def test_archive_copy_in_worker(tmp_path):
    source=tmp_path/'input.png'; source.write_bytes(b'abc')
    run=Mock(return_value=('overlay',False,'GOOD')); page=NS(_run_inference_on_image=run)
    prepare=method('pages/live/page_qt6.py','_prepare_and_run_inference','LivePageQt6',shutil=shutil)
    assert prepare(page,tmp_path/'archive','yolo','weights',str(source),'out',1,'cpu')==('overlay',False,'GOOD')
    assert (tmp_path/'archive'/'input.png').read_bytes()==b'abc'
    run.assert_called_once_with('yolo','weights',str(source),'out',1,'cpu')


def test_yolo_cache_reloads_changed_checkpoint(tmp_path):
    path=tmp_path/'m.pt'; path.write_bytes(b'first')
    factory=Mock(); page=NS(_yolo_infer=None,_yolo_weights=None)
    ensure=method('pages/live/page_qt6.py','_ensure_yolo','LivePageQt6',_load_inference_module=lambda:NS(UnifiedYOLOInferencer=factory))
    ensure(page,str(path),'cpu'); ensure(page,str(path),'cpu')
    assert factory.call_count==1
    path.write_bytes(b'changed size'); ensure(page,str(path),'cpu')
    assert factory.call_count==2


@pytest.mark.parametrize('with_mask',[False,True])
def test_overlay_pixels_preserved(with_mask):
    from Inference import draw_vis
    # Reconstruct the pre-Phase5 function by restoring only the allocation path.
    import inspect
    source=inspect.getsource(draw_vis).replace('overlay = None','overlay = out.copy()').replace('            if overlay is None:\n                overlay = img_bgr.copy()\n','').replace('img_bgr if overlay is None else overlay','overlay')
    from Inference import _color_for
    ns=dict(cv2=cv2,np=np,_color_for=_color_for); exec(source,ns)
    image=np.random.default_rng(2).integers(0,256,(64,64,3),dtype=np.uint8)
    d={'bbox':[5,5,35,35],'cls':1,'name':'defect','conf':.9}
    if with_mask: d['mask']=np.ones((16,16),np.uint8)
    assert np.array_equal(draw_vis(image,[d]),ns['draw_vis'](image,[d]))


def test_timing_does_not_swallow_failures():
    from app_core.runtime_metrics import timed_call, stage_snapshot
    before=stage_snapshot().get('live_inference',{}).get('calls',0)
    assert timed_call('live_inference',lambda:123)==123
    with pytest.raises(RuntimeError): timed_call('live_inference',Mock(side_effect=RuntimeError('failed')))
    stats=stage_snapshot()['live_inference']
    assert stats['calls']==before+2 and stats['errors']>=1 and stats['max_ms']>=0
