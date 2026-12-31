# WorkAi 后端镜像：FastAPI + uvicorn + SQLite
# 构建上下文为 backend/，配套 backend/.dockerignore 排除 .env 与本地数据
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# 先装依赖，利用构建缓存
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
# 运维脚本（M5-E）：压缩作业 scripts/compact_changelog.py 等由宿主 cron 经
# `docker compose exec backend python scripts/compact_changelog.py` 调度，必须进镜像
COPY scripts ./scripts
# 容器内排障/升级需要 `python -m alembic upgrade head`：alembic.ini 的
# script_location 相对本文件（WORKDIR /app），少了它容器内命令直接报错。
COPY alembic.ini ./

# SQLite 数据目录，由 compose 挂载持久化卷
RUN mkdir -p /app/data
VOLUME ["/app/data"]

EXPOSE 8000

# 容器内监听 0.0.0.0 是端口映射的前提；对外暴露范围由 compose 的
# ports 绑定地址决定（默认 127.0.0.1，仅本机可访问）
# 入口用 app.serve（M5-B / TD-39）：把 Settings.trusted_proxy_ips（TRUSTED_PROXY_IPS）
# 喂给 uvicorn 的 proxy_headers + forwarded_allow_ips 信任链——裸 uvicorn CLI 默认只信
# 127.0.0.1，会把 compose 网络内的 nginx 反代当不可信而丢弃 X-Forwarded-For
CMD ["python", "-m", "app.serve"]
