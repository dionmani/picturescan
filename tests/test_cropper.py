"""Auto-crop tests: synthetic photos pasted onto a real blank scan of the lid."""
from pathlib import Path

import cv2
import numpy as np
import pytest

from app.cropper import WHITE_LID, _background, detect_photos, extract, order_quad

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


def _prints_against_the_edges(bed):
    """Lay out the reported scan: three prints flush against the left edge, the
    first touching the top and the last the bottom, bare lid between them and a
    broad bare strip on the right.  The prints cover ~60% of the border bands,
    and their outer 0.4" along the bed edges is washed out to a light blue-grey
    (Lab L ~195): too light for the old dark-border fallback, nothing like the
    lid.  A thin dark frame shadow runs down the left edge, across both gaps.
    Returns the print boxes (x0, y0, x1, y1).
    """
    bh = bed.shape[0]
    pw, ph, fade = 1400, 640, 80  # 7 x 3.2" prints, 0.4" washed-out edge
    boxes = [(0, y0, pw, y0 + ph) for y0 in (0, (bh - ph) // 2, bh - ph)]
    on_print = np.zeros(bed.shape[:2], bool)
    for i, (x0, y0, x1, y1) in enumerate(boxes):
        bed[y0:y1, x0:x1] = _photo(pw, ph, 20 + i)
        on_print[y0:y1, x0:x1] = True
    near_edge = np.zeros_like(on_print)
    near_edge[:fade] = near_edge[-fade:] = True
    near_edge[:, :fade] = True
    washed = on_print & near_edge
    rng = np.random.default_rng(30)
    bed[washed] = np.clip(rng.normal((210, 190, 170), 4, (int(washed.sum()), 3)), 0, 255).astype(np.uint8)
    bed[:, :4] = 60  # scanner-frame shadow along the left edge
    return boxes


def _bounds(q):
    q = np.asarray(q)
    return q[:, 0].min(), q[:, 1].min(), q[:, 0].max(), q[:, 1].max()


def test_lid_found_when_prints_cover_most_of_the_border(bed):
    _prints_against_the_edges(bed)
    bg, _ = _background(bed, DPI)
    # The bare right strip and the gaps give the white lid, not the prints.
    assert bg[0] > 240 and abs(bg[1] - 128) < 6 and abs(bg[2] - 128) < 6, bg


@pytest.mark.parametrize("dpi", [200, 300, 600])
def test_prints_against_the_edges_are_found_separately(bed, dpi):
    boxes = _prints_against_the_edges(bed)
    f = dpi / DPI  # the same bed and prints, scanned at `dpi`
    scan = bed if f == 1 else cv2.resize(bed, None, fx=f, fy=f, interpolation=cv2.INTER_LINEAR)
    quads = detect_photos(scan, dpi)
    assert len(quads) == 3, quads
    # Top to bottom, each crop hugs its own print within 0.1" (the frame margin
    # plus the crop inset): never across a gap or into the bare strip on the right.
    for q, box in zip(quads, boxes):
        got = _bounds(q)
        assert all(abs(g - b * f) < 20 * f for g, b in zip(got, box)), (got, box, dpi)


def test_light_band_against_the_edge_stays_one_photo(bed):
    # A broad near-white band across a print that sits against the left edge
    # looks like bare lid; a 14 px (0.07") rim of picture on either end keeps
    # the print's outline visible past the frame margin, so it stays one photo.
    ph = _photo(700, 500, 11)
    ph[175:325, 14:-14] = 250
    bed[300:800, 0:700] = ph
    quads = detect_photos(bed, DPI)
    assert len(quads) == 1, quads
    got = _bounds(quads[0])
    assert all(abs(g - b) < 20 for g, b in zip(got, (0, 300, 700, 800))), got


@pytest.mark.parametrize("shape", [(25, 200), (60, 200), (200, 25), (200, 60)])
def test_tiny_or_thin_image_has_no_border_and_no_photos(shape):
    # At 600 dpi the frame margin is 30 px, so nothing is left inside it.
    img = np.full(shape + (3,), 128, np.uint8)
    bg, thr = _background(img, 600)
    assert bg.tolist() == list(WHITE_LID) and thr == 40.0
    assert detect_photos(img, 600) == []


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
