#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT="${1:-${PORT:-8787}}"
exec python3 "${DIR}/server.py" --host 127.0.0.1 --port "${PORT}"
