<#
  Install the PictureScan container template on the Unraid server. That's all it does:
  no image pull, no container, no autostart. You set the container up yourself:

      Unraid > Docker > Add Container > Template: "PictureScan" (under User templates)
      > check the values > Apply

  Run:
      powershell -ExecutionPolicy Bypass -File deploy\push-template.ps1
      powershell -ExecutionPolicy Bypass -File deploy\push-template.ps1 -DryRun          # show it, don't send
      powershell -ExecutionPolicy Bypass -File deploy\push-template.ps1 -BlankPassword   # type the DB password in Unraid instead

  The form is pre-filled from .env (UNRAID, UNRAID_USER, DB_*, SCANNER_IP, SHARE_PATH, APP_PORT,
  gitHTTPS, gitBranch). The file lands at
      /boot/config/plugins/dockerMan/templates-user/my-PictureScan.xml
  SSH uses your key, or asks for the password once. UNRAID_PASSWORD in .env is never used.

  It also refreshes deploy\my-PictureScan.xml, a generic copy (defaults only, no login
  details) that is safe to commit to the public GitHub repo.
#>
param([switch]$DryRun, [switch]$BlankPassword)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$Name = 'PictureScan'
$TemplateDir = '/boot/config/plugins/dockerMan/templates-user'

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

$gitUrl = Get-Cfg 'gitHTTPS' 'https://github.com/dionmani/picturescan.git'
if ($gitUrl -notmatch 'github\.com[:/]([^/]+)/([^/.]+)') { throw "gitHTTPS '$gitUrl' is not a GitHub repo URL" }
$owner = $Matches[1].ToLower(); $repo = $Matches[2].ToLower()
$branch = Get-Cfg 'gitBranch' 'main'
$repoUrl = "https://github.com/$owner/$repo"
$Image = Get-Cfg 'IMAGE' "ghcr.io/$owner/${repo}:latest"

$share = Get-Cfg 'SHARE_PATH' '\\MCRAIDFACE\Storage\PictureScan-Scans'
$parts = $share.TrimStart('\').Split('\') | Where-Object { $_ }
if ($parts.Count -lt 2) { throw "SHARE_PATH '$share' should look like \\SERVER\Share\Folder" }
$scansDir = '/mnt/user/' + (($parts | Select-Object -Skip 1) -join '/')   # \\MCRAIDFACE\Storage\X -> /mnt/user/Storage/X
$containerPort = '8198'   # fixed inside the image

# ------------------------------------------------------------ the settings --
# Type: Port | Path | Variable.  Display: always (main form) | advanced ("Show more settings").
$Settings = @(
    @{ Type = 'Port'; Name = 'Web UI port'; Target = $containerPort; Default = '8198'; Value = (Get-Cfg 'APP_PORT' '8198'); Mode = 'tcp'
       Display = 'always'; Required = 'true'; Mask = 'false'
       Description = 'Port to open PictureScan in your browser: http://[server IP]:[this port]' },
    @{ Type = 'Path'; Name = 'Scans folder'; Target = '/scans'; Default = '/mnt/user/Storage/PictureScan-Scans'; Value = $scansDir; Mode = 'rw'
       Display = 'always'; Required = 'true'; Mask = 'false'
       Description = 'Where finished photos are saved, in Year/Date folders (full scans in _originals).' },
    @{ Type = 'Path'; Name = 'App data'; Target = '/data'; Default = '/mnt/user/appdata/picturescan'; Value = '/mnt/user/appdata/picturescan'; Mode = 'rw'
       Display = 'advanced'; Required = 'true'; Mask = 'false'
       Description = 'Working cache: scans waiting for review, and thumbnails.' },
    @{ Type = 'Variable'; Name = 'Scanner IP'; Target = 'SCANNER_IP'; Default = '192.168.1.25'; Value = (Get-Cfg 'SCANNER_IP' '192.168.1.25'); Mode = ''
       Display = 'always'; Required = 'true'; Mask = 'false'
       Description = 'IP address of the Brother scanner (eSCL / AirScan).' },
    @{ Type = 'Variable'; Name = 'Database server'; Target = 'DB_HOST'; Default = "${server}:1433"; Value = (Get-Cfg 'DB_HOST' ''); Mode = ''
       Display = 'always'; Required = 'true'; Mask = 'false'
       Description = 'SQL Server address as host:port.' },
    @{ Type = 'Variable'; Name = 'Database name'; Target = 'DB_NAME'; Default = 'scan'; Value = (Get-Cfg 'DB_NAME' ''); Mode = ''
       Display = 'always'; Required = 'true'; Mask = 'false'
       Description = 'Tables are created automatically on first start.' },
    @{ Type = 'Variable'; Name = 'Database user'; Target = 'DB_USER'; Default = ''; Value = (Get-Cfg 'DB_USER' ''); Mode = ''
       Display = 'always'; Required = 'true'; Mask = 'false'; Login = $true
       Description = 'SQL login. Needs CREATE TABLE the first time.' },
    @{ Type = 'Variable'; Name = 'Database password'; Target = 'DB_PASSWORD'; Default = ''; Value = $(if ($BlankPassword) { '' } else { Get-Cfg 'DB_PASSWORD' '' }); Mode = ''
       Display = 'always'; Required = 'true'; Mask = 'true'; Login = $true
       Description = 'Password for the SQL login (hidden in the Unraid UI).' },
    @{ Type = 'Variable'; Name = 'Network path shown in app'; Target = 'SHARE_PATH'; Default = '\\MCRAIDFACE\Storage\PictureScan-Scans'; Value = $share; Mode = ''
       Display = 'advanced'; Required = 'false'; Mask = 'false'
       Description = 'How the Scans folder is written on the Save screen and in the Library, so people can find files from their PCs.' },
    @{ Type = 'Variable'; Name = 'PUID'; Target = 'PUID'; Default = '99'; Value = '99'; Mode = ''
       Display = 'advanced'; Required = 'false'; Mask = 'false'
       Description = 'User ID the app runs as and saves files as. 99 = nobody (Unraid default).' },
    @{ Type = 'Variable'; Name = 'PGID'; Target = 'PGID'; Default = '100'; Value = '100'; Mode = ''
       Display = 'advanced'; Required = 'false'; Mask = 'false'
       Description = 'Group ID the app runs as. 100 = users (Unraid default).' }
)

# ------------------------------------------------------------- the template --
function Esc($s) { [Security.SecurityElement]::Escape([string]$s) }
function New-Template([bool]$public) {
    # $public: the generic copy for the GitHub repo - defaults only, no login details.
    $configs = foreach ($s in $Settings) {
        $value = if (-not $public) { $s.Value } elseif ($s.Login) { '' } else { $s.Default }
        '  <Config Name="{0}" Target="{1}" Default="{2}" Mode="{3}" Description="{4}" Type="{5}" Display="{6}" Required="{7}" Mask="{8}">{9}</Config>' -f `
            (Esc $s.Name), (Esc $s.Target), (Esc $s.Default), (Esc $s.Mode), (Esc $s.Description), $s.Type, $s.Display, $s.Required, $s.Mask, (Esc $value)
    }
    $overview = 'Scan a bed full of photos on the Brother scanner, auto-crop and straighten each one, name it, set the date it was taken (EXIF), and file it by scan date on the NAS.'
    $xml = @"
<?xml version="1.0"?>
<Container version="2">
  <Name>$Name</Name>
  <Repository>$(Esc $Image)</Repository>
  <Registry>$repoUrl/pkgs/container/$repo</Registry>
  <Network>bridge</Network>
  <MyIP/>
  <Shell>sh</Shell>
  <Privileged>false</Privileged>
  <Support>$repoUrl/issues</Support>
  <Project>$repoUrl</Project>
  <Overview>$(Esc $overview)</Overview>
  <Category>MediaApp:Photos Productivity:</Category>
  <WebUI>http://[IP]:[PORT:$containerPort]/</WebUI>
  <TemplateURL/>
  <Icon>https://raw.githubusercontent.com/$owner/$repo/$branch/app/web/icon.png</Icon>
  <ExtraParams/>
  <PostArgs/>
  <CPUset/>
  <DonateText/>
  <DonateLink/>
$($configs -join "`n")
</Container>
"@
    $xml -replace "`r", ''
}

# ------------------------------------------------------------------- write --
$utf8 = New-Object Text.UTF8Encoding $false
[IO.File]::WriteAllText((Join-Path $PSScriptRoot 'my-PictureScan.xml'), (New-Template $true), $utf8)

$tmp = Join-Path ([IO.Path]::GetTempPath()) ("picturescan-template-" + [guid]::NewGuid().ToString('N').Substring(0, 8) + '.xml')
[IO.File]::WriteAllText($tmp, (New-Template $false), $utf8)
[void][xml](Get-Content $tmp -Raw)   # fail here, not in Unraid, if the XML is broken

Write-Host "Template for $user@${server}:$TemplateDir/my-$Name.xml"
Write-Host "Image: $Image"
foreach ($s in $Settings) {
    $shown = if ($s.Mask -eq 'true') { if ($s.Value) { '******** (pre-filled)' } else { '(you type it in Unraid)' } } else { $s.Value }
    Write-Host ("  {0,-9} {1,-27} {2,-12} = {3}" -f $s.Type, $s.Name, $s.Target, $shown)
}

try {
    if ($DryRun) { Write-Host "`nDry run: nothing sent." -ForegroundColor Yellow; return }
    Write-Host "`n==> Copying template to $server" -ForegroundColor Cyan
    # One ssh session: make the folder if needed, write the file from stdin, show it.
    # (ssh asks for the password on the console, so feeding the file on stdin is fine.)
    $remoteCmd = "mkdir -p $TemplateDir && cat > $TemplateDir/my-$Name.xml && ls -l $TemplateDir/my-$Name.xml"
    cmd /c "ssh $user@$server `"$remoteCmd`" < `"$tmp`""
    if ($LASTEXITCODE) { throw "Copy failed (ssh exit code $LASTEXITCODE)" }
    Write-Host @"

Template installed. To set up the container:
  1. Unraid web UI > Docker > Add Container
  2. Template: pick "$Name" (under User templates)
  3. Check the values, then Apply
"@ -ForegroundColor Green
}
finally {
    Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
}
