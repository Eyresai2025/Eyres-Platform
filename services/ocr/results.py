from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def read_run_results(output_dir: Path, meta: dict[str, Any] | None = None) -> dict[str, Any]:
    """Read the V12 readings sidecar without changing or correcting OCR text."""
    output_dir = Path(output_dir)
    readings_path = output_dir / "readings.json"
    all_items: list[dict[str, Any]] = []

    if readings_path.is_file():
        payload = json.loads(readings_path.read_text(encoding="utf-8"))
        if isinstance(payload, list):
            all_items = [item for item in payload if isinstance(item, dict)]

    visible = [
        item for item in all_items
        if str(item.get("text") or "").strip() and item.get("display", True)
    ]

    if not all_items:
        # Compatibility fallback for older output folders that only contain
        # PaddleOCR's per-crop JSON files.
        output_json = output_dir / "cropped_boxes" / "output"
        if output_json.is_dir():
            for path in sorted(output_json.glob("*_ocr.json")):
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    fields = data.get("res", data) if isinstance(data, dict) else {}
                    text = str(fields.get("rec_text") or "").strip()
                    if text:
                        visible.append({
                            "text": text,
                            "confidence": float(fields.get("rec_score") or 0.0),
                            "review_required": True,
                            "review_reason": "Legacy result has no V12 verification sidecar",
                            "source": "Recognition JSON fallback",
                            "display": True,
                        })
                except (OSError, ValueError, TypeError):
                    continue

    manifest_path = output_dir / "run_manifest.json"
    if meta is None and manifest_path.is_file():
        try:
            meta = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
    meta = meta or {}

    crops = int(meta.get("crops") or 0)
    workbook = output_dir / "stitched" / "stitched_output.xlsx"
    return {
        "readings": visible,
        "all_readings": all_items,
        "crop_count": crops,
        "review_count": sum(bool(item.get("review_required")) for item in visible),
        "output_dir": str(output_dir),
        "workbook_path": str(workbook) if workbook.is_file() else "",
        "annotated_image_path": str(output_dir / "annotated_full_image.jpg"),
        "meta": meta,
    }


def write_candidate_workbook(output_dir: Path, result: dict[str, Any]) -> Path:
    """Export exactly the displayed candidates, including direct ROI readings.

    The legacy stitched workbook remains available separately. Text cells are
    explicitly strings, so OCR values cannot become spreadsheet formulas.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import get_column_letter

    path = Path(output_dir) / 'recognition_results.xlsx'
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = 'OCR candidates'
    headers = ['Image', 'ROI', 'Recognized text', 'Confidence', 'Status', 'Source', 'Review reason']
    sheet.append(headers)
    for cell in sheet[1]:
        cell.fill = PatternFill('solid', fgColor='173B70')
        cell.font = Font(color='FFFFFF', bold=True)
    for item in result.get('readings', []):
        try:
            confidence = float(item.get('confidence'))
        except (TypeError, ValueError):
            confidence = None
        values = [result.get('image_name', ''), str(item.get('roi_id', '')), str(item.get('text') or ''), confidence,
                  'Review' if item.get('review_required') else 'Candidate', str(item.get('source') or ''), str(item.get('review_reason') or '')]
        sheet.append(values)
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = 's'
            cell.alignment = Alignment(vertical='top', wrap_text=True)
        sheet.cell(sheet.max_row, 4).number_format = '0.0%'
    for i, width in enumerate((34, 9, 38, 14, 15, 32, 62), 1):
        sheet.column_dimensions[get_column_letter(i)].width = width
    sheet.freeze_panes = 'A2'
    sheet.auto_filter.ref = sheet.dimensions
    notes = workbook.create_sheet('Notes')
    notes.append(['Recognition candidates are not verified ground truth. Review against the image.'])
    notes.column_dimensions['A'].width = 95
    workbook.save(path)
    return path
