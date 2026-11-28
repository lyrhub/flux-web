#!/bin/bash
# 下载生图权重到本地。默认 SDXL-Turbo（约 13GB），可选 FLUX.1-schnell（约 34GB）。
#
# 用法:
#   ./scripts/download_model.sh              # sdXL-turbo -> ./models/sdxl-turbo
#   ./scripts/download_model.sh flux         # FLUX.1-schnell -> ./models/FLUX.1-schnell
#   HF_ENDPOINT=https://hf-mirror.com ./scripts/download_model.sh   # 国内镜像
set -euo pipefail

KIND="${1:-sdxl}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

case "$KIND" in
  sdxl) REPO="stabilityai/sdxl-turbo"; TARGET="$ROOT/models/sdxl-turbo" ;;
  flux) REPO="black-forest-labs/FLUX.1-schnell"; TARGET="$ROOT/models/FLUX.1-schnell" ;;
  *) echo "未知模型: $KIND（可选 sdxl | flux）" >&2; exit 1 ;;
esac

mkdir -p "$TARGET"

echo "[1/2] 下载 $REPO -> $TARGET"
if command -v hf >/dev/null 2>&1; then
  hf download "$REPO" --local-dir "$TARGET"
else
  # 老版本 CLI 名字
  huggingface-cli download "$REPO" --local-dir "$TARGET"
fi

echo "[2/2] 校验目录"
test -f "$TARGET/model_index.json" || { echo "缺少 model_index.json，下载不完整" >&2; exit 1; }
du -sh "$TARGET"
echo "完成。启动： MODEL_PATH=$TARGET ./serve.sh"