"""Shared configuration and small utilities used by proxy and admin."""

import os
import time
from pathlib import Path

CACHE_DIR = Path(os.environ.get("CACHE_DIR", "/cache"))
UPSTREAM = os.environ.get("UPSTREAM", "https://pypi.org").rstrip("/")
FILES_UPSTREAM = os.environ.get("FILES_UPSTREAM", "https://files.pythonhosted.org").rstrip("/")
INDEX_TTL = int(os.environ.get("INDEX_TTL", "600"))
PROXY_PORT = int(os.environ.get("PROXY_PORT", "8080"))
ADMIN_PORT = int(os.environ.get("ADMIN_PORT", "8090"))
# Outbound HTTP(S) proxy used to reach upstream PyPI.
# Example: PROXY=http://user:pass@proxy.example.com:3128
PROXY = os.environ.get("PROXY") or None
# Soft cap on cached files. 0 = no limit. When the cache exceeds this size,
# the oldest files (by mtime) are evicted until usage drops to 90% of the cap.
MAX_CACHE_MB = int(os.environ.get("MAX_CACHE_MB", "0"))

FILES_DIR = CACHE_DIR / "files"
INDEX_DIR = CACHE_DIR / "index"
START_TIME = time.time()


def ensure_dirs() -> None:
    FILES_DIR.mkdir(parents=True, exist_ok=True)
    INDEX_DIR.mkdir(parents=True, exist_ok=True)


def fmt_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def fmt_duration(seconds: float) -> str:
    seconds = int(seconds)
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m, _ = divmod(rem, 60)
    if d:
        return f"{d}d {h}h"
    if h:
        return f"{h}h {m}m"
    return f"{m}m"


_WHEEL_PLATFORM_BUCKETS = (
    ("manylinux", "manylinux"),
    ("musllinux", "musllinux"),
    ("macosx", "macOS"),
    ("win", "Windows"),
    ("any", "any"),
)


def parse_filename(filename: str):
    """Best-effort parse of a wheel or sdist name.

    Returns (kind, package, version, py_tag, platform_bucket) or None.
    Not strict against PEP 427 build-tag edge cases but good enough
    for aggregation in the dashboard.
    """
    if filename.endswith(".whl"):
        parts = filename[:-4].split("-")
        if len(parts) >= 5:
            plat = parts[-1]
            py = parts[-3]
            ver = parts[-4]
            name = "-".join(parts[:-4])
            bucket = next(
                (label for prefix, label in _WHEEL_PLATFORM_BUCKETS if prefix in plat),
                plat,
            )
            return ("wheel", name, ver, py, bucket)
        return None
    for suffix in (".tar.gz", ".tar.bz2", ".zip"):
        if filename.endswith(suffix):
            base = filename[: -len(suffix)]
            idx = base.rfind("-")
            if idx > 0:
                return ("sdist", base[:idx], base[idx + 1 :], None, None)
            return None
    return None
