# PictureScan: scan -> auto-crop -> name & date -> save to the NAS
FROM python:3.13-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    ACCEPT_EULA=Y

# Microsoft ODBC Driver 18 for SQL Server
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl gnupg ca-certificates \
 && curl -fsSL https://packages.microsoft.com/keys/microsoft.asc | gpg --dearmor -o /usr/share/keyrings/microsoft-prod.gpg \
 && echo "deb [arch=amd64,arm64 signed-by=/usr/share/keyrings/microsoft-prod.gpg] https://packages.microsoft.com/debian/12/prod bookworm main" \
      > /etc/apt/sources.list.d/mssql-release.list \
 && apt-get update \
 && apt-get install -y --no-install-recommends msodbcsql18 unixodbc libglib2.0-0 tzdata \
 && apt-get purge -y --auto-remove gnupg \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY run.py .
COPY app ./app

# /scans = the PictureScan-Scans share, /data = working cache (both volumes).
# 99:100 = Unraid's nobody:users, so saved files match the rest of the share.
RUN mkdir -p /scans /data && chown 99:100 /scans /data
ENV STORAGE_ROOT=/scans \
    DATA_DIR=/data \
    PICTURESCAN_HOST=0.0.0.0 \
    APP_PORT=8198
USER 99:100
EXPOSE 8198

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"APP_PORT\"]}/api/health', timeout=4)"

CMD ["python", "run.py"]
