<#
.SYNOPSIS
    Start Chrome with the DevTools debugging port open so Apply Assistant can read your tabs.

.DESCRIPTION
    Chrome only exposes --remote-debugging-port for the instance that owns its
    user-data directory. So this script launches Chrome against a dedicated
    profile (data\chrome-profile by default). Sign in to LinkedIn / Workday /
    the company portal once in that window; the session is remembered.

    Use -UseDefaultProfile to attach to your normal profile instead — that
    requires every other Chrome window to be closed first.

.EXAMPLE
    .\scripts\launch_chrome.ps1
    .\scripts\launch_chrome.ps1 -Port 9333 -StartUrl "https://www.linkedin.com/jobs/"
#>
param(
    [int]$Port = 9222,
    [string]$StartUrl = "https://www.google.com",
    [string]$ProfileDir,
    [switch]$UseDefaultProfile
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

# Chrome answers the DevTools protocol only for a Host header of "localhost"
# (a bare IP gets a 404), and a configured system proxy must not swallow the
# loopback request -- Invoke-WebRequest -Proxy $null still uses the system
# proxy on Windows PowerShell 5.1, so go through HttpWebRequest directly.
function Test-CdpEndpoint {
    param([int]$CdpPort)
    try {
        $request = [System.Net.HttpWebRequest]::Create("http://localhost:$CdpPort/json/version")
        $request.Proxy = $null
        $request.Timeout = 2000
        $response = $request.GetResponse()
        $ok = [int]$response.StatusCode -eq 200
        $response.Close()
        return $ok
    } catch {
        return $false
    }
}

if (-not $ProfileDir) {
    $ProfileDir = Join-Path $root "data\chrome-profile"
}

# Honour .env if it sets a port / chrome path.
$envFile = Join-Path $root ".env"
if (Test-Path $envFile) {
    foreach ($line in Get-Content $envFile) {
        if ($line -match '^\s*APPLY_CDP_PORT\s*=\s*(\d+)\s*$' -and -not $PSBoundParameters.ContainsKey('Port')) {
            $Port = [int]$Matches[1]
        }
        if ($line -match '^\s*APPLY_CHROME_PATH\s*=\s*(.+?)\s*$') {
            $chromeFromEnv = $Matches[1]
        }
    }
}

function Find-Chrome {
    if ($chromeFromEnv -and (Test-Path $chromeFromEnv)) { return $chromeFromEnv }
    $candidates = @(
        "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
        "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
        "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe"
    )
    foreach ($candidate in $candidates) {
        if (Test-Path $candidate) { return $candidate }
    }
    $cmd = Get-Command chrome -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

# Already listening?
if (Test-CdpEndpoint -CdpPort $Port) {
    Write-Host "Chrome is already debuggable on port $Port." -ForegroundColor Green
    exit 0
}

$chrome = Find-Chrome
if (-not $chrome) {
    Write-Error "Could not find chrome.exe. Set APPLY_CHROME_PATH in .env or pass the path."
}

if ($UseDefaultProfile) {
    $running = Get-Process chrome -ErrorAction SilentlyContinue
    if ($running) {
        Write-Warning "Chrome is already running. Close every Chrome window, then re-run with -UseDefaultProfile."
        exit 1
    }
    $arguments = @("--remote-debugging-port=$Port", $StartUrl)
    Write-Host "Launching Chrome with your default profile on port $Port..." -ForegroundColor Cyan
} else {
    New-Item -ItemType Directory -Force -Path $ProfileDir | Out-Null
    $arguments = @(
        "--remote-debugging-port=$Port",
        "--user-data-dir=$ProfileDir",
        "--no-first-run",
        "--no-default-browser-check",
        $StartUrl
    )
    Write-Host "Launching Chrome on port $Port with profile:" -ForegroundColor Cyan
    Write-Host "  $ProfileDir" -ForegroundColor DarkGray
}

Start-Process -FilePath $chrome -ArgumentList $arguments | Out-Null

for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Milliseconds 500
    if (Test-CdpEndpoint -CdpPort $Port) {
        Write-Host "Connected. Apply Assistant can now read this Chrome's tabs." -ForegroundColor Green
        exit 0
    }
}

Write-Warning "Chrome started but the debugging port never opened. Close all Chrome windows and try again."
exit 1
