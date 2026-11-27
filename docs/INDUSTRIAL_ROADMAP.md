# Release verification and next refactor

1. Verify the shared shell and login on Windows at all target resolutions and
   DPI scales; complete the matrix in `RESPONSIVE_QA.md`.
2. Inspect high-density live, annotation, measurement, training, PLC and
   administration pages; reflow their internal layouts where scrolling alone
   does not provide a suitable operator workflow.
3. Validate each hardware-backed workflow with the actual SDKs, PLC, database
   and test images. Confirm no regression in OCR model reuse and logout.
4. Inventory legacy scripts/importers and deployment references before moving
   root modules or consolidating the legacy CRAFT checkpoint and demo data.
   Keep compatibility shims and verify the old entry points if migration is
   approved. No speculative source deletion is performed by this release.
