"""Small Windows launcher EXE: keep a real Python runtime for AI subprocesses."""
from __future__ import annotations
import os
from pathlib import Path
import subprocess
import sys


def application_root():
    return Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[2]


def command(root, env):
    override = env.get("EYRES_PLATFORM_PYTHON")
    python = Path(override) if override else root / ".venv" / "Scripts" / "python.exe"
    if not python.is_absolute() or not python.is_file():
        raise ValueError("Install the validated Python environment using deployment/windows/provision_runtime.ps1 or configure EYRES_PLATFORM_PYTHON.")
    if not (root / "Main_GUI.py").is_file():
        raise ValueError("Installed application entry point is missing.")
    return [str(python), "-s", str(root / "Main_GUI.py")]


def launch(root, env):
    args = command(root, env)
    child_env = dict(env)
    # Do not inherit an unrelated Python import path or interpreter home.
    for key in ("PYTHONHOME", "PYTHONPATH", "_PYI_APPLICATION_HOME_DIR"):
        child_env.pop(key, None)
    child_env["PYTHONNOUSERSITE"] = "1"
    child_env["PYTHONUTF8"] = "1"
    # PyInstaller alters Windows DLL search path; restore before spawning
    # an external Python interpreter (including SDK/Qt DLL resolution).
    if os.name == "nt" and getattr(sys, "frozen", False):
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    check = subprocess.run([args[0], "-s", "-c", "import sys; raise SystemExit(0 if sys.version_info[:2] == (3,11) else 2)"],
                           cwd=root, env=child_env, timeout=20, capture_output=True)
    if check.returncode:
        raise ValueError("EYRES requires a verified Python 3.11 runtime.")
    subprocess.Popen(args, cwd=root, env=child_env, shell=False)


def main():
    try:
        launch(application_root(), os.environ)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        message = str(exc) if isinstance(exc, ValueError) else "Cannot start EYRES. Check the installed Python runtime."
        if os.name == "nt":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, message, "EYRES AI Inspection Platform", 0x10)
        else:
            print(message, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
