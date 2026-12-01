from datetime import date

import piexif
import pytest

from app.metadata import build_exif, parse_taken


@pytest.mark.parametrize("text,value,precision", [
    ("1985", date(1985, 1, 1), "year"),
    ("'85", date(1985, 1, 1), "year"),
    ("1985-07", date(1985, 7, 1), "month"),
    ("1985-07-04", date(1985, 7, 4), "day"),
    ("7/1985", date(1985, 7, 1), "month"),
    ("7/4/1985", date(1985, 7, 4), "day"),
    ("7/4/85", date(1985, 7, 4), "day"),
    ("July 1985", date(1985, 7, 1), "month"),
    ("jul 4, 1985", date(1985, 7, 4), "day"),
    ("4th July 1985", date(1985, 7, 4), "day"),
    ("Sept 1999", date(1999, 9, 1), "month"),
])
def test_parse(text, value, precision):
    t = parse_taken(text)
    assert (t.value, t.precision) == (value, precision)


@pytest.mark.parametrize("text", ["hello", "13/40/1985", "Smarch 1985", "1700", "2/30/1990"])
def test_parse_rejects(text):
    with pytest.raises(ValueError):
        parse_taken(text)


def test_blank_is_none():
    assert parse_taken("  ") is None


def test_exif_roundtrip():
    from datetime import datetime
    raw = build_exif(title="Grandma at the beach – Nice", taken=parse_taken("July 1985"),
                     scanned_at=datetime(2026, 12, 1, 9, 30), dpi=600, width=100, height=80)
    d = piexif.load(raw)
    assert d["Exif"][piexif.ExifIFD.DateTimeOriginal] == b"1985:07:01 12:00:00"
    assert d["Exif"][piexif.ExifIFD.DateTimeDigitized] == b"2026:12:01 09:30:00"
    assert bytes(d["0th"][piexif.ImageIFD.XPTitle]).decode("utf-16-le").rstrip("\0") == "Grandma at the beach – Nice"
