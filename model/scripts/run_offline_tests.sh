#!/usr/bin/env bash
# Single reproducible offline test command (V2.5 Priority 13)
# Requires ZERO external network calls.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH="."
export SPORTS_MODEL_OFFLINE="1"
python3 run.py test-offline
