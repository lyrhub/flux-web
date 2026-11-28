# 本地安装手册

从空白机器到能出图，分四段：**环境 → 依赖 → 权重 → 自检**。

## 0. 硬件与系统

| 项 | 最低 | 建议 |
|---|---|---|
| CPU | 2 核 x86-64 | 4 核以上 |
| 内存 | 16GB（fp32 SDXL 常驻约 14GB） | 32GB |
| 磁盘 | 20GB 可用 | 40GB（含输出图） |
| Python | 3.10 | 3.11 / 3.12 / 3.13 |
| GPU | 不需要 | — |

确认内存与核数：

```bash
free -g | head -2
nproc
cat /sys/fs/cgroup/cpu.max 2>/dev/null   # 容器内看真实配额，形如 200000 100000 = 2 核
```

## 1. 环境

```bash
cd flux-web-oss
python3 -m venv .venv
source .venv/bin/activate
python -V
```

## 2. 依赖

**先装 torch，且必须是 CPU 版**（CUDA 版体积大、在无卡机器上纯浪费）：

```bash
pip install torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu
```

网络不稳时加超时/重试：

```bash
pip install torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu \
  --timeout 120 --retries 5
```

若 `download.pytorch.org` 不可达，用国内镜像装通用构建（会带 CUDA 依赖，能跑但体积大）：

```bash
pip install torch==2.15.0 -i https://pypi.tuna.tsinghua.edu.cn/simple
```

其余依赖：

```bash
pip install -r requirements.txt
```

验证 import：

```bash
python -c "import torch, diffusers, transformers, flask; print(torch.__version__, diffusers.__version__)"
```

## 3. 权重

```bash
./scripts/download_model.sh          # SDXL-Turbo，约 13GB
```

国内网络走镜像：

```bash
HF_ENDPOINT=https://hf-mirror.com ./scripts/download_model.sh
```

断点续传：脚本底层是 `hf download`，重复执行会跳过已下载分片。

**目录必须长这样**（缺一个子目录都会加载失败）：

```
models/sdxl-turbo/
├── model_index.json
├── scheduler/
├── text_encoder/        # CLIP-L
├── text_encoder_2/      # OpenCLIP bigG
├── tokenizer/
├── tokenizer_2/
├── unet/
└── vae/
```

校验：

```bash
test -f models/sdxl-turbo/model_index.json && echo OK
du -sh models/sdxl-turbo          # 约 13G
find models/sdxl-turbo -name "*.safetensors" | wc -l
```

## 4. 启动与自检

```bash
./serve.sh          # 前台，Ctrl-C 退出
# 或后台
nohup python app.py 8000 > logs/app.log 2>&1 &
```

自检三连：

```bash
curl -s http://127.0.0.1:8000/healthz                       # {"ok":true,...}
curl -s http://127.0.0.1:8000/api/status                    # model.status: cold
curl -s -X POST http://127.0.0.1:8000/api/generate \
  -H 'Content-Type: application/json' \
  -d '{"prompt":"a red fox in snow","width":512,"height":512,"steps":1}'
curl -s http://127.0.0.1:8000/api/status                    # loading -> ready
```

`model.loaded_in` 给出加载耗时；`/api/task/<id>` 完成后返回 `url` 指向 `/outputs/<id>.png`。

## 常见问题

**卡在 `loading` 很久 / 内存被打满**
fp32 SDXL 常驻约 14GB，机器内存不足会触发 swap 甚至 OOM。查 `dmesg | tail`、`free -g`；低于 16GB 建议换小模型或加 swap。

**出图极慢（一张十几分钟）**
多半是没限线程。检查 `THREADS` 是否等于 cgroup 配额的核数（默认已自动探测）；容器里 `nproc` 会虚高，别直接信。

**`from_pretrained` 报找不到文件 / 一直联网**
代码默认 `HF_HUB_OFFLINE=1`、`TRANSFORMERS_OFFLINE=1`，要求权重已完整落到本地。若路径指错会直接报缺文件，补全目录即可。

**报 `bf16`/`bfloat16` 相关错误或奇慢**
只有 FLUX 走 bf16。老 CPU 无 AVX512-BF16 时 bf16 是软件模拟（约 3 GFLOPS），必须改用 SDXL-Turbo（`MODEL_KIND=sdxl`）。

**端口被占**
`pkill -f "app.py 8000"` 或换端口 `python app.py 9000`。

**图片过曝/糊**
步数超过 4 对 Turbo 无益；把 steps 调回 1～2。

**重启后任务一直 queued**
服务启动时会 `recover_pending()` 把 `running` 改回 `queued` 重新入队；若队列异常，直接重启进程即可，历史在 sqlite 里不会丢。

## 卸载 / 迁移

代码与权重都是目录级的，没有系统级依赖：

```bash
rm -rf .venv models outputs history.db     # 全清
```

迁移到另一台机器：拷整个目录（含 `models/`），重装 venv 即可——`history.db` 是标准 SQLite，跨机可用。