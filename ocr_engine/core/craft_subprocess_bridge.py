"""Runs CRAFT in an isolated child process."""
from __future__ import annotations
import json, subprocess, sys, tempfile
from pathlib import Path

def run_craft_subprocess(image_path, model_path, worker_path, python_executable=None, timeout=300):
    image_path=Path(image_path).resolve()
    model_path=Path(model_path).resolve()
    worker_path=Path(worker_path).resolve()
    py=python_executable or sys.executable
    with tempfile.TemporaryDirectory(prefix="craft_worker_") as tmp:
        result_path=Path(tmp)/"result.json"
        cmd=[py,str(worker_path),str(image_path),str(model_path),str(result_path)]
        completed=subprocess.run(cmd,capture_output=True,text=True,timeout=timeout)
        if not result_path.exists():
            raise RuntimeError(f"CRAFT worker failed without result JSON. rc={completed.returncode}\\nSTDOUT:\\n{completed.stdout}\\nSTDERR:\\n{completed.stderr}")
        result=json.loads(result_path.read_text(encoding="utf-8"))
        if not result.get("ok"):
            raise RuntimeError("CRAFT worker error:\\n"+result.get("error","unknown error"))
        if completed.returncode:
            raise RuntimeError(f"CRAFT worker return code {completed.returncode}\\n{completed.stderr}")
        return result["boxes"], result.get("device","unknown")
