# flux-web · 纯 CPU 生图网页（开源版）

[![CI](https://github.com/lyrhub/flux-web/actions/workflows/ci.yml/badge.svg)](https://github.com/lyrhub/flux-web/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

一个不依赖 GPU 的本地文生图服务：**Flask 后端 + 单页前端 + 任务队列 + SQLite 历史记录**，默认跑 SDXL-Turbo（fp32），可选 FLUX.1-schnell。容器 2 核 CPU、无显卡也能出图，512×512 约 1 分钟一张。

前端零构建（一个 `index.html`，Tailwind CDN + 原生 JS），后端零外部服务（不需要 Redis / 数据库服务器），跑起来只有一个 python 进程和一个 sqlite 文件。

```
┌──────────┐   POST /api/generate    ┌────────────┐   queue    ┌───────────────┐
│ index.html│ ──────────────────────> │  Flask API │ ─────────> │ worker thread │
│  (浏览器) │ <────────────────────── │            │            │  diffusers    │
└──────────┘   GET /api/task/<id>    └─────┬──────┘            └───────┬───────┘
                                           │ sqlite                    │ png
                                     history.db                  outputs/
```

## 特性

- **纯 CPU 推理**：SDXL-Turbo 蒸馏模型 1～4 步出图，无需 CUDA
- **串行队列**：单 worker 线程，多人同时提交自动排队，返回排队位次
- **历史记录**：SQLite 持久化，重启不丢；重启时把中断的任务自动放回队列
- **单页前端**：暗色 UI，实时轮询进度、历史瀑布流、点击大图预览
- **一条命令启动**，可选 cloudflared 隧道暴露到公网

## 目录结构

```
.
├── app.py                    # Flask 后端：队列 / SQLite / 模型懒加载
├── index.html                # 单页前端，零构建
├── serve.sh                  # 前台启动
├── scripts/download_model.sh # 权重下载 + 完整性校验
├── examples/curl.sh          # 纯 API 调用示例
├── tests/smoke.sh            # 接口冒烟测试（不加载模型）
├── docs/INSTALL.md           # 安装手册 + 故障排查
├── requirements.txt
└── Dockerfile
```

## 快速开始

```bash
git clone https://github.com/lyrhub/flux-web.git && cd flux-web

# 1) 环境（Python 3.10+，建议独立 venv）
python3 -m venv .venv && source .venv/bin/activate

# 2) 装 CPU 版 torch，再装其余依赖
pip install torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt

# 3) 下载权重（约 13GB，可用 HF_ENDPOINT 走镜像）
./scripts/download_model.sh            # sdxl-turbo
# 或 ./scripts/download_model.sh flux   # FLUX.1-schnell，约 34GB

# 4) 启动
./serve.sh                             # http://127.0.0.1:8000
```

首次点「开始生成」会先把 13GB 权重读进内存（`/api/status` 显示 `loading`），这段时间要多等几分钟；之后每张图按分辨率 1～3 分钟。

## 模型本地安装步骤（详解）

1. **确认机器条件**——内存 ≥ 16GB（fp32 权重常驻约 14GB），磁盘 ≥ 20GB，CPU 2 核起步；无 GPU 也能跑。
2. **建虚拟环境**——`python3 -m venv .venv && source .venv/bin/activate`，避免污染系统 Python。
3. **装 PyTorch**——一定装 **CPU 版**：`pip install torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu`。装成 CUDA 版会平白多占 2GB 且无收益。
4. **装推理栈**——`pip install -r requirements.txt`（diffusers / transformers / accelerate / safetensors / sentencepiece / Flask / pillow）。
5. **拉权重到本地目录**——`./scripts/download_model.sh`，落地到 `models/sdxl-turbo/`。国内网络加镜像：`HF_ENDPOINT=https://hf-mirror.com ./scripts/download_model.sh`。
6. **校验完整性**——目录里必须有 `model_index.json` 以及 `unet/` `vae/` `text_encoder/` `text_encoder_2/` `tokenizer/` `tokenizer_2/` `scheduler/`；`du -sh models/sdxl-turbo` 应约 13GB。
7. **首次加载**——启动后调用一次 `/api/status` 看 `model.status` 从 `cold → loading → ready`，`loaded_in` 是加载秒数。
8. **按机器调参**——线程数与 cgroup 配额对齐（见下文「性能」），否则会把 CPU 全耗在自旋上。

更细的排错见 [docs/INSTALL.md](docs/INSTALL.md)。

## 测试

```bash
pip install Flask==3.1.3      # 冒烟测试不需要 2GB 推理栈和 13GB 权重
./tests/smoke.sh
```

覆盖 8 项契约：`/healthz`、首页、`/api/status` 默认值、空提示词 `400`、参数夹取（`9999→768`、`99→4`）、提交与查询任务、`/api/history`、未知任务 `404`。

CI 在每次 push / PR 上跑同样的脚本，外加 `python -m py_compile` 与 `shellcheck -S warning`（见 `.github/workflows/ci.yml`）。

## 配置项（环境变量）

| 变量 | 默认值 | 说明 |
|---|---|---|
| `MODEL_KIND` | `sdxl` | `sdxl` 或 `flux` |
| `MODEL_PATH` | `./models/sdxl-turbo`（flux 为 `./models/FLUX.1-schnell`） | 权重目录 |
| `APP_BASE` | 脚本所在目录 | `outputs/`、`history.db`、`index.html` 的根 |
| `OUT_DIR` | `$APP_BASE/outputs` | 图片输出目录 |
| `DB_PATH` | `$APP_BASE/history.db` | SQLite 路径 |
| `THREADS` | 按 cgroup 自动探测 | 推理线程数 |
| `MAX_SIZE` | `768`（flux `1024`） | 单边像素上限 |
| `MAX_STEPS` | `4`（flux `8`） | 采样步数上限 |
| `PORT` | `8000` | 端口（也可用 `python app.py 9000`） |

## HTTP 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/api/generate` | `{prompt,width,height,steps}` → `{id,status,position,wait_ahead}` |
| `GET` | `/api/task/<id>` | 任务状态；完成时带 `url` 与 `elapsed` |
| `GET` | `/api/history` | 最近 60 条任务 + 模型状态 + 队列长度 |
| `GET` | `/api/status` | 模型状态与队列长度 |
| `GET` | `/healthz` | 存活探针 |
| `GET` | `/outputs/<file>` | 图片静态文件 |

参数会被夹取：`256 ≤ 边长 ≤ MAX_SIZE`（并对齐 16 的倍数），`1 ≤ steps ≤ MAX_STEPS`，提示词 ≤ 1500 字符。

命令行示例见 [examples/curl.sh](examples/curl.sh)。

## 性能与调优

实测环境：Intel i9-14900K，容器 cgroup 限 **2 核**，无 GPU，内存 123GB，SDXL-Turbo fp32。

下表是线上部署连续运行一段时间后、从 `history.db` 里统计出来的**真实任务耗时**（不含首次把权重读进内存的冷启动时间）：

| 分辨率 | 步数 | 样本数 | 中位数 | 区间 |
|---|---|---|---|---|
| 512×512 | 1 | 22 | **46.3s** | 45.1 – 50.5s |
| 512×512 | 2 | 2 | 75.8s | 75.5 – 76.2s |
| 512×512 | 4 | 8 | 137.1s | 134.8 – 203.2s |
| 768×768 | 4 | 7 | 164.6s | 159.7 – 218.6s |
| 512×512 | 6 | 4 | 298.5s | 294.8 – 579.8s |

几点读法：

- **步数是主要成本项**，耗时基本随步数线性增长（512 每步约 35～45s）。
- 768×768 只比 512×512 贵约 20%（164.6 vs 137.1，同为 4 步），因为瓶颈更多在 UNet 的串行步数而非像素量；想省时间优先砍步数。
- 6 步那行是早期配置（当时上限还是 6）跑出来的，现在代码会把步数夹到 4——Turbo 超过 4 步只会过曝。
- 区间上界明显偏离中位数，是多人排队 / 宿主机争用导致的，不是模型不稳定。

想在你自己的机器上复现这张表：

```bash
sqlite3 history.db "SELECT width,height,steps,count(*),round(avg(elapsed),1)
                    FROM tasks WHERE status='done' GROUP BY 1,2,3"
```

关键几点（都已在代码里处理）：

1. **必须限线程**。容器里 `os.cpu_count()` 返回 32，但配额只有 2 核；不限线程时 OpenMP/MKL 按 32 核自旋，实测算力从 1134 GFLOPS 掉到 143 GFLOPS。代码按 `/sys/fs/cgroup/cpu.max` 计算真实核数并设置 `torch.set_num_threads()`，同时设 `OMP_NUM_THREADS` 等变量。
2. **没有 AVX512-BF16 的 CPU 上必须用 fp32**。bf16 矩阵乘会退化成软件模拟（约 3 GFLOPS），fp32 有约 220 GFLOPS。所以 SDXL-Turbo 用 fp32 加载；FLUX 强依赖 bf16，只适合支持 AVX512-BF16 且内存 > 80GB 的机器。
3. **步数别贪**。Turbo 蒸馏模型超过 4 步只会过曝，白烧 CPU；默认 1 步即可。
4. **开启 attention slicing**，峰值内存更友好。

## 公网访问（可选）

```bash
# 一次性临时地址
cloudflared tunnel --url http://127.0.0.1:8000

# 固定域名（命名隧道）
cloudflared tunnel login
cloudflared tunnel create flux-img          # 记下 Tunnel ID
cloudflared tunnel route dns flux-img img.example.com
cloudflared tunnel --config config.yml run flux-img
```

```yaml
# config.yml
tunnel: <Tunnel ID>
credentials-file: /root/.cloudflared/<Tunnel ID>.json
ingress:
  - hostname: img.example.com
    service: http://127.0.0.1:8000
  - service: http_status:404
```

## 生产部署（supervisor）

```ini
; /etc/supervisor/conf.d/imgsrv.conf
[program:imgsrv]
command=/path/to/venv/bin/python /path/to/flux-web-oss/app.py 8000
directory=/path/to/flux-web-oss
autostart=true
autorestart=true
stdout_logfile=/path/to/flux-web-oss/logs/app.log
stderr_logfile=/path/to/flux-web-oss/logs/app.log
```

多 worker 没意义：模型占内存大、CPU 只有 2 核，串行队列反而更稳。

## 已知限制

- 无 GPU 时单张按分钟计，冷启动还要额外读 13GB 权重
- 队列全局串行，没有用户隔离与鉴权——**公网暴露前请自行加访问控制**
- 历史记录所有人共用一份，不按用户区分
- 生成图存本地磁盘，需要自己定期清理 `outputs/`

## 许可

代码 MIT，见 [LICENSE](LICENSE)。模型权重不在本许可范围，遵循上游（[SDXL-Turbo](https://huggingface.co/stabilityai/sdxl-turbo)、[FLUX.1-schnell](https://huggingface.co/black-forest-labs/FLUX.1-schnell)）各自的许可证。