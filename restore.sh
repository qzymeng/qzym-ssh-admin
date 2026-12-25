#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
umask 077
command -v python3 >/dev/null || { echo "请安装 Python 3：apt install python3"; exit 1; }
exec python3 -I ops/manage.py restore "$@"
