"""Friendly 'date taken' parsing and EXIF writing."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime

import piexif

MONTHS = {m.lower(): i for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July",
     "August", "September", "October", "November", "December"], start=1)}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
MONTHS["sept"] = 9


@dataclass
class TakenDate:
    value: date
    precision: str  # 'year' | 'month' | 'day'

    @property
    def label(self) -> str:
        if self.precision == "year":
            return f"{self.value.year}"
        if self.precision == "month":
            return self.value.strftime("%B %Y")
        return f"{self.value.strftime('%B')} {self.value.day}, {self.value.year}"

    @property
    def text(self) -> str:
        """Canonical form: YYYY, YYYY-MM or YYYY-MM-DD."""
        if self.precision == "year":
            return f"{self.value.year:04d}"
        if self.precision == "month":
            return f"{self.value.year:04d}-{self.value.month:02d}"
        return self.value.isoformat()


def _year(y: str) -> int:
    n = int(y)
    if len(y) == 2:  # '85 -> 1985, '05 -> 2005
        n += 2000 if n <= date.today().year % 100 else 1900
    return n


def parse_taken(text: str | None) -> TakenDate | None:
    """Accepts 1985, '85, 1985-07, 1985-07-04, 7/1985, 7/4/1985, July 1985,
    Jul 4 1985, July 4, 1985 and 4 July 1985.  Raises ValueError if unreadable."""
    if text is None or not text.strip():
        return None
    s = text.strip().lower().replace(",", " ").replace(".", " ")
    s = re.sub(r"\s+", " ", s)

    def make(y, m=1, d=1, p="day"):
        y = _year(y) if isinstance(y, str) else y
        if not 1800 <= y <= date.today().year + 1:
            raise ValueError(f"{y} doesn't look like a valid year.")
        try:
            return TakenDate(date(y, int(m), int(d)), p)
        except ValueError:
            raise ValueError("That date doesn't exist. Check the month and day.") from None

    try:
        if m := re.fullmatch(r"'?(\d{2}|\d{4})", s):
            return make(m[1], p="year")
        if m := re.fullmatch(r"(\d{4})[-/ ](\d{1,2})", s):
            return make(m[1], m[2], p="month")
        if m := re.fullmatch(r"(\d{4})[-/ ](\d{1,2})[-/ ](\d{1,2})", s):
            return make(m[1], m[2], m[3])
        if m := re.fullmatch(r"(\d{1,2})[-/ ](\d{4})", s):
            return make(m[2], m[1], p="month")
        if m := re.fullmatch(r"(\d{1,2})[-/](\d{1,2})[-/](\d{2}|\d{4})", s):  # US M/D/Y
            return make(m[3], m[1], m[2])
        if m := re.fullmatch(r"([a-z]+) '?(\d{2}|\d{4})", s):
            return make(m[2], MONTHS[m[1]], p="month")
        if m := re.fullmatch(r"([a-z]+) (\d{1,2})(?:st|nd|rd|th)? '?(\d{2}|\d{4})", s):
            return make(m[3], MONTHS[m[1]], m[2])
        if m := re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)? ([a-z]+) '?(\d{2}|\d{4})", s):
            return make(m[3], MONTHS[m[2]], m[1])
    except KeyError:
        raise ValueError("I don't recognise that month name.") from None
    raise ValueError("Try a format like 1985, July 1985 or 7/4/1985.")


def _ascii(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")


def build_exif(*, title: str | None, taken: TakenDate | None, scanned_at: datetime,
               dpi: int, width: int, height: int) -> bytes:
    """EXIF block with the title and the date the photo was taken.

    DateTimeOriginal (= "Date taken" in Windows, Immich, Google Photos) is set to
    noon on the given date so it can't slip a day across time zones; a missing
    month or day becomes January / the 1st.
    """
    scan_ts = scanned_at.strftime("%Y:%m:%d %H:%M:%S").encode()
    zeroth = {
        piexif.ImageIFD.Software: b"PictureScan",
        piexif.ImageIFD.DateTime: scan_ts,
        piexif.ImageIFD.XResolution: (dpi, 1),
        piexif.ImageIFD.YResolution: (dpi, 1),
        piexif.ImageIFD.ResolutionUnit: 2,
    }
    exif = {
        piexif.ExifIFD.DateTimeDigitized: scan_ts,
        piexif.ExifIFD.PixelXDimension: width,
        piexif.ExifIFD.PixelYDimension: height,
    }
    if title:
        zeroth[piexif.ImageIFD.ImageDescription] = _ascii(title).encode()
        zeroth[piexif.ImageIFD.XPTitle] = (title + "\0").encode("utf-16-le")
    if taken:
        exif[piexif.ExifIFD.DateTimeOriginal] = taken.value.strftime("%Y:%m:%d 12:00:00").encode()
        if taken.precision != "day":
            note = f"Date taken is approximate ({taken.label})."
            exif[piexif.ExifIFD.UserComment] = b"ASCII\0\0\0" + note.encode()
            zeroth[piexif.ImageIFD.XPComment] = (note + "\0").encode("utf-16-le")
    return piexif.dump({"0th": zeroth, "Exif": exif, "GPS": {}, "1st": {}, "thumbnail": None})
