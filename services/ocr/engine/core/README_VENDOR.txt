This package contains the user's supplied Generalized_OCR_Desktop V12 engine.
The OCR detection, recognition, orientation, crop cross-check, review flags,
reading grouping, and restitch algorithms are retained. Only absolute package
imports were converted to relative imports so the engine can live safely under
services.ocr.engine without creating a generic top-level `core` or `basenet`
package in EYRES.
