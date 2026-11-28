#!/usr/bin/env python3
"""纯 CPU 生图服务：任务队列 + 历史记录 + 单页前端

默认模型 SDXL-Turbo（fp32），可选 FLUX.1-schnell（bf16，需支持 AVX512-BF16 的 CPU）。

环境变量：
  MODEL_KIND   sdxl | flux                 默认 sdxl
  MODEL_PATH   模型权重目录                 默认 ./models/sdxl-turbo 或 ./models/FLUX.1-schnell
  APP_BASE     运行根目录（outputs/、history.db 所在）  默认脚本所在目录
  OUT_DIR      图片输出目录                 默认 $APP_BASE/outputs
  DB_PATH      SQLite 路径                  默认 $APP_BASE/history.db
  MAX_SIZE     单边最大像素                 默认 sdxl 768 / flux 1024
  MAX_STEPS    采样步数上限                 默认 sdxl 4 / flux 8
  THREADS      推理线程数                   默认按 cgroup 配额自动探测

用法：
  python app.py [port]        默认 8000
"""
import os, sys, time, json, sqlite3, threading, queue, traceback

# 离线优先：权重已在本地时不去连 HuggingFace，避免无网环境卡住
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

BASE_DIR = os.environ.get("APP_BASE") or os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.environ.get("OUT_DIR") or os.path.join(BASE_DIR, "outputs")
DB_PATH = os.environ.get("DB_PATH") or os.path.join(BASE_DIR, "history.db")

MODEL_KIND = os.environ.get("MODEL_KIND", "sdxl")          # sdxl | flux
DEFAULT_MODEL_DIR = {"sdxl": "models/sdxl-turbo", "flux": "models/FLUX.1-schnell"}[MODEL_KIND]
MODEL = os.environ.get("MODEL_PATH") or os.path.join(BASE_DIR, DEFAULT_MODEL_DIR)

MAX_SIZE = int(os.environ.get("MAX_SIZE", 768 if MODEL_KIND == "sdxl" else 1024))
MAX_STEPS = int(os.environ.get("MAX_STEPS", 4 if MODEL_KIND == "sdxl" else 8))

os.makedirs(OUT_DIR, exist_ok=True)

from flask import Flask, request, jsonify, send_from_directory

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 1 * 1024 * 1024

# ---------------- DB ----------------
_db_lock = threading.Lock()

def db():
    conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS tasks(
            id TEXT PRIMARY KEY,
            prompt TEXT NOT NULL,
            width INTEGER, height INTEGER, steps INTEGER,
            status TEXT, error TEXT,
            file TEXT, elapsed REAL,
            created REAL, started REAL, finished REAL
        )""")
        c.commit()

def update(tid, **kv):
    if not kv:
        return
    cols = ",".join(f"{k}=?" for k in kv)
    with _db_lock, db() as c:
        c.execute(f"UPDATE tasks SET {cols} WHERE id=?", list(kv.values()) + [tid])
        c.commit()

def get_task(tid):
    with _db_lock, db() as c:
        r = c.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
        return dict(r) if r else None

def list_tasks(limit=60):
    with _db_lock, db() as c:
        rows = c.execute("SELECT * FROM tasks ORDER BY created DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

def queue_position(tid):
    with _db_lock, db() as c:
        rows = c.execute("SELECT id FROM tasks WHERE status='queued' ORDER BY created").fetchall()
    ids = [r["id"] for r in rows]
    return ids.index(tid) + 1 if tid in ids else 0

# ---------------- 模型 ----------------
_pipe = None
_pipe_lock = threading.Lock()
_model_state = {"status": "cold", "loaded_in": None}

def cpu_budget(default=2):
    """按 cgroup 配额算真实可用核数（容器里 os.cpu_count 会虚高）"""
    try:
        parts = open("/sys/fs/cgroup/cpu.max").read().split()
        if parts[0] != "max":
            return max(1, int(int(parts[0]) / int(parts[1])))
    except Exception:
        pass
    return default

def get_pipe():
    global _pipe
    with _pipe_lock:
        if _pipe is None:
            import torch
            n = int(os.environ.get("THREADS") or cpu_budget())
            # 不显式限制时 OpenMP/MKL 会按物理核数自旋，容器限核场景反而更慢
            torch.set_num_threads(n)
            try:
                torch.set_num_interop_threads(1)
            except Exception:
                pass
            print(f"[model] {MODEL_KIND} threads={n} path={MODEL}", flush=True)
            _model_state["status"] = "loading"
            t = time.time()
            if MODEL_KIND == "flux":
                from diffusers import FluxPipeline
                _pipe = FluxPipeline.from_pretrained(
                    MODEL, torch_dtype=torch.bfloat16, low_cpu_mem_usage=True)
            else:
                from diffusers import StableDiffusionXLPipeline
                # 没有 AVX512-BF16 的 CPU 上 bf16 会掉到 ~3 GFLOPS，必须 fp32
                _pipe = StableDiffusionXLPipeline.from_pretrained(
                    MODEL, torch_dtype=torch.float32, use_safetensors=True, low_cpu_mem_usage=True)
            try:
                _pipe.enable_attention_slicing()
            except Exception:
                pass
            _model_state["loaded_in"] = round(time.time() - t, 1)
            _model_state["status"] = "ready"
        return _pipe

# ---------------- 队列 ----------------
_q = queue.Queue()
_worker_thread = None

def worker_loop():
    while True:
        tid = _q.get()
        task = get_task(tid)
        if not task or task["status"] != "queued":
            _q.task_done()
            continue
        update(tid, status="running", started=time.time())
        try:
            import torch
            pipe = get_pipe()
            t0 = time.time()
            kwargs = dict(
                prompt=task["prompt"],
                num_inference_steps=task["steps"],
                guidance_scale=0.0,          # Turbo / schnell 蒸馏模型不需要 CFG
                width=task["width"],
                height=task["height"],
            )
            if MODEL_KIND == "flux":
                kwargs["max_sequence_length"] = 256
            with torch.inference_mode():
                img = pipe(**kwargs).images[0]
            name = f"{tid}.png"
            img.save(os.path.join(OUT_DIR, name))
            update(tid, status="done", file=name,
                   elapsed=round(time.time() - t0, 1), finished=time.time())
        except Exception as e:
            traceback.print_exc()
            update(tid, status="failed", error=str(e)[:500], finished=time.time())
        finally:
            _q.task_done()

def recover_pending():
    """重启后把中断的任务放回队列，别让用户白等"""
    with _db_lock, db() as c:
        c.execute("UPDATE tasks SET status='queued', started=NULL WHERE status='running'")
        rows = c.execute("SELECT id FROM tasks WHERE status='queued' ORDER BY created").fetchall()
        c.commit()
    for r in rows:
        _q.put(r["id"])
    if rows:
        print(f"[recover] requeued {len(rows)} task(s)", flush=True)

def ensure_worker():
    global _worker_thread
    if _worker_thread is None or not _worker_thread.is_alive():
        _worker_thread = threading.Thread(target=worker_loop, daemon=True)
        _worker_thread.start()

# ---------------- API ----------------
@app.post("/api/generate")
def api_generate():
    data = request.get_json(silent=True) or {}
    prompt = (data.get("prompt") or "").strip()
    if not prompt:
        return jsonify(error="提示词不能为空"), 400
    if len(prompt) > 1500:
        return jsonify(error="提示词过长（上限 1500 字符）"), 400
    try:
        steps = int(data.get("steps", 1)); steps = max(1, min(steps, MAX_STEPS))
        width = int(data.get("width", 512)); height = int(data.get("height", 512))
    except Exception:
        return jsonify(error="参数格式错误"), 400
    width = max(256, min(width, MAX_SIZE)); height = max(256, min(height, MAX_SIZE))
    width -= width % 16; height -= height % 16

    tid = f"{int(time.time())}{os.urandom(3).hex()}"
    with _db_lock, db() as c:
        c.execute("INSERT INTO tasks(id,prompt,width,height,steps,status,created) VALUES(?,?,?,?,?,?,?)",
                  (tid, prompt, width, height, steps, "queued", time.time()))
        c.commit()
    ensure_worker()
    _q.put(tid)
    return jsonify(id=tid, status="queued", position=queue_position(tid), wait_ahead=_q.qsize())

@app.get("/api/task/<tid>")
def api_task(tid):
    t = get_task(tid)
    if not t:
        return jsonify(error="任务不存在"), 404
    if t["status"] == "queued":
        t["position"] = queue_position(tid)
    if t["file"]:
        t["url"] = f"/outputs/{t['file']}"
    return jsonify(t)

@app.get("/api/history")
def api_history():
    items = list_tasks(60)
    for t in items:
        if t["file"]:
            t["url"] = f"/outputs/{t['file']}"
    return jsonify(items=items, model=_model_state, queued=_q.qsize())

@app.get("/outputs/<path:name>")
def api_img(name):
    return send_from_directory(OUT_DIR, name, max_age=86400)

@app.get("/api/status")
def api_status():
    return jsonify(model=_model_state, queued=_q.qsize(),
                   kind=MODEL_KIND, max_size=MAX_SIZE, max_steps=MAX_STEPS)

@app.get("/healthz")
def healthz():
    return jsonify(ok=True, model=_model_state["status"])

@app.get("/")
def index():
    with open(os.path.join(BASE_DIR, "index.html"), encoding="utf-8") as f:
        return f.read()

if __name__ == "__main__":
    init_db()
    ensure_worker()
    recover_pending()
    port = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("PORT", 8000))
    app.run(host="0.0.0.0", port=port, threaded=True, debug=False)