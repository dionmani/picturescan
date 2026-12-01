# PictureScan

Scan a bed full of photos on the Brother HL-L2395DW, auto-crop each one, name it,
set the date it was taken (EXIF), and file it on the NAS by the day it was scanned.

## Run it in Docker on Unraid (recommended)

```
powershell -ExecutionPolicy Bypass -File deploy\deploy.ps1
```

This packages the app, copies it to `UNRAID` from `.env`, builds the `picturescan`
image **on the server**, and (re)starts the container:

| | |
|---|---|
| Web UI | `http://192.168.1.12:<APP_PORT>` (8198) |
| Scans | `/mnt/user/Storage/PictureScan-Scans` mounted at `/scans` (from `SHARE_PATH`) |
| Working cache | `/mnt/user/appdata/picturescan/data` mounted at `/data` |
| Container settings | `/mnt/user/appdata/picturescan/picturescan.env`: only the DB, scanner and share keys, plus `TZ` taken from this PC. The Unraid login never goes in it. |
| Runs as | `99:100` (nobody:users), restart `unless-stopped`, health check on `/api/health` |

Run the same command again to deploy changes. Use `-DryRun` to see what would be sent.
SSH uses your key if you have one; otherwise it asks for the password (twice).

## Run it on this PC

Double-click **`start.bat`** (first run creates `.venv` and installs everything), or
`.venv\Scripts\python run.py`, then open `http://localhost:<APP_PORT>`.

## How it works

| Step | What happens |
|---|---|
| **Scan** | `POST /eSCL/ScanJobs` to the printer (eSCL / AirScan over HTTP), full flatbed, 300 or 600 dpi. ~12 s at 300 dpi, ~36 s at 600 dpi. |
| **Auto-crop** | `app/cropper.py` (OpenCV): anything that differs from the white lid, or has a sharp edge, is a photo. Each one gets a rotated rectangle, refined at full resolution and straightened. |
| **Review** | Name and date each photo. Click a box on the scan to drag its corners; **Add a photo** to draw a box the detector missed; rotate or remove. Edits save as you go, so a page reload resumes. |
| **Save** | Writes JPEGs (quality 92, 4:4:4) to the share and records them in SQL Server. |

### Files on the share

```
\\MCRAIDFACE\Storage\PictureScan-Scans\
    2026\2026-12-01\
        Grandma at the beach.jpg
        Untitled 0930 - 2.jpg           <- photos left unnamed
        _originals\scan_20261201_093012.jpg   <- the full flatbed, kept for re-cropping
```

### EXIF written

| Tag | Value |
|---|---|
| `DateTimeOriginal` | Date taken, at 12:00 (Windows "Date taken", Immich, Google Photos read this). Year-only / month-only dates use the 1st, plus a note in `XPComment`/`UserComment`. |
| `DateTimeDigitized` | When it was scanned |
| `XPTitle`, `ImageDescription` | The name |
| `XResolution`/`YResolution` | Scan dpi |

The "date taken" box accepts `1985`, `'85`, `July 1985`, `7/1985`, `7/4/1985`, `July 4, 1985`, `1985-07-04`.

## Configuration (`.env`)

| Key | Used by | Meaning |
|---|---|---|
| `DB_HOST` (`host:port`), `DB_USER`, `DB_PASSWORD`, `DB_NAME` | app | SQL Server |
| `SCANNER_IP` | app | Printer address (default 192.168.1.25) |
| `SHARE_PATH` | app, deploy | The scans folder as people see it; also tells deploy which Unraid share to mount |
| `APP_PORT` | app, deploy | Web port (8198) |
| `PICTURESCAN_HOST` | app (local runs) | `127.0.0.1` = this PC only, `0.0.0.0` = whole network. The container always listens on all interfaces. |
| `UNRAID`, `UNRAID_USER` | deploy only | Where to SSH |
| `TZ` | deploy (optional) | Overrides the time zone detected from this PC |
| `STORAGE_ROOT`, `DATA_DIR` | set by Docker | Where `SHARE_PATH` and the cache are inside the container |

The database stores photo paths *relative to the scans folder*, so the same records work
from Windows (`\\MCRAIDFACE\...`) and from the container (`/scans/...`).

Tables `scans` and `photos` are created automatically on first start.

## Brother eSCL gotcha

The printer only honours scan settings when the job is posted with
`Content-Type: application/xml`. With `text/xml` it returns 201 but ignores
everything and scans at 200 dpi Color. A job also only completes after a second
`NextDocument` request returns 404.

## Tests

```
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest
```
