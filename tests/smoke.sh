#!/bin/bash
# 冒烟测试：不起模型、不下载权重，只验证服务骨架与接口契约。
# 本地：./tests/smoke.sh     CI：由 .github/workflows/ci.yml 调用
set -euo pipefail
cd "$(dirname "$0")/.."

PORT="${PORT:-8010}"
PY="${PYTHON:-python3}"
TMP="$(mktemp -d)"
export DB_PATH="$TMP/smoke.db"
export OUT_DIR="$TMP/outputs"
export MODEL_PATH="$TMP/no-model"     # 故意指空目录：断言「入队成功、推理失败」也算通过
mkdir -p "$OUT_DIR"

"$PY" app.py "$PORT" >"$TMP/server.log" 2>&1 &
PID=$!
trap 'kill "$PID" 2>/dev/null || true; rm -rf "$TMP"' EXIT

fail() { echo "FAIL: $1"; echo "--- server.log ---"; tail -20 "$TMP/server.log"; exit 1; }
ok()   { echo "ok  - $1"; }
jq_()  { "$PY" -c "import sys,json;d=json.load(sys.stdin);print($1)"; }

# 等端口
for _ in $(seq 1 60); do
  curl -sf "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1 && break
  sleep 0.5
done

# 1. 存活探针
H=$(curl -sf "http://127.0.0.1:$PORT/healthz") || fail "GET /healthz 无响应"
[ "$(echo "$H" | jq_ 'd["ok"]')" = "True" ] || fail "healthz.ok 不是 true: $H"
ok "/healthz"

# 2. 首页
PAGE=$(curl -sf "http://127.0.0.1:$PORT/") || fail "GET / 无响应"
echo "$PAGE" | grep -q "SDXL" || fail "首页不是预期页面"
ok "/ 返回前端页面"

# 3. 状态
S=$(curl -sf "http://127.0.0.1:$PORT/api/status") || fail "GET /api/status 无响应"
[ "$(echo "$S" | jq_ 'd["kind"]')" = "sdxl" ] || fail "status.kind 异常: $S"
[ "$(echo "$S" | jq_ 'd["max_size"]')" = "768" ] || fail "status.max_size 异常: $S"
ok "/api/status 默认 sdxl / 768"

# 4. 空提示词必须 400
CODE=$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$PORT/api/generate" \
  -H 'Content-Type: application/json' -d '{"prompt":"  "}')
[ "$CODE" = "400" ] || fail "空提示词应返回 400，实际 $CODE"
ok "空提示词 -> 400"

# 5. 超范围参数被夹取（9999 -> 768，步数 99 -> 4）
R=$(curl -sf -X POST "http://127.0.0.1:$PORT/api/generate" \
  -H 'Content-Type: application/json' \
  -d '{"prompt":"smoke test","width":9999,"height":9999,"steps":99}') || fail "POST /api/generate 失败"
TID=$(echo "$R" | jq_ 'd["id"]')
[ -n "$TID" ] || fail "没有返回任务 id: $R"
ok "提交任务 id=$TID"

T=$(curl -sf "http://127.0.0.1:$PORT/api/task/$TID") || fail "GET /api/task 失败"
[ "$(echo "$T" | jq_ 'd["width"]')" = "768" ] || fail "宽度未夹取到 768: $T"
[ "$(echo "$T" | jq_ 'd["steps"]')" = "4" ] || fail "步数未夹取到 4: $T"
ok "参数夹取 9999->768, 99->4"

# 6. 历史记录里有这条
curl -sf "http://127.0.0.1:$PORT/api/history" | jq_ 'len(d["items"])' | grep -qv '^0$' \
  || fail "history 为空"
ok "/api/history"

# 7. 不存在的任务 -> 404
CODE=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/api/task/nope")
[ "$CODE" = "404" ] || fail "未知任务应 404，实际 $CODE"
ok "未知任务 -> 404"

echo "全部通过"