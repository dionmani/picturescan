"""Find each photo on a flatbed scan and cut it out straight.

The Brother lid is a clean white (~254 grey), so anything that differs from
it in Color or brightness, or that has a sharp edge, is foreground.  The exact
lid Color is measured on bare stretches of the bed edges.  Each blob that is
big enough becomes a rotated rectangle (quad); `extract()` warps that quad to
an upright image.
"""
from __future__ import annotations

import math

import cv2
import numpy as np

MIN_SIDE_IN = 0.75        # smallest photo side we will accept (inches)
FRAME_MARGIN_IN = 0.05    # dark scanner-frame shadow along the bed edges
DETECT_MAX_PX = 1200      # long side of the working image for detection
LID_TILE_IN = 0.5         # length of a bed-edge stretch that votes on the lid Color (inches)
LID_MIN_L = 225           # a bare-lid pixel is at least this light (Lab L, 0-255)...
LID_MAX_CHROMA = 12       # ...and this close to neutral (|a - 128| and |b - 128|)
LID_TILE_SHARE = 0.75     # share of such pixels that makes a stretch bare lid
LID_MIN_TILES = 3         # bare stretches needed before we trust them over the border median
WHITE_LID = (254.0, 128.0, 128.0)


def order_quad(pts) -> np.ndarray:
    """Return 4 points ordered top-left, top-right, bottom-right, bottom-left."""
    pts = np.asarray(pts, dtype=np.float32).reshape(4, 2)
    c = pts.mean(axis=0)
    ang = np.arctan2(pts[:, 1] - c[1], pts[:, 0] - c[0])
    pts = pts[np.argsort(ang)]  # clockwise on screen (y points down)
    start = int(np.argmin(pts.sum(axis=1)))
    return np.roll(pts, -start, axis=0)


def _background(img: np.ndarray, px_per_in: float) -> tuple[np.ndarray, float]:
    """Lid Color (Lab) and a foreground distance threshold, from the bed edges.

    Prints laid against the bed edges can cover half the border or more.  A
    plain median of the border then lands on photo pixels, the real lid reads
    as foreground and every print merges into one box.  So each edge band is cut
    into short stretches and only stretches that are mostly bright, neutral lid
    are sampled; one bare edge is enough.  Without enough of them, fall back to
    the border median, or to a white lid when that median is dark.
    """
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB).astype(np.float32)
    h, w = img.shape[:2]
    m = max(2, int(FRAME_MARGIN_IN * px_per_in))
    band = max(m + 2, int(0.3 * px_per_in))
    # Inside the frame margin only; clamped so tiny or thin images give empty
    # bands instead of negative indices that wrap around.
    y0, y1 = m, max(m, h - m)
    x0, x1 = m, max(m, w - m)
    # Top, bottom, left, right; each laid out with the bed edge along axis 1.
    bands = [lab[y0:min(band, y1), x0:x1], lab[max(y0, h - band):y1, x0:x1],
             lab[y0:y1, x0:min(band, x1)].transpose(1, 0, 2),
             lab[y0:y1, max(x0, w - band):x1].transpose(1, 0, 2)]

    tile = max(4, int(LID_TILE_IN * px_per_in))
    lid = []
    for b in bands:
        for t in np.array_split(b, max(1, b.shape[1] // tile), axis=1):
            px = t.reshape(-1, 3)
            if not len(px):
                continue
            bare = (px[:, 0] >= LID_MIN_L) & (np.abs(px[:, 1:] - 128) <= LID_MAX_CHROMA).all(axis=1)
            if bare.mean() >= LID_TILE_SHARE:
                lid.append(px[bare])

    if len(lid) >= LID_MIN_TILES:
        samples = np.concatenate(lid)
        bg = np.median(samples, axis=0)
    else:
        samples = np.concatenate([b.reshape(-1, 3) for b in bands])
        if not len(samples):  # too small to have a border: white lid, most tolerant threshold
            return np.array(WHITE_LID, dtype=np.float32), 40.0
        bg = np.median(samples, axis=0)
        if bg[0] < 180:  # border mostly covered by photos: assume white lid
            bg = np.array(WHITE_LID, dtype=np.float32)
    noise = float(np.median(np.sqrt((samples - bg) ** 2 @ np.array([1.0, 2.0, 2.0]))))
    return bg, float(np.clip(noise * 3 + 10, 12, 40))


def _foreground_mask(img: np.ndarray, px_per_in: float, bg: np.ndarray, thr: float,
                     frame: bool = True) -> np.ndarray:
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB).astype(np.float32)
    h, w = img.shape[:2]
    m = max(2, int(FRAME_MARGIN_IN * px_per_in)) if frame else 0
    diff = lab - bg
    dist = np.sqrt(diff[..., 0] ** 2 + 2.0 * diff[..., 1] ** 2 + 2.0 * diff[..., 2] ** 2)
    mask = (dist > thr).astype(np.uint8) * 255

    # Edges catch the paper edge of photos with white borders.
    gray = cv2.GaussianBlur(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (3, 3), 0)
    edges = cv2.Canny(gray, 25, 75)
    mask = cv2.bitwise_or(mask, edges)

    if m:  # ignore the scanner frame shadow
        mask[:m, :] = 0
        mask[h - m:, :] = 0
        mask[:, :m] = 0
        mask[:, w - m:] = 0

    k_close = max(3, int(0.06 * px_per_in)) | 1
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (k_close, k_close)))
    # Fill holes (light areas inside a photo).
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    filled = np.zeros_like(mask)
    cv2.drawContours(filled, contours, -1, 255, thickness=cv2.FILLED)
    # Remove thin spurs (dust trails, frame lines) that would stretch a box.
    k_open = max(3, int(0.12 * px_per_in)) | 1
    return cv2.morphologyEx(filled, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (k_open, k_open)))


def detect_photos(img: np.ndarray, dpi: int) -> list[list[list[float]]]:
    """Return a list of quads (4 [x, y] points, full-resolution pixels)."""
    h, w = img.shape[:2]
    scale = min(1.0, DETECT_MAX_PX / max(h, w))
    small = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else img
    ppi = dpi * scale

    bg, thr = _background(small, ppi)
    mask = _foreground_mask(small, ppi, bg, thr)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    min_side = MIN_SIDE_IN * ppi
    quads = []
    for c in contours:
        area = cv2.contourArea(c)
        if area < min_side * min_side:
            continue
        (cx, cy), (rw, rh), ang = cv2.minAreaRect(c)
        if min(rw, rh) < min_side or area / (rw * rh) < 0.5:
            continue
        rect = ((cx / scale, cy / scale), (rw / scale, rh / scale), ang)
        rect = _refine(img, rect, dpi, bg, thr)
        quads.append(order_quad(cv2.boxPoints(rect)))

    # Reading order: top-to-bottom rows, left-to-right within a row.
    row = 1.0 * dpi
    quads.sort(key=lambda q: (round(q[:, 1].min() / row), q[:, 0].min()))
    return [[[round(float(x), 1), round(float(y), 1)] for x, y in q] for q in quads]


def _refine(img: np.ndarray, rect, dpi: int, bg: np.ndarray, thr: float):
    """Recompute the rectangle at full resolution and pull it in slightly."""
    h, w = img.shape[:2]
    box = cv2.boxPoints(rect)
    pad = int(0.15 * dpi)
    x0, y0 = max(0, int(box[:, 0].min()) - pad), max(0, int(box[:, 1].min()) - pad)
    x1, y1 = min(w, int(box[:, 0].max()) + pad), min(h, int(box[:, 1].max()) + pad)
    roi = img[y0:y1, x0:x1]
    # Only the region inside the coarse box (grown a little) belongs to this photo.
    region = np.zeros(roi.shape[:2], np.uint8)
    grown = cv2.boxPoints(((rect[0][0] - x0, rect[0][1] - y0),
                           (rect[1][0] + pad, rect[1][1] + pad), rect[2]))
    cv2.fillPoly(region, [grown.astype(np.int32)], 255)
    # Re-apply the frame margin only where the ROI touches the bed edge.
    mask = _foreground_mask(roi, dpi, bg, thr, frame=False)
    m = max(2, int(FRAME_MARGIN_IN * dpi))
    if y0 < m:
        mask[:m - y0, :] = 0
    if x0 < m:
        mask[:, :m - x0] = 0
    if y1 > h - m:
        mask[mask.shape[0] - (y1 - (h - m)):, :] = 0
    if x1 > w - m:
        mask[:, mask.shape[1] - (x1 - (w - m)):] = 0
    mask = cv2.bitwise_and(mask, region)
    k = max(3, int(0.06 * dpi)) | 1
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
    cs, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if cs:
        c = max(cs, key=cv2.contourArea)
        (cx, cy), (rw, rh), ang = cv2.minAreaRect(c)
        # Accept only if it agrees with the coarse estimate.
        if abs(rw * rh - rect[1][0] * rect[1][1]) < 0.10 * rect[1][0] * rect[1][1]:
            rect = ((cx + x0, cy + y0), (rw, rh), ang)
    inset = max(2.0, dpi / 150)
    (cx, cy), (rw, rh), ang = rect
    return ((cx, cy), (max(1.0, rw - 2 * inset), max(1.0, rh - 2 * inset)), ang)


def extract(img: np.ndarray, quad, rotation: int = 0) -> np.ndarray:
    """Warp a quad to an upright rectangle, then rotate by 0/90/180/270."""
    q = order_quad(quad)
    tl, tr, br, bl = q
    wdt = int(round(max(np.linalg.norm(tr - tl), np.linalg.norm(br - bl))))
    hgt = int(round(max(np.linalg.norm(bl - tl), np.linalg.norm(br - tr))))
    wdt, hgt = max(wdt, 1), max(hgt, 1)
    dst = np.array([[0, 0], [wdt - 1, 0], [wdt - 1, hgt - 1], [0, hgt - 1]], dtype=np.float32)
    # Skip resampling when the box is axis-aligned (sharper result).
    if _is_axis_aligned(q):
        x0, y0 = int(round(tl[0])), int(round(tl[1]))
        out = img[max(0, y0):y0 + hgt, max(0, x0):x0 + wdt].copy()
    else:
        M = cv2.getPerspectiveTransform(q, dst)
        out = cv2.warpPerspective(img, M, (wdt, hgt), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    return rotate(out, rotation)


def _is_axis_aligned(q: np.ndarray) -> bool:
    tl, tr = q[0], q[1]
    return abs(math.degrees(math.atan2(tr[1] - tl[1], tr[0] - tl[0]))) < 0.05


def rotate(img: np.ndarray, rotation: int) -> np.ndarray:
    r = rotation % 360
    if r == 90:
        return cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
    if r == 180:
        return cv2.rotate(img, cv2.ROTATE_180)
    if r == 270:
        return cv2.rotate(img, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return img


def rect_to_quad(x: float, y: float, w: float, h: float) -> list[list[float]]:
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]
