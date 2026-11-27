"""Tests use a FAKE Paddle API, never claim actual text-recognition accuracy."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import venv

import cv2
import numpy as np

from services.ocr.engine.core.paddle_bridge import RecognitionSession
from services.ocr.engine.core.generalized import GeneralizedOCRPipeline
from services.ocr.results import read_run_results, write_candidate_workbook

ROOT = Path(__file__).resolve().parents[1]


class OCRIsolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='eyres_test_')
        root = Path(cls.temp.name)
        # Isolated fake recognition API for exercising actual IPC without Paddle wheels.
        venv.EnvBuilder(system_site_packages=True, with_pip=False).create(root / 'venv')
        cls.python = root / 'venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
        site = Path(subprocess.check_output([str(cls.python), '-c', 'import sysconfig; print(sysconfig.get_path("purelib"))'], text=True).strip())
        site.mkdir(parents=True, exist_ok=True)
        # This test-only venv may be created from another virtual environment.
        import sysconfig
        (site / "test_dependencies.pth").write_text(sysconfig.get_path("purelib") + "\n", encoding="utf-8")
        (site / 'paddle.py').write_text('def set_device(device):\n    assert device == "cpu"\n', encoding='utf-8')
        (site / 'paddleocr.py').write_text('''import json
from pathlib import Path
import cv2
class Result:
    def __init__(self, image): self.image=image
    def save_to_json(self, save_path):
        Path(save_path).write_text(json.dumps({'res':{'rec_text':'TEST-ONLY','rec_score':float(self.image[0,0,0])/255}}), encoding='utf-8')
    def save_to_img(self, save_path):
        Path(save_path).write_bytes(cv2.imencode('.jpg',self.image)[1].tobytes())
class TextRecognition:
    def __init__(self,model_name,device,enable_mkldnn):
        if model_name=='invalid': raise ValueError('intentional model failure')
        assert device=='cpu' and enable_mkldnn is False
    def predict(self,input,batch_size=1):
        assert isinstance(input, list)
        for image in input:
            yield Result(image)
''', encoding='utf-8')
        cls.env = patch.dict(os.environ, {'EYRES_OCR_PYTHON': str(cls.python), 'EYRES_OCR_DEVICE': 'cpu'})
        cls.env.start()

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.temp.cleanup()

    def test_worker_load_predict_failure_and_cleanup(self):
        session = RecognitionSession(log=lambda _: None)
        process = session.process
        directory = session.directory
        try:
            model = session.model('test')
            result = model.predict(np.full((20, 40, 3), 255, np.uint8))[0]
            self.assertEqual(json.loads(result.json_bytes)['res']['rec_text'], 'TEST-ONLY')
            self.assertTrue(result.image_bytes.startswith(b'\xff\xd8'))
            batch = model.predict([np.full((20, 40+i, 3), i, np.uint8) for i in range(8)])
            self.assertEqual(len(batch), 8)
            self.assertEqual([r.image.shape[1] for r in batch], list(range(40,48)))
            self.assertEqual(session.devices_used, {'cpu'})
            self.assertEqual([round(r.record['res']['rec_score']*255) for r in batch], list(range(8)))
            with self.assertRaisesRegex(RuntimeError, 'intentional model failure'):
                session.model('invalid')
            self.assertEqual(len(model.predict(np.zeros((20, 40, 3), np.uint8))), 1)
            self.assertNotIn('paddle', sys.modules)
        finally:
            session.close()
        self.assertIsNotNone(process.poll())
        self.assertFalse(directory.exists())

    def test_auto_gpu_failure_uses_cpu_process(self):
        with patch.dict(os.environ, {'EYRES_OCR_DEVICE':'auto'}):
            os.environ.pop('EYRES_OCR_PYTHON', None)
            with patch('services.ocr.engine.core.paddle_bridge.runtime_path', return_value=self.python):
                messages = []
                session = RecognitionSession(log=messages.append)
                try:
                    self.assertEqual(session.device, 'gpu:0')
                    model = session.model('test')
                    self.assertEqual(session.device, 'cpu')
                    self.assertEqual(len(model.predict(np.zeros((20,40,3), np.uint8))), 1)
                    self.assertTrue(any('retrying in isolated CPU' in m for m in messages))
                finally:
                    session.close()

    def test_real_craft_with_mock_recognition_and_export(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            image = directory / 'sample.png'
            sample = np.full((100, 400, 3), 255, np.uint8)
            cv2.putText(sample, '195/60', (10, 75), cv2.FONT_HERSHEY_SIMPLEX, 2, (0, 0, 0), 3)
            cv2.imwrite(str(image), cv2.cvtColor(sample, cv2.COLOR_BGR2GRAY))
            pipeline = GeneralizedOCRPipeline(ROOT / 'services/ocr/engine', log=lambda _: None)
            try:
                output = directory / 'output'
                meta = pipeline.run(image, [(0, 0, 400, 100)], output, auto_rotate=False, save_debug=False)
                self.assertGreater(meta['crops'], 0)
                result = read_run_results(output, meta)
                self.assertTrue(result['readings'])
                self.assertTrue(all(r['text']=='TEST-ONLY' for r in result['readings']))
                self.assertTrue((output / 'stitched/stitched_output.xlsx').is_file())
                result['image_name'] = image.name
                book = write_candidate_workbook(output, result)
                self.assertTrue(book.is_file())
                from openpyxl import load_workbook
                sheet = load_workbook(book).active
                self.assertEqual(sheet['C2'].value, 'TEST-ONLY')
                result['readings'][0]['text'] = '=1+1'
                sheet = load_workbook(write_candidate_workbook(output, result)).active
                self.assertEqual(sheet['C2'].data_type, 's')
                existing_process = pipeline.recognition.process
                existing_detector = pipeline.net
                meta2 = pipeline.run(image, [(0,0,400,100)], directory / 'second', auto_rotate=True, save_debug=False)
                self.assertIs(pipeline.recognition.process, existing_process)
                self.assertIs(pipeline.net, existing_detector)
                self.assertEqual(meta2['paddle_devices_used'], ['cpu'])
            finally:
                pipeline.close()


if __name__ == '__main__':
    unittest.main()
