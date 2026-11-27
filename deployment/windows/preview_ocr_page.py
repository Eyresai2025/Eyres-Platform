"""Open the actual OCR page without login, database, PLC or cameras."""
from pathlib import Path
import sys
import os

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
if os.name == 'nt':
    import torch  # Preserve the platform's Torch-before-Qt ordering.
from PyQt6.QtWidgets import QApplication, QMainWindow
from pages.ocr.page_qt6 import OCRStudioPageQt6


def main():
    app = QApplication(sys.argv[:1])
    app.setStyle('Fusion')
    window = QMainWindow()
    window.setWindowTitle('EYRES — OCR workspace preview')
    page = OCRStudioPageQt6()
    window.setCentralWidget(page)
    window.resize(1440, 880)
    window.setStyleSheet('QMainWindow { background: #EDF2F8; }')
    app.aboutToQuit.connect(page.shutdown)
    window.show()
    if len(sys.argv) > 1:
        page.set_images([Path(arg) for arg in sys.argv[1:]])
    return app.exec()


if __name__ == '__main__':
    raise SystemExit(main())
