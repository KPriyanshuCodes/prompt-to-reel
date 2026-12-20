# Zero-touch bootstrap for Prompt2Reel (Windows).
#
# A user pastes the repo link into Antigravity and the agent runs this
# one script - nothing is installed by hand first:
#   - uv (Astral's standalone installer) if it is not on PATH
#     (uv then fetches Python 3.12 itself, so no Python install)
#   - .venv with Python 3.12, requirements.txt via `uv pip install`
#   - Kokoro voices (default ON, -NoKokoro to skip): kokoro-onnx +
#     model files into assets/voices/ - free, offline, no key, so the
#     out-of-the-box voice works with zero accounts
#   - ffmpeg/ffprobe into .tools/ffmpeg/ (no winget, no terminal restart)
#   - scripts/install.py + scripts/doctor.py
#
# Usage:
#   powershell -ExecutionPolicy ByPass -File scripts/bootstrap.ps1 [-WithKokoro] [-NoKokoro]
[CmdletBinding()]
param(
  [switch]$WithKokoro,
  [switch]$NoKokoro
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
# Windows PowerShell does not stop when a native command (uv, python)
# exits non-zero, even with $ErrorActionPreference = "Stop" - check
# the exit code explicitly so a failed step never reports "Ready".
function Invoke-Checked {
  param([string]$What, [scriptblock]$Command)
  & $Command
  if ($LASTEXITCODE -ne 0) { throw "$What failed (exit code $LASTEXITCODE)." }
}

Set-Location $RepoRoot

# Kokoro voices are installed by default; -NoKokoro skips them.
$WithKokoroInstall = -not $NoKokoro

# 1. uv - Astral's official standalone installer.
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
  Write-Host "==> Installing uv (Astral's standalone installer)..."
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
  throw "uv install failed - install uv by hand from https://astral.sh/uv/ and re-run this script."
}

# 2. Virtualenv with Python 3.12 (uv downloads Python itself if needed).
# --seed installs pip into the venv: uv venvs ship WITHOUT pip, and
# scripts/install.py installs dependencies with `python -m pip`
# (verified by a live bootstrap run: without this, install.py fails
# with "No module named pip").
if (-not (Test-Path .venv)) {
  Write-Host "==> Creating .venv with Python 3.12 (uv fetches Python if needed)..."
  Invoke-Checked "uv venv" { uv venv --seed --python 3.12 .venv }
}
$VenvPy = Join-Path $RepoRoot ".venv\Scripts\python.exe"
# A pre-existing .venv may have been created without --seed: make sure
# pip exists before anything calls `python -m pip`.
try {
  & $VenvPy -m pip --version | Out-Null
} catch {
  Write-Host "==> Installing pip into .venv (uv venvs ship without it)..."
  Invoke-Checked "pip install into .venv" { uv pip install --python $VenvPy pip }
}

# 3. Requirements.
Write-Host "==> Installing requirements into .venv..."
Invoke-Checked "requirements install" { uv pip install --python $VenvPy -r requirements.txt }

# 4. Kokoro voices (default on): the zero-key out-of-the-box voice.
if ($WithKokoroInstall) {
  Write-Host "==> Installing Kokoro voices (free, offline, no key)..."
  Invoke-Checked "Kokoro install" { uv pip install --python $VenvPy "kokoro-onnx==0.6.1" }
  Invoke-Checked "Kokoro model download" { & $VenvPy scripts/fetch_kokoro.py }
} else {
  Write-Host "==> Skipping Kokoro voices (-NoKokoro)."
}

# 5. ffmpeg/ffprobe into .tools/ffmpeg/ (no winget, no terminal restart).
Write-Host "==> Fetching ffmpeg/ffprobe into .tools/ffmpeg/..."
Invoke-Checked "ffmpeg download" { & $VenvPy scripts/fetch_ffmpeg.py }

# 6. Install skills + verify.
Write-Host "==> Running scripts/install.py..."
Invoke-Checked "install.py" { & $VenvPy scripts/install.py --host antigravity }
Write-Host "==> Running scripts/doctor.py..."
Invoke-Checked "doctor.py" { & $VenvPy scripts/doctor.py }

Write-Host ""
Write-Host "Ready - open a new Antigravity chat to start"
