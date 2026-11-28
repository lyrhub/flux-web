#!/bin/bash
# 前台启动服务（开发/单机用）。生产环境建议交给 supervisor / systemd 托管。
#   ./serve.sh            默认 8000 端口
#   ./serve.sh 9000
set -euo pipefail
cd "$(dirname "$0")"

PORT="${1:-8000}"
PY="${PYTHON:-python3}"

mkdir -p outputs
echo "启动 http://127.0.0.1:$PORT  （首次生成要先把权重读进内存，会多等几分钟）"
exec "$PY" app.py "$PORT"