"""eSCL (AirScan / Mopria) client for the Brother HL-L2395DW.

Brother firmware quirk: the job request MUST be sent with
``Content-Type: application/xml``.  With ``text/xml`` the printer accepts the
job (201) but silently ignores every setting and scans at 200 dpi Color.
"""
from __future__ import annotations

import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass

import httpx

NS = {
    "scan": "http://schemas.hp.com/imaging/escl/2011/05/03",
    "pwg": "http://www.pwg.org/schemas/2010/12/sm",
}

# Full flatbed in 1/300 inch (8.5" x 11.69"), from ScannerCapabilities.
BED_WIDTH_300 = 2550
BED_HEIGHT_300 = 3507

COLOR_MODES = {"color": "RGB24", "gray": "Grayscale8"}


class ScannerError(Exception):
    pass


class ScannerBusy(ScannerError):
    pass


@dataclass
class ScannerStatus:
    online: bool
    state: str  # Idle | Processing | Testing | Stopped | Down | Offline
    model: str | None = None


def _job_xml(dpi: int, color_mode: str) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<scan:ScanSettings xmlns:scan="{NS['scan']}" xmlns:pwg="{NS['pwg']}">
  <pwg:Version>2.63</pwg:Version>
  <scan:Intent>Photo</scan:Intent>
  <pwg:ScanRegions>
    <pwg:ScanRegion>
      <pwg:ContentRegionUnits>escl:ThreeHundredthsOfInches</pwg:ContentRegionUnits>
      <pwg:XOffset>0</pwg:XOffset>
      <pwg:YOffset>0</pwg:YOffset>
      <pwg:Width>{BED_WIDTH_300}</pwg:Width>
      <pwg:Height>{BED_HEIGHT_300}</pwg:Height>
    </pwg:ScanRegion>
  </pwg:ScanRegions>
  <pwg:InputSource>Platen</pwg:InputSource>
  <scan:ColorMode>{color_mode}</scan:ColorMode>
  <pwg:DocumentFormat>image/jpeg</pwg:DocumentFormat>
  <scan:DocumentFormatExt>image/jpeg</scan:DocumentFormatExt>
  <scan:XResolution>{dpi}</scan:XResolution>
  <scan:YResolution>{dpi}</scan:YResolution>
</scan:ScanSettings>"""


class EsclScanner:
    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self._lock = threading.Lock()
        self._model: str | None = None

    @property
    def busy(self) -> bool:
        return self._lock.locked()

    def status(self) -> ScannerStatus:
        try:
            r = httpx.get(f"{self.base_url}/eSCL/ScannerStatus", timeout=4)
            r.raise_for_status()
            root = ET.fromstring(r.content)
            state = root.findtext("pwg:State", default="Unknown", namespaces=NS)
            if self._model is None:
                self._model = self._fetch_model()
            if self.busy:
                state = "Processing"
            return ScannerStatus(True, state, self._model)
        except (httpx.HTTPError, ET.ParseError):
            return ScannerStatus(False, "Offline", self._model)

    def _fetch_model(self) -> str | None:
        try:
            r = httpx.get(f"{self.base_url}/eSCL/ScannerCapabilities", timeout=4)
            root = ET.fromstring(r.content)
            return root.findtext("pwg:MakeAndModel", namespaces=NS)
        except (httpx.HTTPError, ET.ParseError):
            return None

    def scan(self, dpi: int = 300, color: str = "color") -> bytes:
        """Scan the whole flatbed and return the JPEG bytes. Blocks until done."""
        if color not in COLOR_MODES:
            raise ValueError(f"color must be one of {list(COLOR_MODES)}")
        if not self._lock.acquire(blocking=False):
            raise ScannerBusy("A scan is already in progress.")
        try:
            return self._scan_locked(dpi, COLOR_MODES[color])
        finally:
            self._lock.release()

    def _scan_locked(self, dpi: int, color_mode: str) -> bytes:
        with httpx.Client(timeout=httpx.Timeout(15, read=300)) as client:
            try:
                r = client.post(
                    f"{self.base_url}/eSCL/ScanJobs",
                    content=_job_xml(dpi, color_mode).encode("utf-8"),
                    headers={"Content-Type": "application/xml"},
                )
            except httpx.HTTPError as e:
                raise ScannerError(f"Could not reach the scanner: {e}") from e
            if r.status_code == 503:
                raise ScannerBusy("The scanner is busy. Try again in a moment.")
            if r.status_code != 201 or "location" not in r.headers:
                raise ScannerError(f"Scanner refused the job (HTTP {r.status_code}).")
            job = r.headers["location"].rstrip("/")
            if job.startswith("/"):
                job = self.base_url + job

            data = None
            deadline = time.monotonic() + 300
            try:
                while time.monotonic() < deadline:
                    d = client.get(f"{job}/NextDocument")
                    if d.status_code == 200:
                        data = d.content
                        break
                    if d.status_code == 503:  # still warming up / scanning
                        time.sleep(1)
                        continue
                    raise ScannerError(f"Scanner returned HTTP {d.status_code} for the image.")
                if data is None:
                    raise ScannerError("Timed out waiting for the scanner.")
            except BaseException:
                try:
                    client.delete(job)
                except httpx.HTTPError:
                    pass
                raise

            # A second NextDocument returns 404 and marks the job Completed.
            try:
                client.get(f"{job}/NextDocument", timeout=30)
            except httpx.HTTPError:
                pass
            return data
