# 线上环境开工文档（M5 · PROD）

> 对应需求 **12**（实现顺序：先本地 → 线上环境，不可颠倒）与 **13**（多地备份、云存储、本地与线上同步保证数据真实可靠）及需求 14（安全红线）。
> 相关：[MILESTONES.md §七](MILESTONES.md) · [SECURITY.md §六](../10-ARCHITECTURE/SECURITY.md)（本文即其要求的「开放理由、端口、防火墙放行清单」）· [ADR-003](../10-ARCHITECTURE/ADR.md)（SQLite 为主 / PG 可切换）· [ADR-010](../10-ARCHITECTURE/ADR.md)（3-2-1 备份与恢复演练）· [ADR-014](../10-ARCHITECTURE/ADR.md)（可观测与闸门）· [DEPLOYMENT.md](../DEPLOYMENT.md)（本地与 Docker 现状）· [RELEASE.md](../RELEASE.md)（发布检查单）
> 状态：**2026-12-15 起草**；**2026-12-31 拍板 D2/D3/D4**（见 §九）——SQLite(WAL) 为主、S3 兼容对象存储异地备份、Caddy 自动 ACME。D1（云主机与域名）在 M5-A 部署前给出，D5 在 M5-F 收工前拍板。
> 覆盖需求编号：12、13、14；间接覆盖 7（AI 线上可用）、9（多用户权限在公网环境生效）。

## 一、目标（开工时写，收工时对照）

1. **一台云主机跑起线上实例**：Linux + Docker Compose，HTTPS 单入口，浏览器/APP 可访问，`/health/ready` 探针全绿。
2. **本地 ↔ 线上同步闭环（需求 13 核心）**：同一账号两台设备（本地与线上各一 `device_id`）双向 `push/pull` 后数据一致，冲突走 409 + 冲突留存，无重复无丢行。
3. **3-2-1 备份落地**：本机备份（M4b 已交付）+ **一份真离机副本** + 自动调度；用异地副本完成一次**恢复演练**（sha256 / `quick_check` / 行数 / 游标四项对账）。
4. **NFR 线上口径达标**（[SYSTEM.md §六](../10-ARCHITECTURE/SYSTEM.md)）：首屏 P95 < 2s、接口 P95 读 < 80ms / 写 < 150ms（服务端处理时间）、50 并写无 `SQLITE_BUSY`、24h RSS < 220MB。
5. **可回滚**：发布 = 可执行流程（备份 → 迁移预览 → 升级 → 冒烟 → 观察），回滚 = 镜像回切 + 数据零丢失；迁移只加列不删列的兼容窗口写进流程。
6. **PG 切换验证**：同一条 Alembic 链在 PostgreSQL 16 上 `upgrade head → downgrade base → upgrade head` 两轮通过（方言分流见 §5.3）；线上主库形态按 D2 裁决。

## 二、范围（明确不做什么）

| 不做 | 理由 |
| --- | --- |
| Kubernetes / 多机集群 / 负载均衡 | 单机 Docker 满足个人与小团队形态（需求 12 的「线上」是单实例）；集群化没有业务驱动 |
| CI/CD 流水线 | 仓库无 CI（用户拍板 3-A），发布仍走本地闸门 `quality_gate.py --release` + 手动部署（ADR-014） |
| 开放公网注册 | `registration:toggle` 维持关闭，账号由超管创建（SECURITY §二） |
| Android 打包 / 内网 VM / 桌面精灵新功能 | 属 M6（需求 12 的顺序） |
| 向量 RAG / embedding 外连 | M4 已定 FTS5 RAG 一期；向量化留 M6 评估 |
| 线上直接 `alembic downgrade` | 破坏性操作；回滚以「代码回切 + 备份还原」为准（§5.6） |

## 三、现状基线（2026-12-15 侦察结论）

**已具备（可直接复用）**：

- Docker Compose 两服务 + 健康检查（backend `healthcheck` 30s）；`/health` 与 `/health/ready`（真实 `SELECT 1` + `journal_mode` + 迁移版本核对，ADR-014）。
- 备份 API（M4b-D）：SQLite Backup API + sha256 清单 + 保留 14 份 + 两段式恢复（pending → 重启应用）。
- 认证与权限：`AUTH_ENABLED` + JWT/refresh 轮换 + 五角色权限点（M4）；登录失败计数锁定（防爆破）。
- 结构化日志命名空间 `workai.<domain>`（ADR-014）。
- 前端 nginx 反代骨架：`X-Forwarded-For` / `X-Forwarded-Proto` 已透传，`/assets` 长缓存、SW/manifest 不缓存。
- 测试基线：pytest **409 passed / 3 skipped**（2026-12-15 实测）；冒烟全量（基线 169 项，2026-12-09，以实跑汇总为准）；TD-22 已销（PG 建表前置就绪）。

**缺口（本里程碑要补）**：

| # | 缺口 | 证据 | 归属批次 |
| --- | --- | --- | --- |
| G1 | 端口只绑回环（有意默认值），无对外形态与部署脚本 | `docker-compose.yml` 两处 `127.0.0.1` | M5-A |
| G2 | 镜像 tag 硬编码 `1.0.1`，版本由 compose 手改，回滚不便 | `docker-compose.yml` `image:` 两行 | M5-A |
| G3 | 无 TLS / HSTS / CSP；CORS 未按线上同源收紧 | nginx.conf 无安全头；`cors_origins` 默认仅本地开发白名单（localhost:5173）+ regex 含 `capacitor://localhost`/`null` | M5-B |
| G4 | uvicorn 未开 `--proxy-headers`（TD-39：`visitor_hash` 反代后 IP 失真） | `backend/Dockerfile` CMD；`request.client.host` 直取 | M5-B |
| G5 | SSE 经 nginx 未关缓冲（TD-42） | nginx.conf `location /api/` 无 `proxy_buffering off` | M5-B |
| G6 | `psycopg` 未启用；**FTS5 虚表与 `MATCH/bm25` 为 SQLite 专属**；0002/0004/0005 含 `INSERT OR IGNORE` | `requirements.txt` 注释行；`0007_info_domain.py:34`；`search_service.py:249/261` | M5-C |
| G7 | 备份只有本机目录，无异地副本、无调度、无恢复演练记录 | SYSTEM TD-24（本地部分已销）；SECURITY §八 | M5-D |
| G8 | `change_log` 无压缩作业（ADR-004 代价）；`sync_devices` 无写入方（TD-21） | `git grep sync_devices` 仅模型/schema；ADR-004 | M5-E |
| G9 | 无访问日志/请求 ID/慢请求观测；无 24h 内存曲线；50 并写压测脚本缺失 | ADR-014 仅定命名空间 | M5-E |
| G10 | 无灰度与回滚演练；AI 消息保留策略未定（TD-41）；`secret:rotate` override 随库备份含密钥（TD-44） | SYSTEM TD-41/TD-44 | M5-D/F |

## 四、开放理由、端口与防火墙放行清单（SECURITY §六.2 的强制项）

**开放理由**：需求 12 要求「本地 → 线上环境」；需求 13 要求多地访问与异地备份。线上实例是**唯一公网入口**，其余组件不出网。

| 方向 | 端口/协议 | 来源/目的 | 用途 | 约束 |
| --- | --- | --- | --- | --- |
| 入站 | 80/tcp | 0.0.0.0/0 | ACME HTTP-01 验证 + 301 跳转 443 | 不承载业务 |
| 入站 | 443/tcp | 0.0.0.0/0 | **唯一业务入口**（前端静态 + `/api` 反代） | TLS ≥1.2，HSTS |
| 入站 | 22/tcp | **仅管理 IP 白名单** | SSH 运维 | 非标端口 + fail2ban 列为 P1 可选 |
| 入站 | 8000、8080 | **禁止对公网** | 容器内部/回环调试 | compose 生产文件不发布这两个宿主端口 |
| 出站 | 443/tcp | AI provider 域名（仅当配置 `OPENAI_API_KEY`） | 大模型调用 | 未配置则零外连（DEPLOYMENT §3） |
| 出站 | 443/tcp | 备份目的地（对象存储/异机，D3 拍板） | 异地副本 | 仅备份用户/密钥权限 |
| 出站 | 80/443、53 | 系统源/镜像仓库/DNS | 系统更新与域名解析 | 按云厂商默认安全组收敛 |

**落盘与密钥**：数据只落命名卷 `workai-data` + 宿主备份目录（权限 600/700）；所有密钥（`JWT_SECRET`、`OPENAI_API_KEY`、`SECRET_BOX_KEY` 如启用）只经 `.env`/环境注入，不入镜像、不入库、不入 Git（SECURITY §七）。

## 五、技术设计要点

### 5.1 部署形态与发布（M5-A）

- **拓扑**：宿主 TLS 终止（Caddy 自动 ACME，D4 推荐）→ `127.0.0.1:8080` 前端容器（nginx 托管 + `/api` 反代）→ 容器网络内 `backend:8000`；**compose 生产文件不发布 8000/8080 宿主端口**，只由反代回环访问。
- **版本载体**：`image: workai-backend:${WORKAI_VERSION}`（compose 变量），版本由 `.env` 注入，回滚 = 改一个变量重启；消除 G2 硬编码。
- **发布脚本** `scripts/deploy.sh`（宿主执行）：`backup → alembic upgrade <当前>:head --sql 预览留档 → 拉取/构建 → up -d → /health/ready 等待 → 冒烟子集`；失败即停并保留旧容器。
- **生产环境变量清单**（新增项同步 `.env.example` + `test_config_parity.py`）：`AUTH_ENABLED=true`、`JWT_SECRET`（≥32 字节随机）、`LOCAL_TIMEZONE=Asia/Shanghai`、`DATABASE_URL`（默认空=SQLite）、`BACKUP_DIR`/`BACKUP_KEEP_DAILY`、`CORS_ORIGINS`（线上置空）、`TRUSTED_PROXY_IPS`（Docker 网段）。

### 5.2 反代与安全头（M5-B）

- **TLS**：Caddy 自动证书（推荐）或 nginx + certbot；证书自动续期；HTTP 301 → HTTPS；HSTS `max-age=15552000`（6 个月，确认后再升 1 年）。
- **CSP**（同源部署的收敛基线，实测 console 零违规后收紧）：
  `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; worker-src 'self'; manifest-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'`
  （`style-src 'unsafe-inline'` 为 Vue/ECharts 运行时样式保留；若实测可去则去。）
- **CORS**：线上同源 → `CORS_ORIGINS` 空 + `cors_origin_regex` 关闭；跨源仅 M6 内网 VM 再显式开（SECURITY §六.4）。
- **代理头与 TD-39**：uvicorn 启动加 `--proxy-headers --forwarded-allow-ips=<反代网段>`；`visitor_hash` 改取 `X-Forwarded-For` 首段（只信任反代 hops）；回归：短链计数跨 IP 去重用例。
- **SSE / TD-42**：`location /api/` 加 `proxy_buffering off; proxy_cache off;` + 响应头 `X-Accel-Buffering: no`；断线重连实测（整段降级路径已存在）。
- **请求体上限**：`client_max_body_size 10m`（八表导入/导出 JSON 量级；按实测调）。
- **限速**：登录/认证路径在反代层加 `limit_req`（如 10r/s burst），与后端失败计数锁定双层防护。

### 5.3 PostgreSQL 切换验证（M5-C）

**现状障碍（已核实，不是理论风险）**：

1. `0007_info_domain.py` 以 `CREATE VIRTUAL TABLE search_index USING fts5(...)` 建索引表——PG 无 FTS5，`upgrade head` 在该版本直接失败。
2. `search_service.py` 用 `MATCH` + `bm25()`（FTS5 专属函数）——PG 无对等物。
3. `0002/0004/0005` 数据段用 `INSERT OR IGNORE` 语法——PG 需 `ON CONFLICT DO NOTHING`。
4. `autoincrement`/partial index/batch 渲染已由 SQLAlchemy 处理（TD-22 已销），不构成障碍。

**设计**：

- 迁移与查询按方言分流：`0007` 在 PG 不建 FTS5 虚表（改为普通表或跳过，由 `dialect.name` 判定，保留 SQLite 原路径零变化）；`search_service` 在 PG 走 `ILIKE/plainto_tsquery` 降级（排序不含 bm25），SQLite 路径不动。**这属于迁移语义变更，需新增 ADR（候选 ADR-019：搜索后端方言分流）**。
- 验证口径：PG 16 容器 + `psycopg[binary]`（解除 requirements 注释，按方言惰性依赖）→ 全链 `upgrade head → downgrade base → upgrade head` 两轮 + 核心冒烟子集（tasks / sync / overview / 搜索降级）全绿；SQLite 全量 409 例零回归。
- **线上主库形态（D2）**：推荐 **SQLite(WAL) 为主、PG 仅验证**——单实例低并发（50 并写压测达标即满足需求 13 量级），搜索零改动、备份恢复链路已实战验证；PG 作为「可切换已验证」的备选，待真实并发/多实例需求再启用。若拍板直接切 PG，则搜索降级并入 M5 验收，工作量 +1 批。
- 测试策略不变：`conftest.py` 继续**禁止**测试连非 SQLite；PG 验证走独立脚本/标记（`scripts/pg_verify.py` 或 `pytest -m pg`），不混入默认闸门。

### 5.4 备份 3-2-1 与恢复演练（M5-D）

- **3-2-1 落地**：① 本机备份目录（已有，14 份保留）；② **异地副本**（D3 拍板：S3 兼容对象存储 / 另一台机器 rsync）；③ 至少一份**真离机**（异地副本本身即满足；可选季度冷备）。
- **调度**：宿主 cron（Linux）每日调后端备份（`docker compose exec backend python -m app...` 或调 Backup API）→ 产物推异地 → 异地侧做 sha256 校验；失败告警写 `notifications` 或宿主 mail（P1）。
- **保留**：本地 14 份（已有）+ 异地 30 天（可配）；TD-41 同期定案——AI 对话消息按天数清理作业（默认 90 天，可关），与备份保留策略同源配置。
- **恢复演练（验收硬项）**：取异地副本 → 全新临时实例（不同端口/独立卷）→ 校验清单（sha256/size/alembic_head）+ `quick_check` → 行数与 `/sync/state` 游标对账 → 记录 `iterations/M5.md`。**禁止**在正式实例上演练。
- TD-44：`secret:rotate` override 随库备份含密钥——评估密文存储（`SECRET_BOX_KEY` 环境注入 + Fernet，密钥不落库）；不做则显式接受并在 SECURITY §八 登记理由。

### 5.5 可观测与容量（M5-E）

- **请求 ID**：中间件生成/透传 `X-Request-Id`（入站有则沿用），写结构化日志与响应头，供反代日志与业务日志串链。
- **访问日志**：uvicorn access log 或反代日志二选一为准（推荐反代），`json-file` driver `max-size=10m max-file=5` 防磁盘吃满。
- **慢请求**：> 500ms 打 warning（读/写分阈值）；慢查询 `DB_ECHO` 只用于排障，不上生产。
- **24h 曲线**：宿主 cron 每 5 min 采 `docker stats` RSS → CSV；NFR < 220MB 判定用 24h P95。
- **压测**：`load_replay.py`（1000 条重放）打线上实例（脚本自建临时库，不碰生产数据）；新增 `scripts/concurrent_write.py`——50 并发写 × N 轮，断言 SQLite 无 `SQLITE_BUSY`（`busy_timeout=5000` 内）或 PG 无死锁。
- **change_log 压缩**（ADR-004 代价）：作业 `scripts/compact_changelog.py`，每日 cron；**保留规则 = 窗口（默认 180 天，可配）内全部行 + 每实体最新一条 + 全部 delete 墓碑**——这样任何设备从 `cursor=0` 全量重拉都能重建正确状态；`GET /sync/state` 增加 `min_cursor`，客户端 `cursor < min_cursor` 时把游标重置为 0 走全量基线（沿用 entityCache，**不清本地库**）。删除不重置自增序列（游标单调性不变）。压缩后必须验证：全量拉取一致性 + 增量拉取不重不丢。
- **TD-21 设备清单**：登录/首个同步请求按 `X-Device-Id` upsert `sync_devices`（last_seen_at/ua），`/sync/state` 回本设备信息；不新建对外接口。
- TD-34（多设备 `file_roots`）：维持 M4b 裁决「不改模型」，本文确认；TD-38（documents/对话不进 sync）：维持在线写 + 离线置灰，向量 RAG 留 M6。

### 5.6 灰度与回滚（M5-F）

- **灰度（单机最小可行）**：正式目录 + 影子目录两套 compose（不同宿主端口、同一份备份副本的库）；新镜像先在影子跑「迁移预览 + 冒烟子集 + 冒烟写真实库（造数自清理）」→ 通过后切正式端口。不做按比例流量灰度（单机无此必要）。
- **回滚预案（≤6 步，可执行）**：
  1. `docker compose down`（保留卷）；2. `.env` 的 `WORKAI_VERSION` 回上一 tag；3. `up -d`；4. `/health/ready` 核对（迁移版本落后 → 503 属预期，说明需按备份还原）；5. 如需库回滚：用发布前备份走两段式恢复（`pending → 重启应用`）；6. 冒烟子集 + 通知用户。
- **兼容窗口**：迁移只加列不删列（RELEASE 约定）；跨大版本的回滚以备份还原为准，**禁止线上直接 downgrade**。

## 六、批次拆解（M5-A → M5-F，依赖顺序）

| 批次 | 内容 | 依赖 | 状态 |
| --- | --- | --- | --- |
| **M5-A 部署基线与发布脚本** | `compose.prod.yml`（版本变量/不发布 8000、8080/网络隔离）+ `scripts/deploy.sh`（备份→预览→升级→就绪→冒烟）+ 生产 `.env` 清单（同步 `.env.example` + 配置对账用例）+ `/health/ready` 接入部署判定 + 首次部署手册（DEPLOYMENT 新章） | D1 | ✅ 2026-12-31 |
| **M5-B 反代与安全收敛** | TLS（D4）+ HSTS + CSP（实测收紧）+ CORS 同源 + `--proxy-headers`/`X-Forwarded-For` 信任链（TD-39 回归）+ `proxy_buffering off`（TD-42 断线重连实测）+ 请求体上限 + 登录路径限速 | A | ✅ 2026-12-31 |
| **M5-C PG 切换验证** | 解除 `psycopg` 注释（按方言惰性）+ 0002/0004/0005/0007 方言分流 + `search_service` PG 降级 + 新 ADR（搜索后端分流）+ PG 16 全链两轮 + 冒烟子集 + `scripts/pg_verify.py`（不进默认闸门） | A、D2 | ⏳ |
| **M5-D 3-2-1 备份与恢复演练** | 异地副本（D3）+ 每日调度 + 异地 sha256 校验 + 恢复演练一次（四项对账）+ TD-41 保留策略 + TD-44 密文评估 | A | ⏳ |
| **M5-E 可观测与容量** | 请求 ID + 访问日志/轮转 + 慢请求阈值 + 24h RSS 曲线 + 50 并写压测 + `change_log` 压缩作业与 `min_cursor` 协同 + TD-21 设备登记 + 本地↔线上同步一致性实跑（含冲突场景） | A、B（TD-39 依赖 B） | ✅ 2026-12-31 |
| **M5-F 灰度回滚与收工** | 影子环境流程 + 回滚演练一次 + 上线检查单定稿 + `iterations/M5.md` + 技术债台账刷新 + CHANGELOG + tag `v1.1.0` + GitHub Release | A–E | ⏳ |

> 顺序约束：A 是一切的前提；B 与 C/D 可并行（C 受 D2 阻塞、D 受 D3 阻塞）；E 的同步验收依赖 B 的代理头修复；F 收工。
> 每个批次独立可交付可用（任一节点可暂停不产生半成品）。
> **M5-A 交付记录（2026-12-31）**：`compose.prod.yml`（`${WORKAI_VERSION}` 注入/backend 不发布宿主端口、frontend 仅回环 8080/固定子网 `workai-net` 172.28.0.0/24/`./backups` 挂载/健康检查改 `/health/ready`）+ `scripts/deploy.sh`（构建→备份→迁移预览留档→升级→替换→就绪等待→只读冒烟子集，失败自动回滚上一镜像）+ `.env.prod.example` 生产清单与 `test_config_parity.py` 双向锁定 + `TRUSTED_PROXY_IPS` 配置项 + DEPLOYMENT §2.1 首次部署手册。云端实机执行受 D1（主机/域名）阻塞：本地交付完成，D1 给出后按手册部署即可。
> **M5-B 交付记录（2026-12-31）**：`deploy/caddy/Caddyfile`（D4 自动 ACME TLS + HTTP 301 + HSTS `max-age=15552000` + 隐藏 Server 头，上游 127.0.0.1:8080）→ nginx 安全头片段 `frontend/nginx-security-headers.conf`（CSP 基线 + XCTO/Referrer-Policy/Permissions-Policy，每个带 `add_header` 的 location 显式 include）+ API 反代公共片段 `frontend/nginx-api-proxy.conf`（`proxy_buffering off; proxy_cache off;` TD-42 + XFF 透传，`/api/`、`/api/v1/auth/`、`/api/v1/setup/` 三处复用）+ 登录/引导路径 `limit_req` 10r/s burst 20（429）+ `client_max_body_size 10m` + `server_tokens off`；CORS 同源：compose 透传 `CORS_ORIGIN_REGEX`（`.env.prod` 置空 = 关闭，`app/main.py install_cors` 归一 None；跨源无 `Allow-Origin`、预检 400）；TD-39：后端入口改 `app/serve.py`，把 `TRUSTED_PROXY_IPS=172.28.0.0/24,127.0.0.1`（compose 子网内 nginx peer + Caddy→回环端口后 nginx 追加的 `$remote_addr` 跳）喂给 uvicorn `proxy_headers/forwarded_allow_ips`（0.54 原生 CIDR，从右向左剥离可信跳），`_visitor_hash` 仍只读 `request.client.host` 不自行解析 XFF；内联主题脚本外置 `frontend/public/theme-init.js`（`script-src 'self'` 零内联）；新增 `tests/test_prod_hardening.py` 14 例（uvicorn 真中间件代理链/伪造 XFF、serve 单源、CORS 拒跨源/预检 400、compose/nginx/Caddy/Dockerfile 配置守卫）+ `test_config_parity.py` 补 `CORS_ORIGIN_REGEX`/信任链取值 + `test_assistant.py` 锁 SSE `X-Accel-Buffering: no`；DEPLOYMENT §2.1 新增「TLS 接入」；构建产物本地 CSP 实测 console 零违规。TLS 实机签发、nginx 断线重连（TD-42 实机复核）与端口扫描随 D1 主机部署复核。
> **M5-E 交付记录（2026-12-31）**：可观测——`app/core/observability.py`（`RequestContextMiddleware` 纯 ASGI：`X-Request-Id` 白名单 `^[A-Za-z0-9._:-]{1,64}$` 沿用/生成 32 hex/回写响应头，防日志注入；`workai.access` 每请求一行 INFO 访问日志 + `workai.http` 慢请求 WARNING 读 200ms / 写 500ms（`SLOW_REQUEST_READ_MS/WRITE_MS`，0 关闭）；`LogRecordFactory` 注入 `record.request_id`，`main.py` 日志格式 `[%(request_id)s]` 让全部业务日志自动串链；`serve.py` 关 uvicorn 自带 access_log 防重复）；nginx `log_format workai_json`（escape=json）+ `map $http_x_request_id $workai_req_id`（与后端同源白名单正则，非法回退 `$request_id`）→ `access_log /dev/stdout`，`X-Request-Id` 经 `nginx-api-proxy.conf` 透传后端；compose backend/frontend `logging: json-file` `max-size 10m / max-file 5` 防磁盘吃满；`scripts/collect_rss.py`（宿主 cron 每 5 分钟 `docker stats --no-stream` 采 RSS → CSV，`--report --hours 24 --budget-mb 220` 最近秩 P95 判定，退出码 0 达标 / 1 超标或无样本 / 2 采集失败）。容量——`scripts/concurrent_write.py` 50 并发 × 5 轮 = 250 次 `POST /tasks` 全部成功（ok 250/250、`SQLITE_BUSY` 0、4.148s、P50 444.1ms / P95 1164.2ms；修复前基线 181 ok / 69 busy / P95 6854.9ms / 35.1s）：**根因不是 busy_timeout 不够**，而是数据库连接上的阻塞 `threading.Lock` 闸门让等待者占满 anyio 默认 40 线程池令牌，持锁请求的响应校验 `serialize_response → run_in_threadpool` 拿不到令牌 → 永久互锁（只靠 30s 连接池超时打散）；**修法**：删除连接级闸门（`db/write_lock.py`），`get_uow` 改为 async generator，非 GET/HEAD/OPTIONS 在事件循环侧 `await asyncio.Lock`（按事件循环惰性建、WeakKeyDictionary 持有）串行化写事务，commit/rollback 后释放、`BaseException` 走 rollback，读请求不排队（WAL 并发读）；边界：进程内锁（单 worker 部署），不经 `get_uow` 的写路径（`/sync/push` 逐条事务等）仍靠 busy_timeout，但写事务窗口已压到毫秒级；`test_write_serialization.py` 5 例锁死（并发写全过 / 端点异常与关闭均释放闸门 / GET 不拿闸门）。压缩与同步——`app/shared/sync/compaction.py` + `scripts/compact_changelog.py`（`--days/--dry-run/--db`，`days<=0` 退出码 2）：保留 = 窗口（`CHANGELOG_RETENTION_DAYS` 默认 180 天）内全部行 ∪ 每实体最新一条 ∪ 全部 delete 墓碑；被删最大 id 写 `app_settings['sync.min_cursor']`，不重置自增序列；`/sync/state`、`/sync/changes`、`/sync/push` 均返回 `min_cursor`；前端 `entityCache.rebaseline`（`offline.ts` 检测本机游标 < `min_cursor` 触发）：重拉全量 `/tasks` 重建 srv 行、本地多出的 srv 行打墓碑、**不清本地库**（loc: 离线行原样保留）；`scripts/sync_consistency.py`（入闸门 `--load`）**34/34 PASS**——两设备（local-A / cloud-B）增量互拉 20/20 不重不丢、版本冲突→详情→merged push→resolve 两端收敛、设备登记、压缩后新设备从 0 全量重拉一致 + 从 `min_cursor` 增量不重不丢 + 压缩后新写游标单调；TD-21——`app/shared/sync/device_repo.py`（UA→platform electron/android/web、name 截断 80、cursor 只增、`last_seen_at` 单调；`register_device` 独立事务失败只 warn 不阻断登录）：登录（`POST /auth/login` 带 `X-Device-Id`）、`/sync/state`、`/sync/push` 按 `X-Device-Id` upsert `sync_devices`，`/sync/state` 回本设备 `device`（不新建对外接口）；TD-34/TD-38 按 §5.5 维持 M4b 裁决销账（不改模型 / 在线写 + 离线置灰）。测试：新增 `test_observability.py` 10 + `test_sync_devices.py` 6 + `test_changelog_compaction.py` 7 + `test_collect_rss.py` 7 + `test_write_serialization.py` 5 + `test_prod_hardening.py` 补 3（nginx JSON 日志/map、compose 日志轮转与保留窗口、Dockerfile COPY scripts）与 serve `access_log=False` 断言；pytest **468 passed / 3 skipped**，`quality_gate.py --load --frontend` 全绿（含 1000 条重放、并发写、同步一致性、前端三项）。线上 24h RSS 曲线、真实域名下 nginx 日志与宿主机 cron（采集/压缩）随 D1 主机部署复核。

## 七、验收标准（对照 MILESTONES §七 与需求 12/13）

| # | 验收项 | 口径 | 证据 |
| --- | --- | --- | --- |
| 1 | 线上可达 | HTTPS 证书链完整（评级 A- 以上）、HTTP 301、`/health/ready` 200 | 浏览器 + `curl -I` 记录 |
| 2 | **本地 ↔ 线上同步一致** | 两设备同一账号：本地断网写 20 条 → 补传 → 线上拉到 20/20；反向再 20/20；同任务两端改并发冲突 1 次走 409 + 冲突留存裁决 | 实跑记录 + `/sync/state` 对账 |
| 3 | **异地可恢复** | 异地副本 → 全新临时实例：sha256 匹配、`quick_check=ok`、行数与游标一致 | 演练记录进 `iterations/M5.md` |
| 4 | NFR 达标 | 首屏 P95 < 2s；读 P95 < 80ms / 写 P95 < 150ms（服务端处理时间）；50 并写无 `SQLITE_BUSY`；24h RSS < 220MB | Lighthouse + 反代日志 + 压测脚本 + RSS CSV |
| 5 | 安全收敛 | CSP 实测 console 零违规；CORS 拒绝跨源；端口扫描仅 80/443/22 开放；`git grep`/镜像 inspect 无密钥；越权 403 + `audit_logs` denied | 扫描记录 + 用例 |
| 6 | PG 切换（按 D2） | 若「SQLite 为主」：PG 全链两轮 + 冒烟子集通过并归档记录；若「切 PG」：上述 + 搜索降级验收 | `scripts/pg_verify.py` 输出归档 |
| 7 | 回滚演练 | 镜像回切 + `/health/ready` 恢复 + 冒烟子集通过；数据零丢失 | 演练记录 |
| 8 | 冒烟全量 | 线上实例冒烟全绿（造数前缀 + 自清理）；跑后残留 `tasks/info/change_log = 0` | 脚本输出归档 |
| 9 | 压缩安全 | `change_log` 压缩后：全量重拉一致、增量不重不丢、游标不回退；`min_cursor` 跳窗设备走全量基线且本地库不清 | 用例 + 实跑 |
| 10 | 收工动作 | `iterations/M5.md` + 技术债台账刷新 + CHANGELOG + tag `v1.1.0` + GitHub Release（按 RELEASE 步骤 9） | 仓库记录 |

## 八、风险与对策

| 风险 | 等级 | 对策 |
| --- | --- | --- |
| FTS5 不可移植导致 PG 链断裂 | **高** | D2 推荐 SQLite 为主；PG 仅验证；方言分流 + 搜索降级纳入 M5-C 范围（非顺手活） |
| 线上冒烟写真实库 | 中 | 造数前缀 + 自清理 + 跑后残留对账；正式数据前只在影子环境跑全量冒烟 |
| 域名/证书未定阻塞 B | 中 | 自签证书 + 本地 hosts 先演练流程；D1 拍板后立即切正式证书，不阻塞 A/E |
| 公网暴露认证接口被爆破 | 高 | 反代限速 + 后端失败计数锁定（已有）+ fail2ban（P1）；`AUTH_ENABLED=true` 强制 |
| 备份含密钥（TD-44） | 中 | 密文存储评估（P1）；未做则显式登记 + 备份目录 600 + 异地加密 |
| 单机磁盘故障即全丢 | **高** | 3-2-1 的「另一份」必须是真离机副本；季度恢复演练 |
| 长跑内存漂移 | 中 | 24h RSS 曲线（M5-E：`scripts/collect_rss.py` 宿主 cron 每 5 分钟采 `docker stats` RSS → CSV，`--report` 按 24h P95 对 220MB 预算判定）；超 220MB 即定位（FTS/连接池/缓存三处优先） |
| `change_log` 压缩造成跳窗设备漏数据 | 高 | 保留规则 = 每实体最新 + 全部墓碑 + 窗口内；`/sync/state` 暴露 `min_cursor`，跳窗走全量基线（不清本地库） |
| 时区/DST 在线上（UTC 主机） | 低 | `clock.py` 已单一入口 + `LOCAL_TIMEZONE` 显式；`test_clock.py` 11 例锁定（DST 日 23/25h） |
| 单机并发写超 SQLite 能力 | 中 | 50 并写压测卡口（M5-E：`scripts/concurrent_write.py` 入闸门 `--load`，隔离库实测 250/250 无 BUSY、P95 1164ms；`get_uow` 事件循环侧写闸门串行化写事务）；不达标则按 D2 切 PG（降级搜索一并启用） |

## 九、待拍板事项

| # | 事项 | 结论 | 状态/时点 |
| --- | --- | --- | --- |
| D1 | 云主机与域名（厂商/区域/规格/DNS 托管） | 任选 2C4G Linux 云主机 + 自有域名（待提供具体厂商/域名） | ⏳ M5-A 部署前 |
| D2 | 线上主库形态 | **SQLite(WAL) 为主**（PG 仅验证链路） | ✅ 2026-12-31 拍板 |
| D3 | 异地备份目的地（对象存储 vs 异机 rsync；即 REQUIREMENTS §五「云存储/多地备份选哪家」） | S3 兼容对象存储 + 服务端加密 | ✅ 2026-12-31 拍板 |
| D4 | TLS 方案 | Caddy 自动 ACME（零续期运维） | ✅ 2026-12-31 拍板 |
| D5 | 线上启用真实数据的时点（先影子后正式） | 全部验收项 1–9 通过后再切正式 | ⏳ M5-F 收工前 |

## 十、文档联动与收工动作

- **开工即改**：本文件建立后，在 [docs/README.md](../README.md) 目录树登记；[MILESTONES.md §七](MILESTONES.md) 标记开工。
- **批次落地时要改**：SECURITY §六/§八（TLS、CSP、代理头、密钥密文）、SYSTEM §六（NFR 实测数据回填）与 §七（TD-21/34/38/39/41/42/44 销账）、DEPLOYMENT（生产部署章）、DOMAIN-MODEL（若 `min_cursor`/`sync_devices` 语义变化）、新增 ADR（搜索后端方言分流）。
- **收工产物**：`iterations/M5.md`（用 [TEMPLATE.md](../iterations/TEMPLATE.md)）、上线检查单 + 回滚预案定稿、CHANGELOG + tag `v1.1.0` + GitHub Release、技术债台账刷新。
