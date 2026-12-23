# syntax=docker/dockerfile:1
# ecom-scrape-rpa-dashboard 后端镜像（api / scheduler / mock_site 共用，T28 / D-78）
# 基底默认 python:3.11-slim；RPA 浏览器镜像可构建时覆盖：
#   docker build --build-arg BASE_IMAGE=mcr.microsoft.com/playwright/python:v1.48.0-jammy ...
ARG BASE_IMAGE=python:3.11-slim
FROM ${BASE_IMAGE}

# 包源：默认官方 PyPI；国内网络可 build-arg 覆盖成镜像源（compose 里 PIP_INDEX_URL 可配）
ARG PIP_INDEX_URL=https://pypi.org/simple

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=Asia/Shanghai

WORKDIR /app

# 依赖层单独缓存；tzdata 供 zoneinfo("Asia/Shanghai") 在 slim 镜像内可用
COPY requirements.txt ./
RUN pip install --no-cache-dir -i ${PIP_INDEX_URL} -r requirements.txt tzdata \
    && python -c "from zoneinfo import ZoneInfo; ZoneInfo('Asia/Shanghai')"

COPY app ./app
COPY mock_site ./mock_site
COPY sql ./sql
COPY scripts ./scripts
COPY config ./config

# 挂载点（data / logs 由 compose 挂宿主机；镜像内先建空目录，离线单跑也不缺路径）
RUN mkdir -p /app/data /app/logs

EXPOSE 8094

HEALTHCHECK --interval=30s --timeout=6s --start-period=25s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; r=urllib.request.urlopen('http://127.0.0.1:8094/api/health?days=1', timeout=4); sys.exit(0 if r.status==200 else 1)"]

CMD ["uvicorn", "app.api.main:app", "--host", "0.0.0.0", "--port", "8094", "--workers", "4"]