# 部署指南（DEPLOYMENT）

WorkAi 支持四种运行形态：本地开发、Docker 一键部署、PWA 网页应用、Capacitor Android 包，外加 Electron 桌面精灵壳。本文覆盖前两种的服务端部署，客户端形态见各自 README。

## 0. 组件与端口

| 组件 | 技术 | 默认端口 | 说明 |
| --- | --- | --- | --- |
| backend | FastAPI + SQLite | 8000 | REST API，前缀 `/api/v1`，自带 `/docs` |
| frontend | Vue 3 + Vite（静态产物） | 5173 开发 / 8080 容器 | 生产由 nginx 托管并反代 `/api` |
| desktop | Electron 壳 | — | 加载 `frontend/dist/pet.html` 与主界面 |
| mobile | Capacitor Android | — | 打包 `frontend/dist`，直连后端地址 |

数据只有一个文件：`backend/data/worklog_data.db`（容器内为卷 `workai-data:/app/data`）。

## 1. 本地开发（无需 Docker）

```powershell
# 后端：只绑本机回环，配置改动自动重载
cd E:\WorkAi\backend
& "$env:LOCALAPPDATA\Python\bin\python.exe" -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000

# 前端：另开一个终端
cd E:\WorkAi\frontend
npm install
npm run dev            # http://localhost:5173

# 桌面精灵（生产模式自托管 dist；开发模式加 --dev 走 5173）
cd E:\WorkAi\frontend; npm run build
cd E:\WorkAi\desktop; npm install; npm start   # 等价于 npx electron .，末尾的点不能省

# Android
cd E:\WorkAi\frontend; npm run cap:sync; npx cap open android
```

后端可选配置：复制 `backend/.env.example` 为 `backend/.env`，填 `OPENAI_API_KEY` / `OPENAI_BASE_URL` / `OPENAI_MODEL`。**不填也能跑**，AI 功能自动回退本地规则分析。

## 2. Docker 一键部署

前置条件：Docker Desktop（Windows 需启用 WSL2 后端）。首次构建会拉取 `python:3.12-slim`、`node:20-alpine`、`nginx:1.27-alpine` 三个基础镜像。

```powershell
cd E:\WorkAi

# 构建并后台启动
docker compose up -d --build

# 查看状态与健康检查
docker compose ps

# 跟随日志
docker compose logs -f backend
```

访问入口：

- 前端（含 PWA）：http://127.0.0.1:8080
- 后端健康检查：http://127.0.0.1:8000/api/v1/health
- 接口文档：http://127.0.0.1:8000/docs
- 桌面精灵入口页：http://127.0.0.1:8080/pet.html

### 常用运维

```powershell
docker compose restart backend          # 重启单个服务
docker compose down                     # 停止并删除容器（保留数据卷）
docker compose up -d --build            # 代码更新后重建
docker compose down -v                  # 危险：连同数据卷一起删除

# 备份数据库到当前目录
docker run --rm -v workai-data:/data -v ${PWD}:/backup alpine `
  cp /data/worklog_data.db /backup/worklog_data.backup.db
```

### 数据持久化

SQLite 落在命名卷 `workai-data`（挂载点 `/app/data`）。`docker compose down` 不会删除卷，只有 `down -v` 或 `docker volume rm workai-data` 才会。升级版本前建议先执行上面的备份命令。

### 备份与库重建

**备份必须一次拷三个文件**。库是 `journal_mode = wal`，未 checkpoint 的改动全在 `-wal` 里，只复制主文件会得到一个落后的旧库（2026-12-01 实测：主文件停在 16:20，`-wal` 已 4 MB）。

```powershell
cd G:\WorkAi\WorkAi\backend\data
Copy-Item worklog_data.db,worklog_data.db-wal,worklog_data.db-shm -Destination <备份目录> -Force
```

`log_entries` / `subtasks` / `templates` / `workflow_rules` / `workflow_events` 是 legacy 五表。自 TD-32（2026-12-13）起 `log_entries` / `subtasks` 是**冻结只读快照**（无写入口、数据不再变化），`templates` / `workflow_rules` / `workflow_events` 仍是活表（模板/规则配置面）；**`tasks` 系列才是主数据面**，新写入全部落那里。`downgrade base` 会 drop 全部模型表，`0002_data_bridge` 只能从 legacy 快照搬回 2026-12-13 之前的历史任务——**之后新建的数据会丢**。所以重建前必须备份（第 2 节三件套），且此流程只用于结构修复，不作为日常恢复手段：

```powershell
# 这几条必须写在同一行：PowerShell 的环境变量不跨命令保留，分两次敲会让 `DATABASE_PATH`
# 落回默认值，命令就作用到生产库上（2026-12-01 就是这么误删过一次，
# 教训写进了 `0001_baseline.downgrade` 的闸门注释）
cd G:\WorkAi\WorkAi\backend; $env:DATABASE_PATH="G:\WorkAi\WorkAi\backend\data\worklog_data.db"; $env:ALLOW_DROP_ALL="1"; python -c "from app.core.config import get_settings as g; print('TARGET =', g().sqlite_abspath)"; python -m alembic downgrade base; python -m alembic upgrade head
```

- 先打印 `TARGET` 确认命中的是哪个库，再动手。
- `ALLOW_DROP_ALL=1` 是 `0001_baseline.downgrade` 的故意护栏：它会 `drop_all` 删掉全部模型表，不该能被一条「随手查一下」的命令触发。只想前滚结构（日常升级）用 `cd G:\WorkAi\WorkAi\backend; python -m alembic upgrade head`——必须在 `backend/` 目录下执行（`alembic.ini` 在那里；在仓库根目录跑会报 `No 'script_location' key found in configuration`）。
- 升级前可用 `python -m alembic upgrade <当前版本>:head --sql` 把增量 DDL 打印到 stdout 离线预览。**输出仅作预览，不能当执行脚本**：0002/0003 的读行数据段离线整段跳过（0003 的索引 DDL 同样不渲染），预览区间越过 0002/0003 时脚本缺这段数据；而把**全链**（`alembic upgrade base:head --sql`）整段拿去做执行脚本也不可行——0006 起的「旧库缺结构」约定会与 0001 的 `create_all` 重复渲染同名对象（实测 20 张表 / 45 个索引各出 2 次），在已有结构的库上会先在重复 `CREATE` 处失败（如 `table refresh_tokens already exists`），空库则更早在 0005 数据段报 `no such table: log_entries`。实际升级一律用上面的在线 `upgrade head`。
- 跑完验收：`python scripts/check_db.py`（`quick_check = ok`）、`python scripts/check_search_index.py`（退出码 0；重建后索引为空，先调一次 `POST /search/reindex` 再验）、`log_entries` 行数与重建前一致。
- **重建后必须重启后端**：进程里的连接池与启动自愈都停在旧结构上。
- 删除走接口而不是 SQL（`DELETE /tasks/{id}` → 软删 + `change_log` 墓碑）；legacy 五表里 `log_entries`/`subtasks` 已冻结，不要绕过接口直写；派生表的硬删会让已同步的设备留下幽灵副本。

## 2.1 生产部署（M5-A：compose.prod.yml + scripts/deploy.sh）

线上形态：**宿主 Caddy（TLS/HSTS/301，`deploy/caddy/Caddyfile`，M5-B）→ `127.0.0.1:8080` 前端容器（nginx：SPA + 安全头 + 限速 + `/api` 反代）→ 容器网络内 `backend:8000`**。与第 2 节本地 compose 的差异见 `compose.prod.yml` 头注释（版本变量注入、端口收敛、固定子网、备份挂载、`/health/ready` 健康检查）。

前置（D1 拍板后按此执行）：

- 一台 2C4G Linux 云主机（Docker + docker compose v2 插件）；安全组只放行 22（管理 IP 白名单）与 80/443（M5-B Caddy 用），**禁止放行 8000 / 8080**；
- 域名解析到主机（M5-B ACME 用；M5-A 阶段只走回环验证）。

### 首次部署

```bash
# 1) 取代码到主机（无 CI，镜像在主机本地构建）
git clone <仓库地址> /opt/workai && cd /opt/workai

# 2) 生产环境文件（不入库）：逐项填写；JWT_SECRET 必填且 >=32 字节随机
cp .env.prod.example .env.prod && chmod 600 .env.prod
openssl rand -hex 32        # 填入 JWT_SECRET=
# .env.prod 必须 LF 换行；Windows 编辑过先：sed -i 's/\r$//' .env.prod

# 3) 发布：构建 → 备份 → 迁移预览 → 迁移 → 启动 → 就绪等待 → 冒烟子集
scripts/deploy.sh 1.0.1
```

脚本输出 `✓ 发布完成` 即通过：`/health/ready` 200（经前端 nginx 整链）、`/api/v1/health` 的 version 等于目标版本、前端入口 200、`/auth/status` 可达、未登录访问 `/tasks` 返回 401（鉴权生效）。产物留档：

- 发布前备份：`./backups/pre-deploy-*.db` + 清单（备份 API 快照，WAL 一致），保留策略 `BACKUP_KEEP_DAILY`；
- 迁移预览：`./deploy-logs/migrate-preview-*.sql`（`current:head --sql` 只读渲染，仅作 review 留档，**不能当执行脚本**，已知限制见第 2 节）；
- 构建 / 迁移 / 就绪失败日志 / 冒烟日志：`./deploy-logs/`（两份目录均 700 权限，已在 `.gitignore`）。

首启空卷由后端自动建表并 `stamp head`（见常见问题表）；已有库按 `current → head` 增量升级。已有数据的迁移先按第 2 节「备份与库重建」完成备份，再升级。

首次启用登录后还没有可登录账号：用引导接口 `POST /api/v1/setup/superadmin`（或前端 `/setup` 页）创建首位超管，之后账号由超管创建（不开放注册）。

### TLS 接入（Caddy，M5-B / D4）

域名解析生效、安全组/防火墙已放行 80/443 后，在**宿主机**安装 Caddy 并套用仓库模板 `deploy/caddy/Caddyfile`：

```bash
# 1) 安装 Caddy（Debian/Ubuntu 官方源；其他发行版见 caddyserver.com/docs/install）
sudo apt install -y debian-keyring debian-archive-keyring apt-transport-https curl
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt update && sudo apt install -y caddy

# 2) 套用模板：替换域名（两处）与 ACME 邮箱，装到 /etc/caddy/Caddyfile
sudo cp deploy/caddy/Caddyfile /etc/caddy/Caddyfile
sudo sed -i 's/workai\.example\.com/<你的域名>/g; s/you@example\.com/<你的邮箱>/' /etc/caddy/Caddyfile
# 若改了 .env.prod 的 WORKAI_HOST_PORT（默认 8080），同步改 reverse_proxy 行

# 3) 校验并重载：首张证书自动签发，续期由 Caddy 自动完成（无需 certbot/cron）
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy

# 4) 验收：301 + HSTS + 安全头 + 整链就绪
curl -sI http://<你的域名>/ | head -n 3                      # HTTP/1.1 301 → https://<你的域名>/
curl -sI https://<你的域名>/ | grep -iE 'strict-transport|content-security|x-content-type|referrer-policy|permissions-policy' -A0
curl -fsS https://<你的域名>/api/v1/health/ready               # {"status":"ready",...}
```

安全基线落点（对应 PROD.md §5.2；均有 `backend/tests/test_prod_hardening.py` 配置守卫）：

- **TLS / HTTP 301 / HSTS `max-age=15552000` / 隐藏 Server 头**：`deploy/caddy/Caddyfile`；
- **CSP 基线 + `X-Content-Type-Options`/`Referrer-Policy`/`Permissions-Policy`**：镜像内 `/etc/nginx/snippets/security-headers.conf`（源文件 `frontend/nginx-security-headers.conf`，每个自带 `add_header` 的 location 都显式 include）；
- **登录/引导路径限速**（`limit_req` 10r/s burst 20 → 429）、`client_max_body_size 10m`、`server_tokens off`：`frontend/nginx.conf`；
- **SSE 不缓冲**：`/api/`、`/api/v1/auth/`、`/api/v1/setup/` 共用 `snippets/api-proxy.conf`（`proxy_buffering off; proxy_cache off;`）+ 后端 `X-Accel-Buffering: no`（TD-42）；
- **真实访客 IP**：`TRUSTED_PROXY_IPS=172.28.0.0/24,127.0.0.1`（compose 子网内 nginx + Caddy→回环端口的追加跳），由 `backend/app/serve.py` 喂给 uvicorn 代理头信任链（TD-39）。

排障：`systemctl status caddy` / `journalctl -u caddy -n 100`（ACME 签发失败多为 80/443 不通或域名未解析到本机）；证书自动续期无需手工干预。

### 可观测与容量运维（M5-E）

日志链路：宿主 Caddy → nginx（`workai_json` 每请求一行 JSON 打到 stdout，字段 `ts/method/uri/status/bytes/duration_s/upstream_time_s/request_id/remote_addr`）→ backend（`workai.access` 每请求一行 INFO + `workai.http` 慢请求 WARNING；`main.py` 日志格式 `[request_id]` 串链全部业务日志）。`X-Request-Id` 入站合法（`^[A-Za-z0-9._:-]{1,64}$`）沿用、否则 nginx `map` 生成 32 hex，经 `snippets/api-proxy.conf` 透传后端，响应头同名回写（浏览器 Network 面板可直接对日志）。uvicorn 自带 access log 已在 `serve.py` 关闭。容器日志由 compose `logging: json-file` 轮转（`max-size=10m / max-file=5`，backend/frontend 都配），单容器日志上限 50MB，防磁盘吃满。

常用命令：

```bash
# 访问日志（JSON 行，按 request_id 串链）
docker compose -f compose.prod.yml logs --tail 200 frontend | grep request_id
docker compose -f compose.prod.yml logs --tail 200 backend | grep -E 'workai.access|workai.http'

# 慢请求告警（读 > 200ms / 写 > 500ms；阈值可在 backend 环境覆盖 SLOW_REQUEST_READ_MS/WRITE_MS，0 = 关闭）
docker compose -f compose.prod.yml logs backend | grep '慢请求'
```

宿主机 cron（两条：均失败退出码非 0，便于日志排查；采集脚本纯标准库，直接用宿主 python3）：

```bash
sudo mkdir -p /var/lib/workai
crontab -e
```

```cron
# 每 5 分钟采一次 backend 容器 RSS → CSV（24h 曲线；容器名默认 workai-backend）
*/5 * * * * /usr/bin/python3 /opt/workai/backend/scripts/collect_rss.py --csv /var/lib/workai/rss.csv >> /var/log/workai-rss.log 2>&1
# 每日 03:30 压缩 change_log（保留窗口 CHANGELOG_RETENTION_DAYS，默认 180 天；镜像已 COPY scripts）
30 3 * * * cd /opt/workai && docker compose -f compose.prod.yml exec -T backend python scripts/compact_changelog.py >> /var/log/workai-compact.log 2>&1
```

- **首次压缩先预演**：`docker compose -f compose.prod.yml exec -T backend python scripts/compact_changelog.py --dry-run`（只统计 `deleted/kept/max_deleted_id`，不删行也不推进水位）；确认后去掉 `--dry-run`。`--days` 可临时指定窗口（`<=0` 拒绝，退出码 2）。
- **NFR 内存判定**：`python3 backend/scripts/collect_rss.py --report --csv /var/lib/workai/rss.csv --hours 24 --budget-mb 220`（最近秩 P95 < 220MB → 退出码 0；超标或无样本 → 1，无样本本身即「采集 cron 没跑」的信号）；输出 JSON：`samples/p95_mb/max_mb/passed/detail`。
- **跳窗设备行为**：压缩使 `sync.min_cursor > 0` 后，游标落后的设备（`cursor < min_cursor`）下次同步自动走全量基线重拉（前端 `entityCache.rebaseline`，**不清本地库**，离线未上传行原样保留）；`/sync/state` 与 `/sync/changes` 都带 `min_cursor`，无需人工干预。
- **同步一致性自检**（隔离临时库，不碰生产）：`python backend/scripts/sync_consistency.py`（34 项断言，退出码 0 = 全 PASS）与 `python backend/scripts/concurrent_write.py`（50 并发 × 5 轮写压测，断言无 `SQLITE_BUSY`）；两者已进 `quality_gate.py --load`。

### 日常发布与回滚

```bash
scripts/deploy.sh 1.1.0        # 发布新版本：失败即停；容器已被替换时自动回滚上一版本
```

- **回滚（镜像回切）**：改 `.env.prod` 的 `WORKAI_VERSION=<上一版本>` 后
  `docker compose -f compose.prod.yml --env-file .env.prod up -d --no-build`（旧镜像仍在本地，确认不再回滚前不要 `docker image prune`）。
- 迁移只加列不删列（RELEASE 约定）：旧镜像跑新 schema 处于兼容窗口内可回切；跨大版本不兼容时用发布前备份恢复，**禁止线上直接 downgrade**。
- `deploy.sh` 的冒烟是**只读探针子集**，不写库（正式数据安全）；造数全量冒烟（`scripts/smoke_api.py`）只在影子环境跑（M5-F）。

### 生产配置要点（`.env.prod.example` 与 `test_config_parity.py` 双向锁定）

- `AUTH_ENABLED=true` + `JWT_SECRET` 必填（compose 解析期强制，缺失直接报错）：公网形态必开登录；
- `CORS_ORIGINS=[]` + `CORS_ORIGIN_REGEX=`：线上同源（白名单空 + 正则放行关闭，跨源请求无 `Allow-Origin`、预检 400）；
- `TRUSTED_PROXY_IPS=172.28.0.0/24,127.0.0.1`：代理头信任链两跳（compose 固定子网内 nginx + Caddy→回环端口后 nginx 追加的 `$remote_addr`），由 `backend/app/serve.py` 喂给 uvicorn `--proxy-headers/--forwarded-allow-ips`，`request.client.host` 即真实访客 IP（TD-39）；空 = 不信任任何代理头；
- `BACKUP_DIR=/app/backups` → 宿主 `./backups`：M5-D 宿主 cron 从此目录做异地同步；
- `CHANGELOG_RETENTION_DAYS=180`（compose 透传，默认 180）：`change_log` 压缩保留窗口（天）；宿主 cron 每日跑 `scripts/compact_changelog.py`，窗口外旧行删除（每实体最新一条 + delete 墓碑保留），被删最大游标推进 `sync.min_cursor`（M5-E）；
- `WORKAI_VERSION` / `WORKAI_HOST_PORT` 是 compose 专属变量（不是 Settings 字段，不传进容器）。

### 常见问题（生产）

| 现象 | 原因与处理 |
| --- | --- |
| `deploy.sh` 报 `JWT_SECRET` 未设置 / compose 解析失败 | `.env.prod` 未填 `JWT_SECRET`（`openssl rand -hex 32`）或误带 CRLF（`sed -i 's/\r$//' .env.prod`） |
| 就绪等待超时后自动回滚 | 看 `deploy-logs/ready-fail-*.log` 与 `docker compose -f compose.prod.yml logs backend`；常见为库未纳管（人工 `python -m alembic stamp/upgrade`）或卷里是旧结构 |
| `up` 报子网 `172.28.0.0/24` 冲突 | 宿主已有同网段 Docker 网络：改 `compose.prod.yml` 的 `subnet` 并同步 `TRUSTED_PROXY_IPS` |
| 发布后页面 502 | backend 未就绪或退出：`docker compose -f compose.prod.yml --env-file .env.prod ps` / `logs backend` |
| 经 Caddy 访问 502 / 证书未签发 | 域名未解析到本机或 80/443 未放行（ACME 校验失败，看 `journalctl -u caddy`）；确认 Caddyfile 的 `reverse_proxy` 端口与 `.env.prod` 的 `WORKAI_HOST_PORT` 一致 |
| 登录接口返回 429 | 触发 nginx 限速（10r/s burst 20）：稍后重试；持续出现说明有人在爆破，看 `docker compose -f compose.prod.yml logs frontend` |
| 短链访问计数去重异常 | `TRUSTED_PROXY_IPS` 必须含 `172.28.0.0/24` 与 `127.0.0.1`（改子网时 compose 与 `.env.prod` 同步），改后 `up -d --no-build` 重建 backend 生效 |
| `/sync/state` 的 `min_cursor` 恒为 0 / RSS CSV 无新行 | 宿主 cron 未装或未跑（见「可观测与容量运维（M5-E）」）；压缩先手动跑 `--dry-run` 验证，采集失败看 `/var/log/workai-rss.log`（退出码 2） |
| 日志出现「慢请求」WARNING（写 500ms+） | 写闸门串行化下的排队现象（50 并发写压测 P95 1164ms 属正常排队）；读阈值 200ms；确认非病态后可调 `SLOW_REQUEST_READ_MS`/`SLOW_REQUEST_WRITE_MS`（0 = 关闭）；按日志里的 `request_id` 串链对查 |

## 3. 安全与合规要点

这一节是默认配置的设计依据，改动前请先读完。

1. **端口只绑回环**：compose 里写的是 `127.0.0.1:8080:80` 与 `127.0.0.1:8000:8000`，宿主机之外（含局域网、公司网络）无法访问。确需共享给同事时再改成 `0.0.0.0`，并自行评估暴露面。
2. **运行时零外网依赖**：不配置 `OPENAI_API_KEY` 时 AI 走本地规则分析；后端代码除 OpenAI 兼容 SDK 外没有任何出网调用，因此可在隔离网络中完整运行。
3. **密钥不入镜像**：`backend/.dockerignore` 排除 `.env` 与 `data/`，`frontend/.dockerignore` 排除 `node_modules`、`dist`、`android`。密钥只通过 compose 的 `environment`（读取根目录 `.env` 或 shell 环境变量）注入，而 `.env` 已在 `.gitignore` 中。
4. **公司代理环境**：容器与本机服务都只访问回环地址，不需要代理。若确需让后端调用外部大模型，请在 compose 的 `backend.environment` 中追加公司允许的 `HTTPS_PROXY`，不要修改系统级代理设置。
5. **本机测试脚本不要走代理**：Windows 系统代理（WinINET）启用且未放行 localhost 时，Python `urllib` 会把 `127.0.0.1` 请求转发到公司代理。脚本内需显式禁用：
   ```python
   OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
   ```
   `curl.exe` 只读 `HTTP_PROXY` / `HTTPS_PROXY` 环境变量，浏览器隐式放行回环，二者一般不受影响。

## 4. 生产化加强（可选）

- **HTTPS**：PWA 安装与 Service Worker 要求安全上下文，`localhost` / `127.0.0.1` 天然豁免；若通过局域网 IP 或域名访问，需在前置反代（Caddy / Traefik / nginx）上终止 TLS。
- **反向代理**：把 compose 的端口绑定改为仅内部网络，由前置反代统一暴露 443，并加上访问控制。
- **数据库**：当前 SQLite 单文件足够个人使用。多用户并发写入时再迁 PostgreSQL——`repository.py` 已把 SQL 集中在仓储层，迁移面可控；注意 schema 约定「只加列不删列」（见 [RELEASE.md](RELEASE.md)）。
- **备份策略**：定时任务执行第 2 节的备份命令，产物异地留存。

## 5. 常见问题

| 现象 | 原因与处理 |
| --- | --- |
| nginx 启动报 `host not found in upstream "backend"` | 单独启动了 frontend。用 `docker compose up -d` 一起启动，`depends_on` 保证 backend 先起 |
| 8080 / 8000 端口被占用 | 改 compose `ports` 的宿主侧端口，例如 `127.0.0.1:9080:80` |
| 前端能开但接口 502 | backend 尚未就绪或已退出，看 `docker compose logs backend` |
| `/health/ready` 返回 503 但页面能打开 | 库 `alembic_version` 落后于迁移 head：容器内 `docker compose exec backend python -m alembic upgrade head`，宿主机 `cd backend; python -m alembic upgrade head`。探针实时核对，跑完免重启即恢复 200；全新空库首启会自动 stamp head，不会卡在这里 |
| 容器里数据是空的 | 卷是新建的。把本机 `backend/data/worklog_data.db` 拷进卷：`docker cp .\backend\data\worklog_data.db workai-backend:/app/data/` 后重启 |
| 改了代码但容器没变化 | 需要 `docker compose up -d --build` 重新构建镜像 |
| 桌面精灵打开是 Electron 默认欢迎页 | `npx electron` 少了应用路径，必须写 `npx electron .` 或用 `npm start` / `npm run start:dev` |
| 桌面精灵窗口白屏 | 旧版用 `file://` 加载 dist 导致 `/assets/*` 404；v0.5.0 起生产模式改为回环自托管，重新 `npm run build` 后 `npm start` |
| Android 真机连不上后端 | 手机与电脑需同网段，`capacitor.config.ts` / 应用内 API 地址要指向电脑的局域网 IP，且 compose 端口需改为 `0.0.0.0` 绑定 |

## 相关文档

- 版本迭代与发布流程：[RELEASE.md](RELEASE.md)
- 路线图：[ROADMAP.md](ROADMAP.md)
- 设计系统：[DESIGN_SYSTEM.md](DESIGN_SYSTEM.md)
- 变更历史：[../CHANGELOG.md](../CHANGELOG.md)
