"""PictureScan web app: scan -> auto-crop -> name & date -> save to the share."""
from __future__ import annotations

import io
import json
import logging
from collections import OrderedDict
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from threading import Lock

import cv2
import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from . import config, storage
from .cropper import detect_photos, extract, order_quad
from .db import Photo, Scan, SessionLocal, init_db
from .metadata import TakenDate, build_exif, parse_taken
from .scanner import EsclScanner, ScannerBusy, ScannerError

log = logging.getLogger("picturescan")
WEB_DIR = Path(__file__).parent / "web"
scanner = EsclScanner(config.SCANNER_URL)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="PictureScan", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")


# ---------------------------------------------------------------- helpers --

def _read_image(path: Path) -> np.ndarray:
    """cv2.imread can't open some UNC / non-ASCII paths; decode from bytes."""
    img = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise HTTPException(500, f"Could not read image {path}")
    return img


class _ScanImageCache:
    """Keeps the last couple of decoded full-bed scans in memory."""

    def __init__(self, size: int = 2):
        self.size, self.items, self.lock = size, OrderedDict(), Lock()

    def get(self, scan: Scan) -> np.ndarray:
        with self.lock:
            if scan.id in self.items:
                self.items.move_to_end(scan.id)
                return self.items[scan.id]
        local = config.CACHE_DIR / f"scan_{scan.id}.jpg"
        if local.exists():
            img = _read_image(local)
        elif scan.original_path and storage.from_rel(scan.original_path).exists():
            img = _read_image(storage.from_rel(scan.original_path))
        else:
            raise HTTPException(410, "The original scan for this photo is no longer available.")
        with self.lock:
            self.items[scan.id] = img
            while len(self.items) > self.size:
                self.items.popitem(last=False)
        return img

    def drop(self, scan_id: int) -> None:
        with self.lock:
            self.items.pop(scan_id, None)


scan_images = _ScanImageCache()


def _jpeg(img: np.ndarray, quality: int = 85) -> bytes:
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return buf.tobytes()


def _fit(img: np.ndarray, max_side: int) -> np.ndarray:
    h, w = img.shape[:2]
    s = max_side / max(h, w)
    return cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s < 1 else img


def _taken(photo: Photo) -> TakenDate | None:
    if photo.taken_date and photo.taken_precision:
        return TakenDate(photo.taken_date, photo.taken_precision)
    return None


def _default_name(photo: Photo, scan: Scan) -> str:
    return f"Untitled {scan.scanned_at:%H%M} - {photo.position}"


def _render(photo: Photo, scan: Scan) -> tuple[bytes, int, int]:
    """Full-resolution JPEG of one photo, with EXIF."""
    out = extract(scan_images.get(scan), json.loads(photo.quad), photo.rotation)
    pil = Image.fromarray(cv2.cvtColor(out, cv2.COLOR_BGR2RGB))
    if scan.color == "gray":
        pil = pil.convert("L")
    exif = build_exif(title=photo.name, taken=_taken(photo), scanned_at=scan.scanned_at,
                      dpi=scan.dpi, width=pil.width, height=pil.height)
    buf = io.BytesIO()
    pil.save(buf, "JPEG", quality=config.JPEG_QUALITY, subsampling=0,
             dpi=(scan.dpi, scan.dpi), exif=exif)
    return buf.getvalue(), pil.width, pil.height


def _write_photo(photo: Photo, scan: Scan) -> None:
    """(Re)write a photo's file on the share, renaming it if its name changed."""
    if not scan.original_path:
        dst = storage.originals_dir(scan.scanned_at) / f"scan_{scan.scanned_at:%Y%m%d_%H%M%S}.jpg"
        storage.copy_atomic(config.CACHE_DIR / f"scan_{scan.id}.jpg", dst)
        scan.original_path = storage.to_rel(dst)

    data, w, h = _render(photo, scan)
    old = storage.from_rel(photo.file_path) if photo.file_path else None
    stem = storage.safe_name(photo.name or "") or _default_name(photo, scan)
    path = storage.unique_path(storage.day_dir(scan.scanned_at), stem, current=old)
    storage.write_atomic(path, data)
    if old and old.exists() and old.resolve() != path.resolve():
        old.unlink()
    photo.file_path, photo.width, photo.height = storage.to_rel(path), w, h
    photo.status, photo.saved_at = "saved", datetime.now()


def _set_taken(photo: Photo, text: str | None) -> None:
    t = parse_taken(text)  # ValueError -> caller
    photo.taken_date = t.value if t else None
    photo.taken_precision = t.precision if t else None


# ----------------------------------------------------------------- schemas --

class PhotoOut(BaseModel):
    id: int
    scan_id: int
    position: int
    quad: list[list[float]]
    rotation: int
    auto_detected: bool
    name: str | None
    taken: str | None
    taken_label: str | None
    status: str
    file_path: str | None
    width: int | None
    height: int | None
    scanned_at: datetime


class ScanOut(BaseModel):
    id: int
    scanned_at: datetime
    dpi: int
    color: str
    width: int
    height: int
    status: str
    photos: list[PhotoOut]


def photo_out(p: Photo, scan: Scan | None = None) -> PhotoOut:
    scan = scan or p.scan
    t = _taken(p)
    return PhotoOut(id=p.id, scan_id=p.scan_id, position=p.position, quad=json.loads(p.quad),
                    rotation=p.rotation, auto_detected=p.auto_detected, name=p.name,
                    taken=t.text if t else None, taken_label=t.label if t else None,
                    status=p.status, file_path=storage.display_path(p.file_path), width=p.width, height=p.height,
                    scanned_at=scan.scanned_at)


def scan_out(s: Scan) -> ScanOut:
    return ScanOut(id=s.id, scanned_at=s.scanned_at, dpi=s.dpi, color=s.color, width=s.width,
                   height=s.height, status=s.status, photos=[photo_out(p, s) for p in s.photos])


class ScanRequest(BaseModel):
    dpi: int = config.DEFAULT_DPI
    color: str = Field("color", pattern="^(color|gray)$")


class PhotoUpdate(BaseModel):
    name: str | None = None
    taken: str | None = None
    rotation: int | None = None
    quad: list[list[float]] | None = None


class SaveItem(PhotoUpdate):
    id: int


class SaveRequest(BaseModel):
    photos: list[SaveItem]


class AddPhoto(BaseModel):
    quad: list[list[float]]


def _get_scan(db: Session, scan_id: int) -> Scan:
    s = db.get(Scan, scan_id, options=[selectinload(Scan.photos)])
    if not s:
        raise HTTPException(404, "Scan not found.")
    return s


def _get_photo(db: Session, photo_id: int) -> Photo:
    p = db.get(Photo, photo_id)
    if not p:
        raise HTTPException(404, "Photo not found.")
    return p


def _clean_quad(quad, scan: Scan) -> str:
    if len(quad) != 4:
        raise HTTPException(422, "A crop needs exactly 4 corners.")
    q = order_quad(np.clip(np.asarray(quad, np.float32), 0, [scan.width - 1, scan.height - 1]))
    sides = [np.linalg.norm(q[i] - q[(i + 1) % 4]) for i in range(4)]
    if min(sides) < 0.25 * scan.dpi:
        raise HTTPException(422, "That box is too small. Drag a bigger box around the photo.")
    return json.dumps([[round(float(x), 1), round(float(y), 1)] for x, y in q])


def _apply_update(p: Photo, scan: Scan, u: PhotoUpdate, fields: set[str]) -> None:
    if "name" in fields:
        p.name = (u.name or "").strip() or None
    if "taken" in fields:
        _set_taken(p, u.taken)
    if "rotation" in fields and u.rotation is not None:
        p.rotation = u.rotation % 360 // 90 * 90
    if "quad" in fields and u.quad is not None:
        p.quad = _clean_quad(u.quad, scan)


def _create_scan(db: Session, jpeg: bytes, dpi: int, color: str) -> Scan:
    img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise HTTPException(422, "That file isn't an image I can read.")
    h, w = img.shape[:2]
    scan = Scan(scanned_at=datetime.now().replace(microsecond=0), dpi=dpi, color=color,
                width=w, height=h, status="review")
    db.add(scan)
    db.flush()
    (config.CACHE_DIR / f"scan_{scan.id}.jpg").write_bytes(jpeg)
    for i, quad in enumerate(detect_photos(img, dpi), start=1):
        scan.photos.append(Photo(position=i, quad=json.dumps(quad), auto_detected=True))
    db.commit()
    return _get_scan(db, scan.id)


# ------------------------------------------------------------------ routes --

@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html")


@app.get("/api/health")
def health():
    """Cheap liveness check for Docker (no scanner or network-folder calls)."""
    return {"ok": True}


@app.get("/api/status")
def status():
    s = scanner.status()
    return {"scanner": {"online": s.online, "state": s.state, "model": s.model, "busy": scanner.busy},
            "storage": {"ok": storage.storage_available(), "root": config.SHARE_PATH}}


@app.post("/api/scans", response_model=ScanOut)
def new_scan(req: ScanRequest):
    if req.dpi not in config.ALLOWED_DPI:
        raise HTTPException(422, f"Resolution must be one of {config.ALLOWED_DPI}.")
    try:
        jpeg = scanner.scan(req.dpi, req.color)
    except ScannerBusy as e:
        raise HTTPException(409, str(e))
    except ScannerError as e:
        raise HTTPException(502, str(e))
    with SessionLocal() as db:
        return scan_out(_create_scan(db, jpeg, req.dpi, req.color))


@app.post("/api/scans/import", response_model=ScanOut)
def import_scan(file: UploadFile = File(...), dpi: int = Form(config.DEFAULT_DPI)):
    """Use an existing flatbed scan image instead of the scanner."""
    with SessionLocal() as db:
        return scan_out(_create_scan(db, file.file.read(), dpi, "color"))


@app.get("/api/scans/current", response_model=ScanOut | None)
def current_scan():
    """The most recent scan still being reviewed, so a page reload resumes it."""
    with SessionLocal() as db:
        s = db.scalars(select(Scan).where(Scan.status == "review")
                       .order_by(Scan.id.desc()).limit(1)).first()
        return scan_out(_get_scan(db, s.id)) if s else None


@app.get("/api/scans/{scan_id}", response_model=ScanOut)
def get_scan(scan_id: int):
    with SessionLocal() as db:
        return scan_out(_get_scan(db, scan_id))


@app.get("/api/scans/{scan_id}/image")
def scan_image(scan_id: int, max: int = 1600):
    max = int(np.clip(max, 200, 3000))
    cached = config.THUMB_DIR / f"scan_{scan_id}_{max}.jpg"
    if not cached.exists():
        with SessionLocal() as db:
            img = scan_images.get(_get_scan(db, scan_id))
        storage.write_atomic(cached, _jpeg(_fit(img, max)))
    return FileResponse(cached, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})


@app.post("/api/scans/{scan_id}/photos", response_model=PhotoOut)
def add_photo(scan_id: int, body: AddPhoto):
    with SessionLocal() as db:
        scan = _get_scan(db, scan_id)
        pos = max((p.position for p in scan.photos), default=0) + 1
        p = Photo(position=pos, quad=_clean_quad(body.quad, scan), auto_detected=False)
        scan.photos.append(p)
        db.commit()
        return photo_out(p, scan)


@app.post("/api/scans/{scan_id}/save", response_model=ScanOut)
def save_scan(scan_id: int, body: SaveRequest):
    if not storage.storage_available():
        raise HTTPException(503, f"Can't reach the network folder {config.SHARE_PATH}.")
    with SessionLocal() as db:
        scan = _get_scan(db, scan_id)
        by_id = {p.id: p for p in scan.photos}
        errors = {}
        for item in body.photos:
            p = by_id.get(item.id)
            if not p:
                raise HTTPException(404, f"Photo {item.id} is not part of this scan.")
            try:
                _apply_update(p, scan, item, item.model_fields_set - {"id"})
            except ValueError as e:
                errors[item.id] = str(e)
        if errors:
            db.rollback()
            raise HTTPException(422, {"message": "Some dates need fixing.", "photos": errors})
        try:
            for p in scan.photos:
                _write_photo(p, scan)
        except OSError as e:
            db.commit()  # keep what was written
            raise HTTPException(503, f"Saving to the network folder failed: {e}")
        scan.status = "saved"
        db.commit()
        return scan_out(scan)


@app.post("/api/scans/{scan_id}/discard")
def discard_scan(scan_id: int):
    with SessionLocal() as db:
        scan = _get_scan(db, scan_id)
        if any(p.status == "saved" for p in scan.photos):
            raise HTTPException(409, "Photos from this scan are already saved.")
        for p in list(scan.photos):
            db.delete(p)
        scan.status = "discarded"
        db.commit()
    scan_images.drop(scan_id)
    (config.CACHE_DIR / f"scan_{scan_id}.jpg").unlink(missing_ok=True)
    return {"ok": True}


@app.patch("/api/photos/{photo_id}", response_model=PhotoOut)
def update_photo(photo_id: int, body: PhotoUpdate):
    with SessionLocal() as db:
        p = _get_photo(db, photo_id)
        try:
            _apply_update(p, p.scan, body, body.model_fields_set)
        except ValueError as e:
            raise HTTPException(422, str(e))
        if p.status == "saved":
            try:
                _write_photo(p, p.scan)
            except OSError as e:
                raise HTTPException(503, f"Updating the file failed: {e}")
        db.commit()
        return photo_out(p)


@app.delete("/api/photos/{photo_id}")
def delete_photo(photo_id: int):
    with SessionLocal() as db:
        p = _get_photo(db, photo_id)
        if p.status == "saved":
            raise HTTPException(409, "Saved photos can't be removed here.")
        db.delete(p)
        db.commit()
    return {"ok": True}


@app.get("/api/photos/{photo_id}/image")
def photo_image(photo_id: int, max: int = 700, v: str = ""):
    max = int(np.clip(max, 100, 3000))
    with SessionLocal() as db:
        p = _get_photo(db, photo_id)
        src = storage.from_rel(p.file_path) if p.file_path else None
        if p.status == "saved" and src and src.exists():
            cached = config.THUMB_DIR / f"photo_{p.id}_{max}_{src.stat().st_mtime_ns}.jpg"
            if not cached.exists():
                storage.write_atomic(cached, _jpeg(_fit(_read_image(src), max)))
            return FileResponse(cached, media_type="image/jpeg",
                                headers={"Cache-Control": "max-age=86400"})
        img = extract(scan_images.get(p.scan), json.loads(p.quad), p.rotation)
    return Response(_jpeg(_fit(img, max)), media_type="image/jpeg",
                    headers={"Cache-Control": "no-cache"})


@app.get("/api/dates/parse")
def parse_date(q: str = ""):
    try:
        t = parse_taken(q)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "text": t.text if t else None, "label": t.label if t else None}


@app.get("/api/library")
def library(offset: int = 0, limit: int = 120, q: str = ""):
    with SessionLocal() as db:
        stmt = (select(Photo).join(Scan).where(Photo.status == "saved")
                .options(selectinload(Photo.scan))
                .order_by(Scan.scanned_at.desc(), Photo.position))
        if q.strip():
            stmt = stmt.where(Photo.name.contains(q.strip()))
        rows = db.scalars(stmt.offset(offset).limit(min(limit, 500))).all()
        return {"photos": [photo_out(p) for p in rows], "has_more": len(rows) == min(limit, 500)}
