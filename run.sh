#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
if [ ! -f .venv/bin/python ] || [ ! -f .venv/pyvenv.cfg ] || ! grep -qx 'fall-monitor-v4-gpu' .installed 2>/dev/null || grep -qi 'include-system-site-packages = true' .venv/pyvenv.cfg; then
  python3 -m venv .venv
  rm -f .installed
  .venv/bin/python -m pip install -r requirements.txt
  .venv/bin/python -m pip check
  .venv/bin/python -c 'import torch; assert torch.cuda.is_available(), "NVIDIA GPU/CUDA is required; CPU inference is disabled."'
  printf '%s\n' 'fall-monitor-v4-gpu' > .installed
fi
export FALL_OPEN_BROWSER=1
exec .venv/bin/python app.py
