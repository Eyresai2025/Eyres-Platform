"""Apply the documented OCR sidebar registration to ui/qt6/shell.py.
Run from the Eyres project root. Creates a backup and refuses duplicate patching."""
from pathlib import Path
import shutil

path = Path('ui/qt6/shell.py')
if not path.exists():
    raise SystemExit('Run this script from the Eyres project root (ui/qt6/shell.py not found).')
s = path.read_text(encoding='utf-8')
if 'PageSpec("ocr", "OCR Inspection"' in s or '"ocr": ("pages.ocr.page_qt6"' in s:
    raise SystemExit('OCR registration appears to already exist. No changes made.')
backup = path.with_name('shell.py.before_ocr.bak')
shutil.copy2(path, backup)
old = '    PageSpec("live", "Live", "Run camera inference, review inspection results and monitor the active inspection session", "live", "live"),\n'
new = old + '    PageSpec("ocr", "OCR Inspection", "Detect, recognize and review text from images", "annotation", "annotation"),\n'
if old not in s:
    raise SystemExit('Could not find the expected Live PageSpec. Backup was not created and file was not changed.')
s = s.replace(old, new, 1)
old_loader = '    "live": ("pages.live.page_qt6", "LivePageQt6", "live_page"),\n'
new_loader = old_loader + '    "ocr": ("pages.ocr.page_qt6", "OCRStudioPageQt6", "ocr_page"),\n'
if old_loader not in s:
    raise SystemExit('Could not find expected Live PAGE_LOADERS entry. Restore backup if needed.')
s = s.replace(old_loader, new_loader, 1)
old_attr = '        self.live_page = None\n'
new_attr = old_attr + '        self.ocr_page = None\n'
if old_attr not in s:
    raise SystemExit('Could not find live_page compatibility attribute.')
s = s.replace(old_attr, new_attr, 1)
path.write_text(s, encoding='utf-8')
print('OCR page registration applied. Backup:', backup)
