"""Parser process: reads a file on stdin, writes the extracted pages as JSON on stdout.

Untrusted files are parsed here so that a hostile or broken one can be stopped by a time or memory
limit without taking the worker down. The parent passes no secrets in the environment.
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict


def _limit_memory(megabytes: int) -> None:
    try:
        import resource  # not available on Windows, where only the time limit applies
    except ImportError:
        return
    size = megabytes * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (size, size))


def main() -> int:
    ext, max_pages, ocr_languages, memory_mb = sys.argv[1], int(sys.argv[2]), sys.argv[3], int(sys.argv[4])
    _limit_memory(memory_mb)
    from .extract import FileRejected, extract

    data = sys.stdin.buffer.read()
    try:
        out = {"pages": [asdict(p) for p in extract(ext, data, max_pages=max_pages, ocr_languages=ocr_languages)]}
    except FileRejected as exc:
        out = {"rejected": str(exc)}
    except MemoryError:
        out = {"rejected": "The file needs too much memory to read. Split it into smaller files."}
    except Exception as exc:  # noqa: BLE001
        out = {"error": f"{type(exc).__name__}: {exc}"[:1000]}
    sys.stdout.buffer.write(json.dumps(out).encode())
    return 0


if __name__ == "__main__":
    sys.exit(main())
