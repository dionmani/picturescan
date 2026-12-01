<#
  Build PictureScan on the Unraid server, install its Unraid container template,
  and (re)create the container from it.

      powershell -ExecutionPolicy Bypass -File deploy\deploy.ps1            # deploy
      powershell -ExecutionPolicy Bypass -File deploy\deploy.ps1 -DryRun    # show, don't connect
      powershell -ExecutionPolicy Bypass -File deploy\deploy.ps1 -BuildOnServer   # test unpushed changes

  The image normally comes from GitHub Container Registry (ghcr.io/<owner>/<repo>:latest),
  which GitHub Actions builds on every push to main (.github/workflows/docker.yml).
  -BuildOnServer instead builds it on Unraid from this folder.

  Settings come from .env. Every container setting is defined ONCE in $Settings below and
  is used to write both:
    * the template  -> /boot/config/plugins/dockerMan/templates-user/my-PictureScan.xml
                       (what Unraid's Docker tab shows when you click "Edit")
    * the container -> named "PictureScan", so Unraid links it to that template.
  After the first deploy you can change any setting in the Unraid UI (Docker > PictureScan >
  Edit > Apply); re-running this script resets them to what's in .env.

  SSH uses your key, or asks for the password. UNRAID_PASSWORD in .env is never used.
#>
param([switch]$DryRun, [switch]$BuildOnServer)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$Name = 'PictureScan'

# ---------------------------------------------------------------- read .env --
$cfg = @{}
foreach ($line in Get-Content (Join-Path $root '.env')) {
    $l = $line.Trim()
    if (-not $l -or $l.StartsWith('#') -or -not $l.Contains('=')) { continue }
    $k, $v = $l.Split('=', 2)
    $cfg[$k.Trim()] = $v.Trim().Trim('"').Trim("'")
}
function Get-Cfg($key, $default) { if ($cfg.ContainsKey($key) -and $cfg[$key]) { $cfg[$key] } else { $default } }

$server = Get-Cfg 'UNRAID' $null
if (-not $server) { throw 'Set UNRAID=<server IP> in .env' }
$user = Get-Cfg 'UNRAID_USER' 'root'

# GitHub repo (gitHTTPS in .env) -> image ghcr.io/<owner>/<repo>, icon and links.
$gitUrl = Get-Cfg 'gitHTTPS' 'https://github.com/dionmani/picturescan.git'
if ($gitUrl -notmatch 'github\.com[:/]([^/]+)/([^/.]+)') { throw "gitHTTPS '$gitUrl' is not a GitHub repo URL" }
$owner = $Matches[1].ToLower(); $repo = $Matches[2].ToLower()
$branch = Get-Cfg 'gitBranch' 'main'
$repoUrl = "https://github.com/$owner/$repo"
$Image = if ($BuildOnServer) { 'picturescan:local' } else { Get-Cfg 'IMAGE' "ghcr.io/$owner/${repo}:latest" }
$missing = 'DB_HOST', 'DB_USER', 'DB_PASSWORD', 'DB_NAME' | Where-Object { -not $cfg[$_] }
if ($missing) { throw "Missing in .env: $($missing -join ', ')" }

$share = Get-Cfg 'SHARE_PATH' '\\MCRAIDFACE\Storage\PictureScan-Scans'
$parts = $share.TrimStart('\').Split('\') | Where-Object { $_ }
if ($parts.Count -lt 2) { throw "SHARE_PATH '$share' should look like \\SERVER\Share\Folder" }
$scansDir = '/mnt/user/' + (($parts | Select-Object -Skip 1) -join '/')   # \\MCRAIDFACE\Storage\X -> /mnt/user/Storage/X
$appData = '/mnt/user/appdata/picturescan'
$hostPort = Get-Cfg 'APP_PORT' '8198'
$containerPort = '8198'   # fixed inside the image

# Fallback time zone if the server's can't be read (Unraid normally provides TZ).
$pcTz = Get-Cfg 'TZ' $null
if (-not $pcTz) {
    $iana = $null
    if ([TimeZoneInfo].GetMethod('TryConvertWindowsIdToIanaId', [type[]]@([string], [string].MakeByRefType()))) {
        [void][TimeZoneInfo]::TryConvertWindowsIdToIanaId([TimeZoneInfo]::Local.Id, [ref]$iana)
    }
    $map = @{ 'Eastern Standard Time' = 'America/New_York'; 'Central Standard Time' = 'America/Chicago';
              'Mountain Standard Time' = 'America/Denver'; 'Pacific Standard Time' = 'America/Los_Angeles' }
    $pcTz = if ($iana) { $iana } elseif ($map[[TimeZoneInfo]::Local.Id]) { $map[[TimeZoneInfo]::Local.Id] } else { 'UTC' }
}

# ------------------------------------------------- the container's settings --
# Type: Port | Path | Variable.  Display: always (main form) | advanced (behind "Show more settings").
$Settings = @(
    @{ Type = 'Port'; Name = 'Web UI port'; Target = $containerPort; Default = '8198'; Value = $hostPort; Mode = 'tcp'
       Display = 'always'; Required = 'true'; Mask = 'false'
       Description = 'Port to open PictureScan in your browser: http://[server IP]:[this port]' },
    @{ Type = 'Path'; Name = 'Scans folder'; Target = '/scans'; Default = '/mnt/user/Storage/PictureScan-Scans'; Value = $scansDir; Mode = 'rw'
       Display = 'always'; Required = 'true'; Mask = 'false'
       Description = 'Where finished photos are saved, in Year\Date folders (originals in _originals).' },
    @{ Type = 'Path'; Name = 'App data'; Target = '/data'; Default = "$appData/data"; Value = "$appData/data"; Mode = 'rw'
       Display = 'advanced'; Required = 'true'; Mask = 'false'
       Description = 'Working cache: scans waiting for review, and thumbnails. Safe to clear when nothing is in review.' },
    @{ Type = 'Variable'; Name = 'Scanner IP'; Target = 'SCANNER_IP'; Default = '192.168.1.25'; Value = (Get-Cfg 'SCANNER_IP' '192.168.1.25'); Mode = ''
       Display = 'always'; Required = 'true'; Mask = 'false'
       Description = 'IP address of the Brother scanner (eSCL / AirScan).' },
    @{ Type = 'Variable'; Name = 'Database server'; Target = 'DB_HOST'; Default = "${server}:1433"; Value = $cfg['DB_HOST']; Mode = ''
       Display = 'always'; Required = 'true'; Mask = 'false'
       Description = 'SQL Server address as host:port.' },
    @{ Type = 'Variable'; Name = 'Database name'; Target = 'DB_NAME'; Default = 'scan'; Value = $cfg['DB_NAME']; Mode = ''
       Display = 'always'; Required = 'true'; Mask = 'false'
       Description = 'Tables are created automatically on first start.' },
    @{ Type = 'Variable'; Name = 'Database user'; Target = 'DB_USER'; Default = ''; Value = $cfg['DB_USER']; Mode = ''
       Display = 'always'; Required = 'true'; Mask = 'false'
       Description = 'SQL login. Needs CREATE TABLE the first time.' },
    @{ Type = 'Variable'; Name = 'Database password'; Target = 'DB_PASSWORD'; Default = ''; Value = $cfg['DB_PASSWORD']; Mode = ''
       Display = 'always'; Required = 'true'; Mask = 'true'; Secret = $true
       Description = 'Password for the SQL login (hidden in the Unraid UI).' },
    @{ Type = 'Variable'; Name = 'Network path shown in app'; Target = 'SHARE_PATH'; Default = '\\MCRAIDFACE\Storage\PictureScan-Scans'; Value = $share; Mode = ''
       Display = 'advanced'; Required = 'false'; Mask = 'false'
       Description = 'How the Scans folder is written on the Save screen and in the Library, so people can find files from their PCs.' }
)

$webUi = "http://[IP]:[PORT:$containerPort]/"
$iconUrl = "https://raw.githubusercontent.com/$owner/$repo/$branch/app/web/icon.png"
$overview = 'Scan a bed full of photos on the Brother scanner, auto-crop and straighten each one, name it, set the date it was taken (EXIF), and file it by scan date on the NAS.'

# ------------------------------------------------------------- the template --
function Esc($s) { [Security.SecurityElement]::Escape([string]$s) }
function New-Template([bool]$public) {
    # $public: the copy committed to GitHub - defaults only, no login details.
    $configs = foreach ($s in $Settings) {
        $value = if (-not $public) { $s.Value } elseif ($s.Secret -or $s.Target -eq 'DB_USER') { '' } else { $s.Default }
        '  <Config Name="{0}" Target="{1}" Default="{2}" Mode="{3}" Description="{4}" Type="{5}" Display="{6}" Required="{7}" Mask="{8}">{9}</Config>' -f `
            (Esc $s.Name), (Esc $s.Target), (Esc $s.Default), (Esc $s.Mode), (Esc $s.Description), $s.Type, $s.Display, $s.Required, $s.Mask, (Esc $value)
    }
    @"
<?xml version="1.0"?>
<Container version="2">
  <Name>$Name</Name>
  <Repository>$Image</Repository>
  <Registry>$repoUrl/pkgs/container/$repo</Registry>
  <Network>bridge</Network>
  <MyIP/>
  <Shell>sh</Shell>
  <Privileged>false</Privileged>
  <Support>$repoUrl/issues</Support>
  <Project>$repoUrl</Project>
  <Overview>$(Esc $overview)</Overview>
  <Category>MediaApp:Photos Productivity:</Category>
  <WebUI>$webUi</WebUI>
  <TemplateURL/>
  <Icon>$(Esc $iconUrl)</Icon>
  <ExtraParams/>
  <PostArgs/>
  <CPUset/>
  <DonateText/>
  <DonateLink/>
$($configs -join "`n")
</Container>
"@
}

# ---------------------------------------- docker run, from the same settings --
function Q($s) { "'" + ([string]$s -replace "'", "'\''") + "'" }
$runArgs = @("--name=$(Q $Name)", "--net='bridge'",
    '-e TZ="$TZ"', "-e HOST_OS='Unraid'", '-e HOST_HOSTNAME="$(hostname)"', "-e HOST_CONTAINERNAME=$(Q $Name)",
    "-l net.unraid.docker.managed='dockerman'", "-l net.unraid.docker.webui=$(Q $webUi)", "-l net.unraid.docker.icon=$(Q $iconUrl)")
foreach ($s in $Settings) {
    switch ($s.Type) {
        'Port'     { $runArgs += "-p $(Q ($s.Value + ':' + $s.Target + '/' + $s.Mode))" }
        'Path'     { $runArgs += "-v $(Q ($s.Value + ':' + $s.Target + ':' + $s.Mode))" }
        'Variable' { if ($s.Value) { $runArgs += "-e $(Q ($s.Target + '=' + $s.Value))" } }
    }
}
$runCmd = "docker run -d " + ($runArgs -join " \`n  ") + " \`n  $(Q $Image)"
$pathsToCreate = ($Settings | Where-Object Type -eq 'Path' | ForEach-Object { Q $_.Value }) -join ' '

# ------------------------------------------------------------ remote script --
if ($BuildOnServer) {
    $fetchStep = (
        "echo '==> Building $Image on this server'",
        'mkdir -p "$A/build"',
        'tar -xzf /tmp/picturescan.tgz -C "$A/build"',
        "docker build -t '$Image' `"`$A/build`"") -join "`n"
} else {
    $fetchStep = "echo '==> Pulling $Image'`ndocker pull '$Image'"
}
$remote = @"
set -euo pipefail
trap 'rm -f /tmp/picturescan.tgz /tmp/my-PictureScan.xml /tmp/picturescan-deploy.sh' EXIT
A='$appData'
NAME='$Name'
TZ=`$(sed -n 's/^timeZone="\(.*\)"`$/\1/p' /var/local/emhttp/var.ini 2>/dev/null || true)
TZ=`${TZ:-$pcTz}

rm -rf "`$A/src" "`$A/build"
rm -f "`$A/picturescan.env"        # settings file from the older deploy; the template replaces it
$fetchStep

echo "==> Installing Unraid template"
mkdir -p /boot/config/plugins/dockerMan/templates-user
cp /tmp/my-PictureScan.xml "/boot/config/plugins/dockerMan/templates-user/my-`$NAME.xml"

echo "==> Creating container `$NAME (TZ=`$TZ)"
mkdir -p $pathsToCreate
chown 99:100 '$appData/data'
docker rm -f picturescan "`$NAME" >/dev/null 2>&1 || true
$runCmd

# Unraid's own Autostart toggle (Docker tab) reads this file.
AS=/var/lib/docker/unraid-autostart
touch "`$AS"
grep -qE "^`$NAME( |`$)" "`$AS" || echo "`$NAME" >> "`$AS"

echo "==> Waiting for it to become healthy"
s=starting
for i in `$(seq 1 30); do
  s=`$(docker inspect -f '{{.State.Health.Status}}' "`$NAME" 2>/dev/null || echo missing)
  case "`$s" in healthy|missing|unhealthy) break;; esac
  sleep 2
done
docker logs --tail 15 "`$NAME"
echo "==> Health: `$s"
curl -fsS "http://127.0.0.1:$hostPort/api/status" && echo
docker image prune -f >/dev/null
"@

# ------------------------------------------------------------------ bundle --
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("picturescan-deploy-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory $tmp | Out-Null
$utf8 = New-Object Text.UTF8Encoding $false
try {
    [IO.File]::WriteAllText((Join-Path $tmp 'my-PictureScan.xml'), ((New-Template $false) -replace "`r", ''), $utf8)
    [IO.File]::WriteAllText((Join-Path $tmp 'picturescan-deploy.sh'), ($remote -replace "`r", ''), $utf8)
    # Generic copy (defaults, no login details) kept in the repo for reference / sharing.
    if (-not $BuildOnServer) {
        [IO.File]::WriteAllText((Join-Path $PSScriptRoot 'my-PictureScan.xml'), ((New-Template $true) -replace "`r", ''), $utf8)
    }

    Push-Location $root
    # Windows' own bsdtar; Git's GNU tar (if first on PATH) mistakes C:\ for a remote host.
    & "$env:SystemRoot\System32\tar.exe" --exclude '__pycache__' --exclude '*.pyc' -czf (Join-Path $tmp 'picturescan.tgz') Dockerfile .dockerignore requirements.txt run.py app
    $tarExit = $LASTEXITCODE
    Pop-Location
    if ($tarExit) { throw 'tar failed' }

    Write-Host "Server   : $user@$server"
    Write-Host "Image    : $Image"
    Write-Host "Web UI   : http://${server}:$hostPort"
    Write-Host "Template : /boot/config/plugins/dockerMan/templates-user/my-$Name.xml  (copy without password: deploy\my-PictureScan.xml)"
    foreach ($s in $Settings) {
        $shown = if ($s.Secret) { '********' } else { $s.Value }
        Write-Host ("  {0,-9} {1,-27} {2,-12} = {3}" -f $s.Type, $s.Name, $s.Target, $shown)
    }
    if ($DryRun) { Write-Host "`nDry run: files left in $tmp" -ForegroundColor Yellow; return }

    $names = @('my-PictureScan.xml', 'picturescan-deploy.sh'); if ($BuildOnServer) { $names += 'picturescan.tgz' }
    $files = $names | ForEach-Object { Join-Path $tmp $_ }
    Write-Host "`n==> Copying to $server" -ForegroundColor Cyan
    scp -q @files "${user}@${server}:/tmp/"
    if ($LASTEXITCODE) { throw 'scp failed' }
    ssh "${user}@${server}" 'chmod 600 /tmp/my-PictureScan.xml /tmp/picturescan-deploy.sh && bash /tmp/picturescan-deploy.sh'
    if ($LASTEXITCODE) { throw 'Remote deploy failed (see output above)' }
    Write-Host "`nDone. Open http://${server}:$hostPort  (or Unraid > Docker > PictureScan > WebUI)" -ForegroundColor Green
}
finally {
    if (-not $DryRun) { Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue }
}
