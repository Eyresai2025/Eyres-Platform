"""Standalone CRAFT-only subprocess worker. PaddleOCR must not be imported here."""
from __future__ import annotations
import json, os, sys, traceback
from pathlib import Path

def setup_dll_paths():
    handles=[]
    site_packages=Path(sys.prefix)/"Lib"/"site-packages"
    dirs=[site_packages/"torch"/"lib"]
    nvidia=site_packages/"nvidia"
    if nvidia.exists():
        for folder in nvidia.iterdir():
            b=folder/"bin"
            if b.is_dir(): dirs.append(b)
    for d in dirs:
        if d.is_dir():
            os.environ["PATH"]=str(d)+os.pathsep+os.environ.get("PATH","")
            try: handles.append(os.add_dll_directory(str(d)))
            except OSError: pass
    return handles

_DLL_HANDLES=setup_dll_paths()
os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG",":4096:8")

import cv2
import numpy as np
import torch
from torch.autograd import Variable
try:
    from craft import CRAFT
    import craft_utils, imgproc
except ImportError:
    # When launched with package context, use relative imports as a fallback.
    from .craft import CRAFT
    from . import craft_utils, imgproc

PROFILE=dict(text_threshold=0.55, low_text=0.25, link_threshold=0.4,
             canvas_size=1600, mag_ratio=1.8, poly=False)

def sort_boxes_reading_order(boxes, vertical_thresh=30):
    annotated=[]
    for box in boxes:
        x,y,w,h=cv2.boundingRect(box)
        annotated.append((x,y,box))
    annotated.sort(key=lambda b:b[1])
    rows,current=[],[]
    for item in annotated:
        if not current or abs(item[1]-current[0][1])<=vertical_thresh:
            current.append(item)
        else:
            rows.append(current); current=[item]
    if current: rows.append(current)
    out=[]
    for row in rows:
        row.sort(key=lambda b:b[0]); out.extend(x[2] for x in row)
    return out

def main(image_path, model_path, output_json):
    device=torch.device("cuda" if torch.cuda.is_available() else "cpu")
    torch.manual_seed(0)
    if device.type=="cuda":
        torch.cuda.manual_seed_all(0)
    torch.backends.cudnn.benchmark=False
    torch.backends.cudnn.deterministic=True
    torch.use_deterministic_algorithms(True, warn_only=True)

    net=CRAFT()
    state=torch.load(model_path,map_location=device,weights_only=True)
    from collections import OrderedDict
    state=OrderedDict((k[7:] if k.startswith("module.") else k,v) for k,v in state.items())
    net.load_state_dict(state)
    net=net.to(device).eval()

    image=cv2.imread(image_path,cv2.IMREAD_COLOR)
    if image is None: raise ValueError("Could not read image: "+image_path)
    rgb=cv2.cvtColor(image,cv2.COLOR_BGR2RGB)
    resized,ratio,_=imgproc.resize_aspect_ratio(rgb,PROFILE["canvas_size"],
                interpolation=cv2.INTER_LINEAR,mag_ratio=PROFILE["mag_ratio"])
    x=imgproc.normalizeMeanVariance(resized)
    x=Variable(torch.from_numpy(x).permute(2,0,1).unsqueeze(0)).to(device)
    with torch.inference_mode():
        y,_=net(x)
    textmap=y[0,:,:,0].detach().cpu().numpy()
    linkmap=y[0,:,:,1].detach().cpu().numpy()
    boxes,_=craft_utils.getDetBoxes(textmap,linkmap,PROFILE["text_threshold"],
        PROFILE["link_threshold"],PROFILE["low_text"],PROFILE["poly"])
    boxes=craft_utils.adjustResultCoordinates(boxes,1/ratio,1/ratio)
    boxes=sort_boxes_reading_order(boxes)
    serializable=[np.asarray(b).tolist() for b in boxes]
    result={"ok":True,"boxes":serializable,"device":str(device)}
    Path(output_json).write_text(json.dumps(result),encoding="utf-8")

if __name__=="__main__":
    try:
        if len(sys.argv)!=4: raise ValueError("Usage: worker IMAGE MODEL OUTPUT_JSON")
        main(sys.argv[1],sys.argv[2],sys.argv[3])
    except Exception:
        out=sys.argv[3] if len(sys.argv)>=4 else "craft_worker_result.json"
        Path(out).write_text(json.dumps({"ok":False,"error":traceback.format_exc()}),encoding="utf-8")
        sys.exit(1)
