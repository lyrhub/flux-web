# 纯 CPU 镜像。权重不打进镜像（13GB），运行时挂载：
#   docker build -t flux-web-oss .
#   docker run -p 8000:8000 -v $PWD/models:/app/models -v $PWD/outputs:/app/outputs flux-web-oss
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    OMP_NUM_THREADS=2 \
    MKL_NUM_THREADS=2 \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1

WORKDIR /app

# CPU 版 torch 体积小很多
RUN pip install --no-cache-dir torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py index.html ./
RUN mkdir -p outputs models

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/healthz')" || exit 1

CMD ["python", "app.py", "8000"]