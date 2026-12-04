<#
.SYNOPSIS
    AgentSwitch v0.1 Windows installer.
.DESCRIPTION
    Creates a local .venv (or uses system Python), installs AgentSwitch in editable mode,
    optionally installs global hotkeys (pynput), audio capture (sounddevice + numpy),
    and local ASR (onnx-asr or faster-whisper), and prepares config.toml.
.EXAMPLE
    .\scripts\install_windows.ps1 -Mode standard
    .\scripts\install_windows.ps1 -Mode onnx
    .\scripts\install_windows.ps1 -Mode whisper
    .\scripts\install_windows.ps1 -Mode minimal
#>
param(
    [ValidateSet("minimal", "standard", "onnx", "whisper")]
    [string]$Mode = "standard",
    [string]$PythonExe = ""
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

Write-Host "=== AgentSwitch v0.1 Windows Setup (Mode: $Mode) ===" -ForegroundColor Cyan

function Find-Python {
    param([string]$Requested)
    if ($Requested -and (Test-Path $Requested)) { return $Requested }

    $candidates = @(
        "C:\Users\$env:USERNAME\Anaconda3\python.exe",
        "C:\Users\$env:USERNAME\miniconda3\python.exe",
        "C:\Users\$env:USERNAME\AppData\Local\Programs\Python\Python312\python.exe",
        "C:\Users\$env:USERNAME\AppData\Local\Programs\Python\Python311\python.exe",
        "C:\Users\$env:USERNAME\AppData\Local\Programs\Python\Python310\python.exe",
        "C:\Users\$env:USERNAME\AppData\Local\Programs\Python\Python39\python.exe",
        "C:\Users\$env:USERNAME\AppData\Local\Programs\Python\Python38\python.exe"
    )
    foreach ($c in $candidates) {
        if (Test-Path $c) { return $c }
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notlike "*WindowsApps*") { return $cmd.Source }
    throw "No usable Python 3.8+ interpreter found. Please install Python 3.10+ from python.org."
}

$Py = Find-Python -Requested $PythonExe
Write-Host "Using Python: $Py" -ForegroundColor Green
& $Py --version

$VenvDir = Join-Path $ProjectRoot ".venv"
$VenvPy = Join-Path $VenvDir "Scripts\python.exe"

if (-not (Test-Path $VenvPy)) {
    Write-Host "Creating virtual environment in .venv ..." -ForegroundColor Cyan
    & $Py -m venv $VenvDir
}

Write-Host "Upgrading pip..." -ForegroundColor Cyan
& $VenvPy -m pip install --upgrade pip setuptools wheel

Write-Host "Installing AgentSwitch core (editable)..." -ForegroundColor Cyan
& $VenvPy -m pip install --no-build-isolation -e .

switch ($Mode) {
    "minimal" {
        Write-Host "Minimal mode: zero external dependencies installed (text command mode)." -ForegroundColor Yellow
    }
    "standard" {
        Write-Host "Installing Windows global hotkeys, Crew WebView UI, UIA native voice trigger, and audio capture..." -ForegroundColor Cyan
        & $VenvPy -m pip install pynput pywebview sounddevice numpy uiautomation
    }
    "onnx" {
        Write-Host "Installing Windows hotkeys + Crew UI + UIA + audio + onnx-asr (Parakeet TDT 0.6B v3)..." -ForegroundColor Cyan
        & $VenvPy -m pip install pynput pywebview sounddevice numpy uiautomation "onnx-asr[cpu,hub]"
    }
    "whisper" {
        Write-Host "Installing Windows hotkeys + Crew UI + UIA + audio + faster-whisper..." -ForegroundColor Cyan
        & $VenvPy -m pip install pynput pywebview sounddevice numpy uiautomation "tokenizers<0.21" "av<14" faster-whisper
    }
}

$ConfigPath = Join-Path $ProjectRoot "config.toml"
$ExampleConfig = Join-Path $ProjectRoot "config.example.toml"
if (-not (Test-Path $ConfigPath) -and (Test-Path $ExampleConfig)) {
    Copy-Item $ExampleConfig $ConfigPath
    Write-Host "Created default config.toml from config.example.toml" -ForegroundColor Green
}

$ExtDir = Join-Path $ProjectRoot "extension"
Write-Host ""
Write-Host "=== Setup Complete! ===" -ForegroundColor Green
Write-Host "1. Load the Chrome/Edge extension:" -ForegroundColor White
Write-Host "   - Open chrome://extensions or edge://extensions"
Write-Host "   - Enable 'Developer mode'"
Write-Host "   - Click 'Load unpacked' and select:"
Write-Host "     $ExtDir" -ForegroundColor Yellow
Write-Host "2. Start AgentSwitch:" -ForegroundColor White
Write-Host "   .\scripts\start_windows.bat" -ForegroundColor Yellow
