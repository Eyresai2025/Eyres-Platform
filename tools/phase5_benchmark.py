"""Offline lossless compression benchmark and read-only image retention inventory."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import tempfile
import time


def benchmark(image):
    import cv2
    import numpy as np
    rows = []
    for level in (0, 1, 3, 6):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'benchmark.png'
            start = time.perf_counter()
            if not cv2.imwrite(str(target), image, [cv2.IMWRITE_PNG_COMPRESSION, level]):
                raise RuntimeError('PNG write failed')
            write_ms = (time.perf_counter() - start) * 1000
            start = time.perf_counter()
            decoded = cv2.imread(str(target), cv2.IMREAD_UNCHANGED)
            read_ms = (time.perf_counter() - start) * 1000
            equal = decoded is not None and decoded.dtype == image.dtype and np.array_equal(image, decoded)
            if not equal:
                raise RuntimeError('Lossless verification failed')
            rows.append(dict(level=level, bytes=target.stat().st_size, write_ms=round(write_ms, 2), read_ms=round(read_ms, 2), pixel_exact=True))
    return rows


def inventory(root, days, now=None):
    """Report candidate age/size only; never delete, open or follow links."""
    root = Path(root)
    if not root.is_dir() or root.is_symlink() or days <= 0:
        raise ValueError('A real directory and positive retention age are required')
    cutoff = (time.time() if now is None else now) - days * 86400
    count = size = old_count = old_size = errors = 0
    def onerror(exc):
        nonlocal errors
        errors += 1
    for folder, dirs, files in os.walk(root, followlinks=False, onerror=onerror):
        dirs[:] = [d for d in dirs if not (Path(folder)/d).is_symlink() and d.lower() not in {'inspection_outbox','audit','backups','logs'}]
        for name in files:
            p = Path(folder)/name
            if p.suffix.lower() not in {'.png','.tif','.tiff','.bmp','.jpg','.jpeg'} or p.is_symlink():
                continue
            try:
                st = p.stat()
                if not p.is_file(): continue
            except OSError:
                errors += 1
                continue
            count += 1; size += st.st_size
            if st.st_mtime < cutoff:
                old_count += 1; old_size += st.st_size
    return dict(images=count, bytes=size, older_than_days=days, candidate_images=old_count, candidate_bytes=old_size, scan_errors=errors, mode='report_only')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    b = sub.add_parser('benchmark'); b.add_argument('--image')
    r = sub.add_parser('inventory'); r.add_argument('root'); r.add_argument('--days', type=int, default=30)
    args = parser.parse_args()
    if args.command == 'inventory':
        result = inventory(args.root,args.days)
    else:
        import cv2
        import numpy as np
        if args.image:
            image = cv2.imread(args.image, cv2.IMREAD_UNCHANGED)
            if image is None: raise ValueError('Unable to read input image')
        else:
            rng = np.random.default_rng(42)
            image = rng.integers(0, 256, (2048, 2048), dtype=np.uint8)
        result = {'shape':list(image.shape),'dtype':str(image.dtype),'source':'provided' if args.image else 'synthetic random Mono8','raw_bytes':image.nbytes,'results':benchmark(image)}
    print(json.dumps(result, indent=2))

if __name__ == '__main__':
    main()
