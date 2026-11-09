#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
PYTHON="${PYTHON:-python3}"
VENV="${VENV:-.venv}"

if [[ ! -x "$VENV/bin/python" ]]; then
  "$PYTHON" -m venv "$VENV"
fi

# CPU wheels avoid downloading several GB of CUDA runtime libraries.
"$VENV/bin/python" -m pip install --upgrade pip
"$VENV/bin/python" -m pip install --index-url https://download.pytorch.org/whl/cpu \
  torch==2.8.0 torchaudio==2.8.0 torchvision==0.23.0
"$VENV/bin/python" -m pip install --no-cache-dir -r requirements.txt
"$VENV/bin/python" -c 'import torch, torchaudio, torchvision, whisperx; print("torch", torch.__version__); print("torchaudio", torchaudio.__version__); print("torchvision", torchvision.__version__); print("WhisperX import OK")'
