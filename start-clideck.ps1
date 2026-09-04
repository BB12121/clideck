param(
    [int]$Port = 7878,
    [string]$HostName = "127.0.0.1",
    [switch]$Lan,
    [string]$MobileToken,
    [switch]$UnsafeNoMobileToken,
    [switch]$NoBrowser,
    [switch]$Help,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$RemainingArgs
)

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

if ($Help -or ($RemainingArgs -contains "--help")) {
    Write-Host "Usage: .\CliDeck.cmd [-Lan] [-Port 7878] [-HostName 127.0.0.1] [-MobileToken auto|<token>] [-UnsafeNoMobileToken] [-NoBrowser]"
    Write-Host ""
    Write-Host "Starts CliDeck, installs local dependencies if needed, and opens the web console."
    Write-Host ""
    Write-Host "Mobile examples:"
    Write-Host "  .\CliDeck.cmd -Lan"
    Write-Host "  .\CliDeck.cmd -HostName 0.0.0.0 -Port 7878 -MobileToken auto"
    exit 0
}

if ($Lan) {
    $HostName = "0.0.0.0"
}

if ($RemainingArgs.Count -gt 0) {
    throw "Unknown argument(s): $($RemainingArgs -join ' ')"
}

function Find-Python {
    $commands = @(
        @{ File = "py"; Args = @("-3") },
        @{ File = "python"; Args = @() },
        @{ File = "python3"; Args = @() }
    )

    foreach ($command in $commands) {
        $resolved = Get-Command $command.File -ErrorAction SilentlyContinue
        if (-not $resolved) {
            continue
        }

        try {
            & $command.File @($command.Args + @("-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)")) | Out-Null
            if ($LASTEXITCODE -eq 0) {
                return $command
            }
        }
        catch {
            continue
        }
    }

    throw "Python 3.10 or newer was not found. Install Python from https://www.python.org/downloads/ and run CliDeck.cmd again."
}

function Test-CliDeckReady {
    param([string]$Url)

    try {
        $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 1
        return ($response.StatusCode -ge 200 -and $response.StatusCode -lt 500)
    }
    catch {
        return $false
    }
}

function New-MobileToken {
    $bytes = New-Object 'byte[]' 24
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $rng.GetBytes($bytes)
    }
    finally {
        $rng.Dispose()
    }
    return [Convert]::ToBase64String($bytes).TrimEnd("=").Replace("+", "-").Replace("/", "_")
}

function Get-LanUrls {
    param([int]$Port)

    $urls = @()
    try {
        $addresses = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop |
            Where-Object {
                $_.IPAddress -notlike "127.*" -and
                $_.IPAddress -notlike "169.254.*" -and
                $_.PrefixOrigin -ne "WellKnown"
            } |
            Select-Object -ExpandProperty IPAddress -Unique
        foreach ($address in $addresses) {
            $urls += "http://${address}:${Port}/agent-console/"
        }
    }
    catch {
        return @()
    }
    return $urls
}

if ($Lan -and $HostName -eq "127.0.0.1") {
    $HostName = "0.0.0.0"
}

if ($Lan -and [string]::IsNullOrWhiteSpace($MobileToken) -and -not $UnsafeNoMobileToken) {
    $MobileToken = "auto"
}

$ResolvedMobileToken = ""
if (-not [string]::IsNullOrWhiteSpace($MobileToken)) {
    if ($MobileToken -eq "auto") {
        $ResolvedMobileToken = New-MobileToken
    }
    else {
        $ResolvedMobileToken = $MobileToken
    }
}

if (($HostName -eq "0.0.0.0" -or $Lan) -and [string]::IsNullOrWhiteSpace($ResolvedMobileToken) -and -not $UnsafeNoMobileToken) {
    throw "LAN mode requires -MobileToken auto, -MobileToken <value>, or -UnsafeNoMobileToken."
}

$BindHost = $HostName
$BrowserHost = if ($HostName -eq "0.0.0.0") { "127.0.0.1" } else { $HostName }
$Url = "http://${BrowserHost}:${Port}/agent-console/"
$MobileLanMode = ($HostName -eq "0.0.0.0" -or $Lan)

$UnsafeValue = if ($UnsafeNoMobileToken) { "true" } else { "false" }
$env:CLIDECK_MOBILE_TOKEN = $ResolvedMobileToken
$env:CLIDECK_SERVER_HOST = $HostName
$env:CLIDECK_SERVER_PORT = [string]$Port
$env:CLIDECK_UNSAFE_NO_MOBILE_TOKEN = $UnsafeValue
if ($env:COMPUTERNAME) {
    $env:CLIDECK_SERVER_NAME = $env:COMPUTERNAME
}

if (-not $MobileLanMode -and (Test-CliDeckReady $Url)) {
    Write-Host "CliDeck is already running at $Url"
    if (-not $NoBrowser) {
        Start-Process $Url
    }
    exit 0
}

$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"

if (-not (Test-Path $VenvPython)) {
    $python = Find-Python
    Write-Host "Creating local virtual environment..."
    & $python.File @($python.Args + @("-m", "venv", ".venv"))
}

Write-Host "Installing CliDeck dependencies..."
& $VenvPython -m pip install -e .
if ($LASTEXITCODE -ne 0) {
    throw "Dependency installation failed."
}

Write-Host "Installing bundled BiliNote backend dependencies..."
& $VenvPython -m pip install -r (Join-Path $Root "requirements-bilinote.txt")
if ($LASTEXITCODE -ne 0) {
    throw "BiliNote backend dependency installation failed."
}

Write-Host "Starting CliDeck at $Url"
if ($MobileLanMode) {
    Write-Host ""
    Write-Host "Mobile LAN mode is enabled."
    Write-Host "Desktop pairing page: ${Url}pair"
    $lanUrls = Get-LanUrls -Port $Port
    foreach ($lanUrl in $lanUrls) {
        Write-Host "Phone URL: $lanUrl"
    }
    if (-not [string]::IsNullOrWhiteSpace($ResolvedMobileToken)) {
        Write-Host "Mobile token: $ResolvedMobileToken"
        Write-Host "Keep this token private. Restart with -MobileToken auto to rotate it."
        Write-Host "Open Mobile QR inside the CliDeck window to pair the Android app."
    }
    elseif ($UnsafeNoMobileToken) {
        Write-Host "WARNING: Mobile token auth is disabled for development."
    }
}
Write-Host "Keep this window open while using CliDeck. Press Ctrl+C here to stop it."

$openBrowser = {
    param([string]$TargetUrl)

    for ($i = 0; $i -lt 60; $i++) {
        try {
            $response = Invoke-WebRequest -Uri $TargetUrl -UseBasicParsing -TimeoutSec 1
            if ($response.StatusCode -ge 200 -and $response.StatusCode -lt 500) {
                Start-Process $TargetUrl
                return
            }
        }
        catch {
            Start-Sleep -Milliseconds 500
        }
    }

    Start-Process $TargetUrl
}

$job = $null
if (-not $NoBrowser) {
    $job = Start-Job -ScriptBlock $openBrowser -ArgumentList $Url
}

try {
    & $VenvPython -m uvicorn app:app --host $BindHost --port $Port
}
finally {
    if ($job -and $job.State -eq "Running") {
        Stop-Job $job | Out-Null
    }
    if ($job) {
        Remove-Job $job -Force -ErrorAction SilentlyContinue
    }
}
