#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PYTHONPATH=src:. PYTHONDONTWRITEBYTECODE=1 \
    .venv/bin/python -m unittest discover -s tests -v
