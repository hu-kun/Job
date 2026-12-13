#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

export PYTHONPATH=src:.
export PYTHONDONTWRITEBYTECODE=1

.venv/bin/coverage erase
.venv/bin/coverage run --branch --source=job_agent -m unittest discover -s tests
.venv/bin/coverage report -m
