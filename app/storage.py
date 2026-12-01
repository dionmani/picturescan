"""Where files live on the network share.

    \\\\MCRAIDFACE\\Storage\\PictureScan-Scans\\
        2026\\
            2026-12-01\\
                Grandma at the beach.jpg
                Scan 2026-12-01 0930 - 2.jpg
                _originals\\scan_20261201_093012.jpg   (full flatbed, for re-cropping)
"""
from __future__ import annotations

import os
import re
import shutil
from datetime import datetime
from pathlib import Path

from .config import SHARE_PATH, STORAGE_ROOT

_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def day_dir(scanned_at: datetime) -> Path:
    return STORAGE_ROOT / f"{scanned_at:%Y}" / f"{scanned_at:%Y-%m-%d}"


def to_rel(path: Path) -> str:
    """What the database stores: the path inside the scans folder, e.g.
    '2026/2026-12-01/Grandma.jpg'.  Works the same on Windows and in Docker."""
    return path.relative_to(STORAGE_ROOT).as_posix()


def from_rel(rel: str) -> Path:
    return STORAGE_ROOT.joinpath(*rel.split("/"))


def display_path(rel: str | None) -> str | None:
    """The network path people recognise, e.g. \\\\MCRAIDFACE\\Storage\\...\\Grandma.jpg"""
    if not rel:
        return None
    sep = "\\" if SHARE_PATH.startswith("\\\\") else "/"
    return SHARE_PATH + sep + rel.replace("/", sep)


def originals_dir(scanned_at: datetime) -> Path:
    return day_dir(scanned_at) / "_originals"


def safe_name(name: str, max_len: int = 120) -> str:
    s = _BAD.sub("", name).strip().rstrip(". ")
    s = re.sub(r"\s+", " ", s)[:max_len].rstrip(". ")
    if not s or s.upper() in _RESERVED:
        return ""
    return s


def unique_path(folder: Path, stem: str, ext: str = ".jpg", current: Path | None = None) -> Path:
    """`folder/stem.jpg`, or `stem (2).jpg`, ... if taken (ignoring `current`)."""
    p = folder / f"{stem}{ext}"
    n = 2
    while p.exists() and (current is None or p.resolve() != current.resolve()):
        p = folder / f"{stem} ({n}){ext}"
        n += 1
    return p


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.part")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def copy_atomic(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.part")
    shutil.copyfile(src, tmp)
    os.replace(tmp, dst)


def storage_available() -> bool:
    try:
        STORAGE_ROOT.mkdir(parents=True, exist_ok=True)
        return os.access(STORAGE_ROOT, os.W_OK)
    except OSError:
        return False
