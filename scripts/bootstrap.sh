#!/usr/bin/env bash
# Zero-touch bootstrap for Prompt2Reel (macOS / Linux).
#
# A user pastes the repo link into Antigravity and the agent runs this
# one script - nothing is installed by hand first:
#   - uv (Astral's standalone installer) if it is not on PATH
#     (uv then fetches Python 3.12 itself, so no Python install)
#   - .venv with Python 3.12, requirements.txt via `uv pip install`
#   - Kokoro voices (default ON, --no-kokoro to skip): kokoro-onnx +
#     model files into assets/voices/ - free, offline, no key, so the
#     out-of-the-box voice works with zero accounts
#   - ffmpeg/ffprobe into .tools/ffmpeg/ (no winget/brew/apt, no
#     terminal restart)
#   - scripts/install.py + scripts/doctor.py
#
# Usage:
#   bash scripts/bootstrap.sh [--with-kokoro] [--no-kokoro]
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

WITH_KOKORO=1
for arg in "$@"; do
  case "$arg" in
    --with-kokoro) WITH_KOKORO=1 ;;
    --no-kokoro) WITH_KOKORO=0 ;;
    --help|-h)
      echo "Usage: bash scripts/bootstrap.sh [--with-kokoro] [--no-kokoro]"
      echo "  Kokoro voices are installed by default; --no-kokoro skips them."
      exit 0
      ;;
    *) echo "error: unknown argument: $arg" >&2; exit 2 ;;
  esac
done

# 1. uv - Astral's official standalone installer.
if ! command -v uv >/dev/null 2>&1; then
  echo "==> Installing uv (Astral's standalone installer)..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi
command -v uv >/dev/null 2>&1 || {
  echo "error: uv install failed - install uv by hand from https://astral.sh/uv/ and re-run this script." >&2
  exit 1
}

# 2. Virtualenv with Python 3.12 (uv downloads Python itself if needed).
# --seed installs pip into the venv: uv venvs ship WITHOUT pip, and
# scripts/install.py installs dependencies with `python -m pip`
# (verified by a live bootstrap run: without this, install.py fails
# with "No module named pip").
if [ ! -d .venv ]; then
  echo "==> Creating .venv with Python 3.12 (uv fetches Python if needed)..."
  uv venv --seed --python 3.12 .venv
fi
VENV_PY="$REPO_ROOT/.venv/bin/python"
# A pre-existing .venv may have been created without --seed: make sure
# pip exists before anything calls `python -m pip`.
if ! "$VENV_PY" -m pip --version >/dev/null 2>&1; then
  echo "==> Installing pip into .venv (uv venvs ship without it)..."
  uv pip install --python "$VENV_PY" pip
fi

# 3. Requirements.
echo "==> Installing requirements into .venv..."
uv pip install --python "$VENV_PY" -r requirements.txt

# 4. Kokoro voices (default on): the zero-key out-of-the-box voice.
if [ "$WITH_KOKORO" = 1 ]; then
  echo "==> Installing Kokoro voices (free, offline, no key)..."
  uv pip install --python "$VENV_PY" "kokoro-onnx==0.6.1"
  "$VENV_PY" scripts/fetch_kokoro.py
else
  echo "==> Skipping Kokoro voices (--no-kokoro)."
fi

# 5. ffmpeg/ffprobe into .tools/ffmpeg/ (no package manager, no restart).
echo "==> Fetching ffmpeg/ffprobe into .tools/ffmpeg/..."
"$VENV_PY" scripts/fetch_ffmpeg.py

# 6. Install skills + verify.
echo "==> Running scripts/install.py..."
"$VENV_PY" scripts/install.py --host antigravity
echo "==> Running scripts/doctor.py..."
"$VENV_PY" scripts/doctor.py

echo ""
echo "Ready - open a new Antigravity chat to start"
