# PictureScan

Scan a bed full of photos on the Brother HL-L2395DW, auto-crop each one, name it,
set the date it was taken (EXIF), and file it on the NAS by the day it was scanned.

## Run it in Docker on Unraid (recommended)

**1. Image.** Every push to `main` runs the tests, builds the image and publishes it to
GitHub Container Registry as `ghcr.io/dionmani/picturescan:latest`
(`.github/workflows/docker.yml`). The package is public, so Unraid pulls it without a login.

**2. Template.** Install the Unraid container template (pre-filled from `.env`):

```
powershell -ExecutionPolicy Bypass -File deploy\push-template.ps1
```

This only writes `/boot/config/plugins/dockerMan/templates-user/my-PictureScan.xml` on the
server; it does not pull, create or start anything. Use `-DryRun` to preview it, or
`-BlankPassword` to leave the database password for you to type in Unraid.
SSH uses your key, or asks for the root password once.

**3. Container.** In Unraid: **Docker → Add Container → Template: PictureScan** (under
*User templates*), check the values, **Apply**. Turn on Autostart if you want it.

| Template field | In the container | Shown |
|---|---|---|
| Web UI port | 8198 | always |
| Scans folder | `/scans` | always |
| Scanner IP, Database server / name / user / password | env vars | always (password hidden) |
| App data | `/data` (cache and thumbnails) | advanced |
| Network path shown in app | `SHARE_PATH` | advanced |
| PUID / PGID | runs as 99:100, nobody:users | advanced |

Unraid adds `TZ` itself. Later changes: **Docker → PictureScan → Edit**. New versions:
push to GitHub, then **Check for updates** in the Docker tab. `deploy\my-PictureScan.xml` is
a generic copy of the template (no login details) kept in the repo.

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
| `SHARE_PATH` | app, template | The scans folder as people see it; also sets the template's Scans folder |
| `APP_PORT` | app, template | Web port (8198) |
| `PICTURESCAN_HOST` | app (local runs) | `127.0.0.1` = this PC only, `0.0.0.0` = whole network. The container always listens on all interfaces. |
| `UNRAID`, `UNRAID_USER` | push-template | Where to SSH |
| `gitHTTPS`, `gitBranch` | push-template | Image name (`ghcr.io/<owner>/<repo>`), icon and links |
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
