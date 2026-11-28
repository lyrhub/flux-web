#!/bin/bash
# 纯 API 用法示例：提交任务 -> 轮询 -> 下载图片
set -euo pipefail
BASE="${BASE:-http://127.0.0.1:8000}"

echo "1) 提交"
TID=$(curl -s -X POST "$BASE/api/generate" \
  -H 'Content-Type: application/json' \
  -d '{"prompt":"a photorealistic red fox in snow, golden hour, shallow depth of field","width":512,"height":512,"steps":1}' \
  | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')
echo "   task id = $TID"

echo "2) 轮询"
while :; do
  S=$(curl -s "$BASE/api/task/$TID")
  ST=$(echo "$S" | python3 -c 'import sys,json;print(json.load(sys.stdin)["status"])')
  echo "   $ST"
  [ "$ST" = "done" ] || [ "$ST" = "failed" ] && break
  sleep 5
done

echo "$S"
URL=$(echo "$S" | python3 -c 'import sys,json;d=json.load(sys.stdin);print(d.get("url",""))')
[ -n "$URL" ] && curl -s -o "out_$TID.png" "$BASE$URL" && echo "3) 已保存 out_$TID.png"