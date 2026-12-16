[CmdletBinding()]
param(
    [string]$Source,
    [string]$Destination,
    [switch]$Zip,
    [switch]$Force
)

$ErrorActionPreference = "Stop"

$scriptDir = $PSScriptRoot
if (-not $scriptDir) {
    $scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
}
if (-not $Source) {
    $Source = $scriptDir
}
if (-not $Destination) {
    $Destination = Join-Path (Split-Path -Parent $scriptDir) "pdf-tutor-install-clean"
}

if (-not (Test-Path -LiteralPath $Source -PathType Container)) {
    throw "Source folder not found: $Source"
}

# Fail early if a build context is incomplete. Previously a stale source folder
# was missing PDFcombo-ssl/chat_app, which broke Dockerfile.chat with
# "stat chat_app/: file does not exist".
$requiredPaths = @(
    "PDFcombo-ssl\Dockerfile.chat",
    "PDFcombo-ssl\chat_app\main.py",
    "PDFcombo-ssl\pipertalk\__init__.py",
    "PDFcombo-ssl\Dockerfile.pdf-reader",
    "PDFcombo-ssl\pdf_reader_app\main.py",
    "PDFcombo-ssl\Dockerfile.pdf-tutor",
    "PDFcombo-ssl\Dockerfile.pdf2audio",
    "PDFcombo-ssl\pdf2audio_app\main.py",
    "PDFcombo-ssl\mcp-client-distributor-chat\app.py",
    "PDFcombo-ssl\services\pdf2audio\Dockerfile.mcp"
)
foreach ($required in $requiredPaths) {
    $requiredPath = Join-Path $Source $required
    if (-not (Test-Path -LiteralPath $requiredPath)) {
        throw "Install source is incomplete; missing $required"
    }
}

if (Test-Path -LiteralPath $Destination) {
    if (-not $Force) {
        throw "Destination already exists: $Destination. Use -Force to replace it."
    }
    Remove-Item -LiteralPath $Destination -Recurse -Force
}
New-Item -ItemType Directory -Path $Destination -Force | Out-Null

# Copy only the install bundle. Runtime data is deliberately not copied.
foreach ($name in @(".env.example", ".gitignore", "docker-compose.yml", "INSTALL.md", "make-clean-install.ps1", "PDFcombo-ssl")) {
    $path = Join-Path $Source $name
    if (-not (Test-Path -LiteralPath $path)) {
        continue
    }
    Copy-Item -LiteralPath $path -Destination $Destination -Recurse -Force
}

$runtimeFileRegex = '(?i)(\.(sqlite3|sqlite|db|db3)(-.*)?$|\.onnx(\.json)?$|\.pdf$|\.wav$|\.mp3$|\.log$|\.bak.*$|^original\.pdf$|^responses\.json$|^\.env$)'
Get-ChildItem -LiteralPath $Destination -Recurse -File -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -match $runtimeFileRegex } |
    Remove-Item -Force -ErrorAction SilentlyContinue

foreach ($cache in @("__pycache__", ".git", ".pytest_cache", "node_modules")) {
    Get-ChildItem -LiteralPath $Destination -Recurse -Directory -Filter $cache -ErrorAction SilentlyContinue |
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
}

# Keep the mounted folders present but empty on the new device.
foreach ($folder in @(
    "PDFcombo-ssl\data",
    "workspace\flash-gen-data",
    "workspace\pdf-tutor-data",
    "workspace\flashcard",
    "workspace\pdf2audio-data",
    "workspace\mcp-distributor-data"
)) {
    $path = Join-Path $Destination $folder
    New-Item -ItemType Directory -Path $path -Force | Out-Null
    $gitkeep = Join-Path $path ".gitkeep"
    if (-not (Test-Path -LiteralPath $gitkeep)) {
        Set-Content -LiteralPath $gitkeep -Value "" -Encoding ASCII
    }
}

$leftovers = Get-ChildItem -LiteralPath $Destination -Recurse -File -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -match $runtimeFileRegex }
if ($leftovers) {
    $leftovers | ForEach-Object { Write-Error $_.FullName }
    throw "Clean package still contains runtime files."
}

Write-Host "Clean install folder created: $Destination"

if ($Zip) {
    $zipPath = "$Destination.zip"
    if (Test-Path -LiteralPath $zipPath) {
        Remove-Item -LiteralPath $zipPath -Force
    }
    Compress-Archive -Path (Join-Path $Destination "*") -DestinationPath $zipPath -CompressionLevel Optimal
    Write-Host "Clean install zip created: $zipPath"
}
