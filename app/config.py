"""Application settings, loaded from the .env file in the project root
(or from real environment variables, e.g. inside Docker).

Required:  DB_HOST (host:port), DB_USER, DB_PASSWORD, DB_NAME
Optional:
  SCANNER_IP         printer address (default 192.168.1.25)
  SHARE_PATH         the scans folder as people see it (default \\\\MCRAIDFACE\\Storage\\PictureScan-Scans)
  STORAGE_ROOT       where that folder is on *this* machine's disk; defaults to SHARE_PATH.
                     In Docker it is the mount point, /scans.
  APP_PORT           web port (default 8000)
  PICTURESCAN_HOST   127.0.0.1 = this PC only, 0.0.0.0 = whole network
  ODBC_DRIVER        default "ODBC Driver 18 for SQL Server"
"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _env(*names: str, default: str = "") -> str:
    for n in names:
        v = os.getenv(n, "").strip()
        if v:
            return v
    return default


_scanner = _env("SCANNER_URL", "SCANNER_IP", default="192.168.1.25")
SCANNER_URL = (_scanner if "://" in _scanner else f"http://{_scanner}").rstrip("/")

SHARE_PATH = _env("SHARE_PATH", default=r"\\MCRAIDFACE\Storage\PictureScan-Scans").rstrip("\\/")
STORAGE_ROOT = Path(_env("STORAGE_ROOT", default=SHARE_PATH))

# Local working area: full-bed scans waiting to be reviewed, and thumbnails.
DATA_DIR = Path(_env("DATA_DIR", default=str(ROOT / "data")))
CACHE_DIR = DATA_DIR / "cache"
THUMB_DIR = DATA_DIR / "thumbs"

DB_HOST = _env("DB_HOST")
DB_USER = _env("DB_USER")
DB_PASSWORD = os.getenv("DB_PASSWORD", "")
DB_NAME = _env("DB_NAME")
ODBC_DRIVER = _env("ODBC_DRIVER", default="ODBC Driver 18 for SQL Server")

APP_HOST = _env("PICTURESCAN_HOST", default="127.0.0.1")
APP_PORT = int(_env("APP_PORT", "PICTURESCAN_PORT", default="8000"))

ALLOWED_DPI = (300, 600)
DEFAULT_DPI = 300
JPEG_QUALITY = 92

for d in (CACHE_DIR, THUMB_DIR):
    d.mkdir(parents=True, exist_ok=True)
