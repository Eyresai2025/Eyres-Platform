"""Isolated persistent Paddle process with batched ndarray IPC and CPU fallback."""
from __future__ import annotations
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
import numpy as np


def runtime_path(device):
    root = Path(__file__).resolve().parents[4]
    folder = '.ocr_gpu_venv' if device == 'gpu:0' else '.ocr_venv'
    return root / folder / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')


def runtime_choice():
    mode = os.environ.get('EYRES_OCR_DEVICE', 'auto').strip().lower()
    if mode not in ('auto', 'gpu', 'gpu:0', 'cpu'):
        raise ValueError('EYRES_OCR_DEVICE must be auto, gpu or cpu')
    override = os.environ.get('EYRES_OCR_PYTHON')
    if mode == 'auto':
        # Preserve the existing explicit custom-interpreter CPU contract.
        device = 'gpu:0' if not override and runtime_path('gpu:0').is_file() else 'cpu'
    else:
        device = 'cpu' if mode == 'cpu' else 'gpu:0'
    python = Path(override).expanduser().absolute() if override else runtime_path(device)
    if not python.is_file():
        raise RuntimeError(f'Isolated OCR Python not found: {python}')
    return python, device, mode == 'auto' and not override


def recognition_python() -> Path:
    return runtime_choice()[0]


def worker_environment(python: Path, device=None) -> dict:
    if device is None:
        device = runtime_choice()[1]
    env = os.environ.copy()
    for key in ('PYTHONHOME', 'PYTHONPATH', 'VIRTUAL_ENV', 'CONDA_PREFIX', 'CONDA_DEFAULT_ENV'):
        env.pop(key, None)
    old_prefix = os.path.normcase(os.path.abspath(sys.prefix))
    isolated_prefix = sys.prefix != sys.base_prefix or bool(os.environ.get('CONDA_PREFIX'))
    clean = []
    for entry in env.get('PATH', '').split(os.pathsep):
        if not entry:
            continue
        normalized = os.path.normcase(os.path.abspath(entry))
        if isolated_prefix and (normalized == old_prefix or normalized.startswith(old_prefix + os.sep)):
            continue
        if any(token in normalized.lower() for token in ('site-packages', 'cuda\\v', 'cuda/v')):
            continue
        clean.append(entry)
    env['PATH'] = os.pathsep.join([str(python.parent), *clean])
    env['PYTHONNOUSERSITE'] = '1'
    env['PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK'] = 'True'
    env['EYRES_PADDLE_DEVICE'] = device
    if device == 'cpu':
        env['CUDA_VISIBLE_DEVICES'] = ''
    else:
        # Inherit deliberate device selection, but don't carry the CPU worker's mask.
        if not env.get('CUDA_VISIBLE_DEVICES'):
            env.pop('CUDA_VISIBLE_DEVICES', None)
    return env


class RecognitionResult:
    def __init__(self, record, image):
        self.record = record
        self.image = image
        self.json_bytes = json.dumps(record, ensure_ascii=False).encode('utf-8')

    @property
    def image_bytes(self):
        # Lightweight preview, generated only for the selected candidate.
        import cv2
        fields = self.record.get('res', self.record)
        text = str(fields.get('rec_text', '')).encode('ascii', errors='replace').decode('ascii')
        canvas = cv2.copyMakeBorder(self.image, 0, 28, 0, 0, cv2.BORDER_CONSTANT, value=(255,255,255))
        cv2.putText(canvas, text, (4, canvas.shape[0]-8), cv2.FONT_HERSHEY_SIMPLEX, .55, (0,0,0), 1, cv2.LINE_AA)
        ok, data = cv2.imencode('.jpg', canvas)
        if not ok:
            raise OSError('Could not encode OCR preview')
        return data.tobytes()

    def save_to_json(self, save_path):
        Path(save_path).write_bytes(self.json_bytes)

    def save_to_img(self, save_path):
        Path(save_path).write_bytes(self.image_bytes)


class RecognitionSession:
    def __init__(self, log=print):
        self.log = log
        self.process = self.log_stream = self.directory = None
        self.python, self.device, self.auto_fallback = runtime_choice()
        self.devices_used = set()
        self._start()

    def _start(self):
        try:
            self.directory = Path(tempfile.mkdtemp(prefix='eyres_paddle_'))
            self.log_path = self.directory / 'runtime.log'
            self.log_stream = self.log_path.open('wb')
            self.process = subprocess.Popen(
                [str(self.python), '-I', '-u', str(Path(__file__).with_name('paddle_worker.py')), str(self.directory)],
                stdin=subprocess.DEVNULL, stdout=self.log_stream, stderr=subprocess.STDOUT,
                cwd=str(self.directory), env=worker_environment(self.python, self.device),
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            self.log(f'Isolated Paddle {self.device} process started: {self.python}')
        except BaseException:
            self.close()
            raise

    def _diagnostics(self):
        try:
            with self.log_path.open('rb') as stream:
                stream.seek(0, 2)
                stream.seek(max(0, stream.tell() - 6000))
                return stream.read().decode('utf-8', errors='replace')
        except OSError:
            return ''

    def request(self, operation, model, arrays=None, timeout=600):
        try:
            return self._request(operation, model, arrays, timeout)
        except (RuntimeError, TimeoutError) as exc:
            if not (self.auto_fallback and self.device == 'gpu:0' and runtime_path('cpu').is_file()):
                raise
            self.log(f'Paddle GPU request failed; retrying in isolated CPU runtime: {exc}')
            self.close()
            self.python, self.device = runtime_path('cpu'), 'cpu'
            self._start()
            return self._request(operation, model, arrays, timeout)

    def _request(self, operation, model, arrays, timeout):
        if self.process is None or self.process.poll() is not None:
            raise RuntimeError('Paddle worker is not running. ' + self._diagnostics())
        job = self.directory / uuid.uuid4().hex
        job.mkdir()
        try:
            count = len(arrays) if arrays is not None else 0
            batch_size = min(count or 1, 8 if self.device == 'gpu:0' else 4)
            if arrays is not None:
                np.savez(job / 'input.npz', *(np.ascontiguousarray(a) for a in arrays))
            temporary = job / 'request.tmp'
            temporary.write_text(json.dumps({'operation': operation, 'model': model, 'count': count, 'batch_size': batch_size}), encoding='utf-8')
            temporary.replace(job / 'request.json')
            response = job / 'response.json'
            deadline = time.monotonic() + timeout
            while not response.exists():
                if self.process.poll() is not None:
                    raise RuntimeError(f'Paddle worker exited ({self.process.returncode}).\n{self._diagnostics()}')
                if time.monotonic() >= deadline:
                    detail = self._diagnostics()
                    self.close()
                    raise TimeoutError(f'Paddle {operation} timed out for {model}.\n{detail}')
                time.sleep(.005)
            payload = json.loads(response.read_text(encoding='utf-8'))
            if not payload.get('ok'):
                raise RuntimeError(f'Isolated Paddle {operation} failed for {model}.\n{payload.get("error", "Unknown error")}\n{self._diagnostics()}')
            if operation == 'predict':
                records = payload['results']
                if len(records) != count:
                    raise RuntimeError('Incorrect recognition result count')
                self.devices_used.add(self.device)
                return [RecognitionResult(record, array) for record, array in zip(records, arrays)]
            return payload
        finally:
            shutil.rmtree(job, ignore_errors=True)

    def model(self, name):
        self.request('load', name)
        return RecognitionModel(self, name)

    def close(self):
        """Stop the actual worker before removing its Windows log and cwd."""
        logger = logging.getLogger(__name__)
        process, stream, directory = self.process, self.log_stream, self.directory
        self.process = self.log_stream = self.directory = None
        if directory is not None:
            try:
                (directory / 'shutdown.request').touch()
            except OSError:
                logger.warning('Could not signal Paddle shutdown', exc_info=True)
        stopped = True
        if process is not None:
            try:
                # Normal exit lets the venv launcher and its Python child exit.
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    if os.name == 'nt' and process.poll() is None:
                        # A venv launcher may have its own Python child on Windows.
                        subprocess.run(
                            ['taskkill', '/PID', str(process.pid), '/T', '/F'],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            timeout=5, check=False,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                        )
                    if process.poll() is None:
                        process.kill()
                    process.wait(timeout=5)
                except (OSError, subprocess.SubprocessError):
                    logger.warning('Paddle process shutdown incomplete', exc_info=True)
            except OSError:
                logger.warning('Could not wait for Paddle process', exc_info=True)
            stopped = process.poll() is not None
        if stream is not None:
            try:
                stream.close()
            except OSError:
                logger.warning('Could not close Paddle log stream', exc_info=True)
        if directory is not None and stopped:
            # Test the log first: if a descendant still has it open, keep the
            # shutdown marker available until that worker has exited.
            for attempt in range(6):
                try:
                    (directory / 'runtime.log').unlink(missing_ok=True)
                    shutil.rmtree(directory)
                    break
                except FileNotFoundError:
                    if not directory.exists():
                        break
                except OSError:
                    pass
                if attempt < 5:
                    time.sleep(.1 * (attempt + 1))
            if directory.exists():
                logger.warning('Paddle temporary directory still in use; cleanup deferred: %s', directory)
        elif directory is not None:
            logger.warning('Paddle temporary directory retained because worker is still running: %s', directory)


class RecognitionModel:
    def __init__(self, session, name):
        self.session = session
        self.name = name

    def predict(self, input):
        if isinstance(input, (str, Path)):
            import cv2
            array = cv2.imdecode(np.fromfile(str(input), dtype=np.uint8), cv2.IMREAD_COLOR)
            if array is None:
                raise OSError(f'Cannot read recognition input: {input}')
            input = array
        arrays = input if isinstance(input, (list, tuple)) else [input]
        if not arrays:
            return []
        results = []
        for start in range(0, len(arrays), 8):
            results.extend(self.session.request('predict', self.name, arrays[start:start+8], timeout=180))
        return results
