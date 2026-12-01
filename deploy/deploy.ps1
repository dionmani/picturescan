<#
  Build and (re)start PictureScan in Docker on the Unraid server.

  Run from anywhere:
      powershell -ExecutionPolicy Bypass -File deploy\deploy.ps1
  Check what it would send, without connecting:
      powershell -ExecutionPolicy Bypass -File deploy\deploy.ps1 -DryRun

  Reads UNRAID / UNRAID_USER from .env and logs in with your SSH key. With no key,
  ssh asks for the password twice (copy, then run). The password is never read
  from .env and never sent to the container.
#>
param([switch]$DryRun)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent

# ---- read .env ---------------------------------------------------------------
$cfg = @{}
foreach ($line in Get-Content (Join-Path $root '.env')) {
    $l = $line.Trim()
    if (-not $l -or $l.StartsWith('#') -or -not $l.Contains('=')) { continue }
    $k, $v = $l.Split('=', 2)
    $cfg[$k.Trim()] = $v.Trim().Trim('"').Trim("'")
}
function Get-Cfg($name, $default) { if ($cfg.ContainsKey($name) -and $cfg[$name]) { $cfg[$name] } else { $default } }

$server = Get-Cfg 'UNRAID' $null
if (-not $server) { throw 'Set UNRAID=<server IP> in .env' }
$user   = Get-Cfg 'UNRAID_USER' 'root'
$port   = Get-Cfg 'APP_PORT' '8198'
$share  = Get-Cfg 'SHARE_PATH' '\\MCRAIDFACE\Storage\PictureScan-Scans'

# \\MCRAIDFACE\Storage\PictureScan-Scans  ->  /mnt/user/Storage/PictureScan-Scans
$parts = $share.TrimStart('\').Split('\') | Where-Object { $_ }
if ($parts.Count -lt 2) { throw "SHARE_PATH '$share' should look like \\SERVER\Share\Folder" }
$scansDir = '/mnt/user/' + (($parts | Select-Object -Skip 1) -join '/')
$appData  = '/mnt/user/appdata/picturescan'

# ---- container env file: only what the app needs ---------------------------
$keep = 'DB_HOST', 'DB_USER', 'DB_PASSWORD', 'DB_NAME', 'SCANNER_IP', 'SCANNER_URL', 'SHARE_PATH', 'ODBC_DRIVER'
$missing = 'DB_HOST', 'DB_USER', 'DB_PASSWORD', 'DB_NAME' | Where-Object { -not $cfg[$_] }
if ($missing) { throw "Missing in .env: $($missing -join ', ')" }
$envText = ($keep | Where-Object { $cfg[$_] } | ForEach-Object { "$_=$($cfg[$_])" }) -join "`n"
# Scans are filed by local date, so the container needs this PC's time zone.
$tz = Get-Cfg 'TZ' $null
if (-not $tz) {
    $iana = $null
    $winId = [TimeZoneInfo]::Local.Id
    if ([TimeZoneInfo].GetMethod('TryConvertWindowsIdToIanaId', [type[]]@([string], [string].MakeByRefType()))) {
        [void][TimeZoneInfo]::TryConvertWindowsIdToIanaId($winId, [ref]$iana)
    }
    if (-not $iana) {
        $map = @{ 'Eastern Standard Time' = 'America/New_York'; 'Central Standard Time' = 'America/Chicago';
                  'Mountain Standard Time' = 'America/Denver'; 'US Mountain Standard Time' = 'America/Phoenix';
                  'Pacific Standard Time' = 'America/Los_Angeles'; 'Alaskan Standard Time' = 'America/Anchorage';
                  'Hawaiian Standard Time' = 'Pacific/Honolulu'; 'GMT Standard Time' = 'Europe/London';
                  'W. Europe Standard Time' = 'Europe/Berlin'; 'AUS Eastern Standard Time' = 'Australia/Sydney' }
        $iana = $map[$winId]
    }
    if (-not $iana) { throw "Couldn't work out the time zone for '$winId'. Add TZ=Area/City to .env (e.g. TZ=America/New_York)." }
    $tz = $iana
}
$envText += "`nAPP_PORT=$port`nTZ=$tz`n"

# ---- remote script -----------------------------------------------------------
$remote = @"
set -euo pipefail
A='$appData'
SCANS='$scansDir'
PORT='$port'
echo "==> Unpacking to `$A/src"
mkdir -p "`$A/data"
rm -rf "`$A/src" && mkdir -p "`$A/src"
tar -xzf /tmp/picturescan.tgz -C "`$A/src"
mv -f /tmp/picturescan.env "`$A/picturescan.env" && chmod 600 "`$A/picturescan.env"
chown -R 99:100 "`$A/data"
mkdir -p "`$SCANS"
echo "==> Building image (first build takes a few minutes)"
docker build -t picturescan:latest "`$A/src"
echo "==> Restarting container"
docker rm -f picturescan >/dev/null 2>&1 || true
docker run -d --name picturescan --restart unless-stopped \
  -p "`$PORT:`$PORT" \
  --env-file "`$A/picturescan.env" \
  -v "`$SCANS:/scans" \
  -v "`$A/data:/data" \
  --label net.unraid.docker.webui="http://[IP]:[PORT:`$PORT]/" \
  picturescan:latest
rm -f /tmp/picturescan.tgz /tmp/picturescan-deploy.sh
echo "==> Waiting for it to become healthy"
for i in `$(seq 1 30); do
  s=`$(docker inspect -f '{{.State.Health.Status}}' picturescan 2>/dev/null || echo missing)
  [ "`$s" = healthy ] && break
  [ "`$s" = missing ] && break
  sleep 2
done
docker logs --tail 20 picturescan
echo "==> Status: `$s"
curl -fsS "http://127.0.0.1:`$PORT/api/status" && echo
docker image prune -f >/dev/null
"@

# ---- bundle ------------------------------------------------------------------
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("picturescan-deploy-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory $tmp | Out-Null
$utf8 = New-Object Text.UTF8Encoding $false
try {
    [IO.File]::WriteAllText((Join-Path $tmp 'picturescan.env'), $envText, $utf8)
    [IO.File]::WriteAllText((Join-Path $tmp 'picturescan-deploy.sh'), ($remote -replace "`r", ''), $utf8)
    Push-Location $root
    tar --exclude '__pycache__' --exclude '*.pyc' -czf (Join-Path $tmp 'picturescan.tgz') Dockerfile .dockerignore requirements.txt run.py app
    if ($LASTEXITCODE) { throw 'tar failed' }
    Pop-Location

    Write-Host "Server      : $user@$server"
    Write-Host "Web UI      : http://${server}:$port"
    Write-Host "Scans folder: $scansDir  (mounted at /scans)"
    Write-Host "App data    : $appData"
    Write-Host "Container env keys: $(($envText -split "`n" | Where-Object { $_ } | ForEach-Object { $_.Split('=')[0] }) -join ', ')"

    if ($DryRun) {
        Write-Host "`nDry run: bundle left in $tmp" -ForegroundColor Yellow
        return
    }

    $files = 'picturescan.tgz', 'picturescan.env', 'picturescan-deploy.sh' | ForEach-Object { Join-Path $tmp $_ }
    Write-Host "`n==> Copying to $server" -ForegroundColor Cyan
    scp -q @files "${user}@${server}:/tmp/"
    if ($LASTEXITCODE) { throw 'scp failed' }
    Write-Host "==> Building and starting on $server" -ForegroundColor Cyan
    ssh "${user}@${server}" 'bash /tmp/picturescan-deploy.sh'
    if ($LASTEXITCODE) { throw 'Remote deploy failed (see output above)' }
    Write-Host "`nDone. Open http://${server}:$port" -ForegroundColor Green
}
finally {
    if (-not $DryRun) { Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue }
}
