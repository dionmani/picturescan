"""Auto-crop tests: synthetic photos pasted onto a real blank scan of the lid."""
from pathlib import Path

import cv2
import numpy as np
import pytest

from app.cropper import detect_photos, extract, order_quad

FIXTURE = Path(__file__).parent / "fixtures" / "blank_bed_200dpi.jpg"
DPI = 200


def _photo(w, h, seed, white_border=0, dark=False):
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w]
    img = np.zeros((h, w, 3), np.float32)
    img[..., 0] = 60 + 120 * xx / w
    img[..., 1] = 90 + 100 * yy / h
    img[..., 2] = 150 - 60 * (xx + yy) / (w + h)
    if dark:
        img *= 0.35
    img += rng.normal(0, 12, img.shape)
    img = np.clip(img, 0, 255).astype(np.uint8)
    if white_border:
        b = white_border
        out = np.full((h + 2 * b, w + 2 * b, 3), 247, np.uint8)
        out[b:b + h, b:b + w] = img
        cv2.rectangle(out, (0, 0), (out.shape[1] - 1, out.shape[0] - 1), (228, 228, 228), 1)
        img = out
    return img


def _paste(bed, photo, cx, cy, angle):
    h, w = photo.shape[:2]
    M = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    cos, sin = abs(M[0, 0]), abs(M[0, 1])
    nw, nh = int(h * sin + w * cos), int(h * cos + w * sin)
    M[0, 2] += nw / 2 - w / 2
    M[1, 2] += nh / 2 - h / 2
    warped = cv2.warpAffine(photo, M, (nw, nh), flags=cv2.INTER_LINEAR)
    mask = cv2.warpAffine(np.full((h, w), 255, np.uint8), M, (nw, nh))
    x0, y0 = int(cx - nw / 2), int(cy - nh / 2)
    roi = bed[y0:y0 + nh, x0:x0 + nw]
    roi[mask > 127] = warped[mask > 127]
    return w, h


@pytest.fixture
def bed():
    img = cv2.imread(str(FIXTURE))
    assert img is not None
    return img


def _sides(q):
    q = order_quad(q)
    return sorted([np.linalg.norm(q[1] - q[0]), np.linalg.norm(q[2] - q[1])])


def test_blank_bed_has_no_photos(bed):
    assert detect_photos(bed, DPI) == []


def test_four_photos_mixed(bed):
    specs = [  # (photo, cx, cy, angle)
        (_photo(800, 560, 1), 470, 360, 0),                       # 4x2.8" pushed near the top-left corner
        (_photo(600, 800, 2), 1260, 620, 7),                      # tilted 7 degrees
        (_photo(700, 500, 3, white_border=30), 520, 1250, -3),    # white-bordered print
        (_photo(500, 500, 4, dark=True), 1220, 1600, 0),          # dark photo
    ]
    expected = []
    for ph, cx, cy, ang in specs:
        w, h = _paste(bed, ph, cx, cy, ang)
        expected.append(sorted([w, h]))

    quads = detect_photos(bed, DPI)
    assert len(quads) == 4, quads
    for q, exp in zip(quads, expected):
        got = _sides(q)
        # Within ~0.05" (10 px at 200 dpi) of the true size.
        assert abs(got[0] - exp[0]) < 12 and abs(got[1] - exp[1]) < 12, (got, exp)


def test_extract_is_straight(bed):
    ph = _photo(600, 400, 9)
    _paste(bed, ph, 800, 900, 10)
    (q,) = detect_photos(bed, DPI)
    out = extract(bed, q)
    assert abs(out.shape[1] - 600) < 12 and abs(out.shape[0] - 400) < 12
    # No white lid should be left in the corners of a straightened crop.
    for y, x in [(3, 3), (3, -4), (-4, 3), (-4, -4)]:
        assert out[y, x].mean() < 235
    assert extract(bed, q, 90).shape[:2] == out.shape[1::-1]
