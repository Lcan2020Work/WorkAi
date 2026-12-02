# WorkAi · 智能工作流

本地优先的智能工作流工具：工作记录、今日概览、自动化规则引擎、AI 工作分析。前后端分离工程，Web（PWA 可安装）+ Android APP + 桌面精灵三端形态，支持 Docker 一键部署（见 [docs/ROADMAP.md](docs/ROADMAP.md)）。

## 项目基线（开工先读）

需求、架构、决策、里程碑全部落盘在仓库，**不依赖对话记忆**：

| 内容 | 文档 |
| --- | --- |
| 17 条需求追溯矩阵（唯一事实源） | [docs/00-CHARTER/REQUIREMENTS.md](docs/00-CHARTER/REQUIREMENTS.md) |
| 长期原则与安全红线（数据不丢 / 不越权 / 不泄漏） | [docs/00-CHARTER/PRINCIPLES.md](docs/00-CHARTER/PRINCIPLES.md) |
| 系统架构、限界上下文、NFR、技术债台账 | [docs/10-ARCHITECTURE/SYSTEM.md](docs/10-ARCHITECTURE/SYSTEM.md) |
| 架构决策记录 ADR-001~014 | [docs/10-ARCHITECTURE/ADR.md](docs/10-ARCHITECTURE/ADR.md) |
| 数据字典与同步协议不变式 | [docs/10-ARCHITECTURE/DOMAIN-MODEL.md](docs/10-ARCHITECTURE/DOMAIN-MODEL.md) |
| 五类账户权限与本地文件桥安全设计 | [docs/10-ARCHITECTURE/SECURITY.md](docs/10-ARCHITECTURE/SECURITY.md) |
| M0–M7 里程碑与验收口径 | [docs/20-PLANNING/MILESTONES.md](docs/20-PLANNING/MILESTONES.md) |
| 六大板块功能完备性矩阵（P0/P1/P2） | [docs/20-PLANNING/FEATURE-MATRIX.md](docs/20-PLANNING/FEATURE-MATRIX.md) |
| 迭代纪要（M0-A 后端地基 / M0-C 前端与 outbox） | [docs/iterations/M0.md](docs/iterations/M0.md) · [docs/iterations/M0-C.md](docs/iterations/M0-C.md) |
| 文档体系索引与更新规则 | [docs/README.md](docs/README.md) |


## 架构

| 层 | 技术 | 位置 |
| --- | --- | --- |
| 前端 | Vue 3 + Vite + TypeScript + Tailwind CSS v4 + Pinia + Vue Router + PWA | `frontend/` |
| 后端 | FastAPI + SQLAlchemy 2 + Alembic + SQLite(WAL，PG 可切换) + 工作流规则引擎 | `backend/` |
| APP | Capacitor Android 工程（已生成，APK 需 Android Studio） | `frontend/android/` |
| 桌面 | Electron 壳：主窗口 + 可拖拽桌面精灵 + 托盘 | `desktop/` |
| 部署 | Docker Compose：python-slim 后端 + node 构建/nginx 托管前端 | `docker-compose.yml` |

## 快速开始

### 0. Docker 一键部署（推荐）

```bash
docker compose up -d --build
```

前端 http://127.0.0.1:8080 · 后端 http://127.0.0.1:8000/docs · 数据落在命名卷 `workai-data`。
端口默认只绑定 `127.0.0.1`（不暴露到局域网），运维与备份命令见 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)。

### 1. 后端（端口 8000）

```bash
cd backend
pip install -r requirements.txt        # 运行时钉死 Python 3.12
copy .env.example .env        # 可选：配置 OPENAI_API_KEY 接入真实大模型
python -m alembic upgrade head                    # 首次或迁移后
python -m uvicorn app.main:app --reload --port 8000
```

接口前缀 `/api/v1`：
- **新规范（M0-A 起，M0-C 接完同步链路）**：`/tasks`（CRUD + 游标分页 + 幂等 + 乐观锁 + focus / restore）、`/sync/push`（批量变更集补传，逐条独立事务）、`/sync/state`（游标 + 待处理冲突）、`/sync/changes`（增量拉取）、`/sync/conflicts`（冲突列表 / 裁决）、`/health`、`/health/ready`
- **旧接口（保留兼容，M1 起逐个切走）**：`/logs`、`/stats/today|week`、`/templates`、`/workflow`、`/ai/chat`
  - 旧接口的**写路径已挂双写桥**（`services/log_bridge.py`）：`/logs` 及其计时/专注/子任务写入会同步产出 `tasks` + `change_log`，映射键 `tasks.client_uuid = "legacy:<log_id>"`，因此跨设备能看到每天真实写的那部分数据
- 尚未实现（**文档里出现≠已有接口**）：`/sync/devices`——`sync_devices` 表已建但全仓无写入方，设备登记随 M1 多用户一起做

交互式文档：http://localhost:8000/docs · **一条命令跑完全部验证**：`python backend/scripts/quality_gate.py --release`（**10 项**：ruff / pytest **131 例** / 漂移对账 / 库体检 / 冒烟 / 重放压测 / 崩溃演练 / 前端三项，退出码 `0` = 可发布；日常提交用 `--quick`）

单跑入口：冒烟回归 `python scripts/smoke_api.py`（**51 项断言**，含双写桥一节；**会写真实库**并自清理）· 库体检 `python scripts/check_db.py` · 桥接对账 `python scripts/bridge_logs.py` · 示例数据 `python scripts/seed_demo.py`（默认干跑）

### 2. 前端（端口 5173，已代理 /api → 8000）

```bash
cd frontend
npm install
npm run dev
```

打开 http://localhost:5173 。

## 服务状态自检与端口占用排查

### 自检（PowerShell）

```powershell
# 后端是否存活（返回 {"status":"ok",...} 即正常）
Invoke-RestMethod http://localhost:8000/api/v1/health

# 前端 + 代理链路是否通（同样返回 ok 说明前后端整条链路正常）
(Invoke-WebRequest http://localhost:5173/api/v1/health -UseBasicParsing).Content

# 端口 → PID → 进程名
netstat -ano | findstr ":8000"
netstat -ano | findstr ":5173"
tasklist /FI "PID eq <上一步查到的PID>"
```

| 判断口径 | 结论 |
| --- | --- |
| `/api/v1/health` 返回 `status: ok` | 后端在跑 |
| http://localhost:8000/docs 能打开 | 后端在跑 |
| 5173 返回 HTTP 200 | 前端在跑 |
| `5173/api/v1/health` 也返回 ok | 代理通，页面能取到数据 |

### 停止服务

```powershell
taskkill /PID <后端PID> /F
taskkill /PID <前端PID> /F
```

`--reload` 模式下后端 PID 会随文件改动而变化，每次都要重新用 `netstat` 查，不要记死 PID；也可以直接在对应终端 Ctrl+C。

### 端口被占用：WinError 10013

启动后端时报 `ERROR: [WinError 10013] 以一种访问权限不允许的方式做了一个访问套接字的尝试。`，文案像权限问题，实际最常见的两类原因：

**1. 8000 端口已被占用**（多数是上一个后端实例还在跑）。先定位占用者：

```powershell
Get-NetTCPConnection -LocalPort 8000 -State Listen | ForEach-Object { Get-Process -Id $_.OwningProcess }
```

- 不需要重启：直接用现有实例，别再启第二个
- 需要重启：`taskkill /PID <PID> /F` 后重新执行启动命令
- 需要并存：改用 `--port 8001`，并同步修改 `frontend/vite.config.ts` 中 `server.proxy['/api'].target`，否则前端仍代理到 8000

**2. 端口落在系统排除区间**（Hyper-V / WSL / Docker 的 WinNAT 保留段）：

```powershell
netsh interface ipv4 show excludedportrange protocol=tcp
```

若目标端口在输出区间内，换一个端口，或重启机器让保留段重新分配。

## 常用脚本（frontend/）

| 命令 | 作用 |
| --- | --- |
| `npm run dev` | 开发服务器 |
| `npm run build` | 类型检查 + 生产构建（dist/） |
| `npm run type-check` | vue-tsc 类型检查 |
| `npm run lint` / `lint:fix` | ESLint 检查 / 修复 |
| `npm run format` | Prettier 格式化 src/ |
| `npm run icons` | 重新生成品牌 PNG 图标（零依赖脚本） |
| `npm run cap:sync` | 构建并同步 Web 产物到 Android 工程 |
| `npm run cap:open` | 用 Android Studio 打开工程（出 APK） |

## PWA / 离线队列 / Android / 桌面精灵（W3）

- **PWA**：浏览器打开 http://localhost:5173 地址栏可“安装应用”；Service Worker 缓存静态壳，断网也能打开并回看最近数据（GET NetworkFirst）。
- **离线队列（M0-C 重写）**：写操作先记成本机 **变更集**（IndexedDB v2：`ops` + `meta`，旧队列无损迁移）；联网后按实体批量 `POST /sync/push` 补传，失败与冲突**不再静默丢弃**而是留在面板等人处理；侧栏/顶栏实时显示“N 条待补传”，点开即同步面板（游标对比 / 重试 / 丢弃 / 以本地为准 / 用服务端）。
- **已实跑验证**：断网 50 条新建 → 刷新不丢 → 恢复网络自动补传 → 服务端 50 条无重复（[docs/iterations/M0-C.md](docs/iterations/M0-C.md)）。
- **Android**：工程在 `frontend/android/`，构建流程见 [mobile/README.md](mobile/README.md)。
- **桌面精灵**（类 QQ 宠物）：`cd desktop && npm install && npm run start:dev`，桌面右下角出现可拖拽的发光精灵，点击弹菜单/今日进度气泡，详见 [desktop/README.md](desktop/README.md)。

## 自动化规则引擎（W4）

侧栏「自动化规则」（`/automation`，命令面板 Ctrl+K 可直达）把重复的人工操作变成规则：

| 环节 | 可选项 |
| --- | --- |
| 触发器 | 记录创建时 / 记录更新时 / 状态流转时 / 计时结束时 / 专注写入时 |
| 条件（AND，留空即不限） | 状态 / 优先级 / 标题包含 / 项目包含 / 含标签 / 专注不少于 N 分钟 |
| 动作（按顺序执行） | 设置状态 / 设置优先级 / 添加标签 / 添加子任务 / 创建新记录 / 发送提醒 |

例子：「标题含 bug 的新记录 → 自动打 `auto-bug` 标签 + 发提醒」、「状态转为已完成 → 自动加一条『写复盘笔记』子任务」。

- 规则由后端在业务节点同步评估并直接落库，命中后累计 `run_count` / `last_run_at` 并写入运行历史（页面可查可清空）
- 保存前可点「试运行」：拿现有记录跑一遍条件与动作，**不写数据库**
- `create_log` 动作直接走仓储层，不会再次触发引擎，因此不存在递归风暴
- 规则与历史存在 `workflow_rules` / `workflow_events` 两张新表，旧表结构未变，升级无需数据迁移

## 目录结构

```
WorkAi/
├── backend/            # FastAPI 后端
│   ├── app/
│   │   ├── api/v1/     # 路由：tasks / sync（新规范）+ logs / stats / ai / templates / workflow（旧兼容）
│   │   ├── core/       # config（.env）/ deps（DI）/ errors（错误码）
│   │   ├── db/         # engine / session / uow / models / migrations(Alembic) / repository（旧 shim）
│   │   ├── repositories/  # 唯一写 SQL 的一层
│   │   ├── schemas/    # Pydantic 模型（含 ApiResponse 包裹与游标分页）
│   │   ├── services/   # task / sync / ai provider / 工作流规则引擎 / 模板物化触发点
│   │   └── main.py     # 入口
│   ├── scripts/        # quality_gate（本地闸门）/ check_db / smoke_api / bridge_logs / seed_demo / load_replay / crash_drill / ddl_dump / sqlq（迁移用 python -m alembic）
│   ├── tests/          # pytest（131 例）：配置单源 / 任务分页 / 双写桥 / 同步协议 / 项目仓储（去重+进度分母）/ 模板物化（GET 只读+启动钩子）/ 迁移链 / 时间基准（本地时区+DST）/ 计时器 UTC——全部跑临时库，不碰生产数据
│   ├── data/           # worklog_data.db（**已不再被 Git 跟踪**：.gitignore + git rm --cached，仅留 .gitkeep）
│   ├── Dockerfile
│   └── .env.example
├── frontend/           # Vue3 前端工程（PWA 多页：index.html + pet.html）
│   ├── android/        # Capacitor Android 原生工程（cap add 生成）
│   ├── nginx.conf      # 容器站点配置：SPA 回退 + /api 反代
│   ├── Dockerfile      # node 构建 → nginx 托管（多阶段）
│   └── src/
│       ├── api/        # axios 客户端（含离线入队拦截与 X-Device-Id）+ sync 接口封装
│       ├── components/ # ui/ 基础组件 + business/ 业务组件（含 SyncPanel 同步面板）
│       ├── composables/# useTheme / useLogs / useAiChat / useCountUp
│       ├── config/     # nav.ts——六大板块 IA 的单一来源（侧栏/路由/命令面板共用）
│       ├── layouts/    # DefaultLayout（分组导航 + Aurora 背景 + 同步状态入口）
│       ├── pet/        # 桌面精灵渲染层（PetApp + 独立样式）
│       ├── router/     # 路由（由 nav.ts 生成，未就绪页挂占位页，旧路径重定向）
│       ├── stores/     # Pinia：log / chat / theme / toast / offline（outbox 状态机）
│       ├── styles/     # 设计系统：tokens / glass / effects / index
│       ├── types/      # 与后端 schema 对齐的类型（含 sync.ts 同步协议）
│       ├── utils/      # 日期 / 语义映射 / fx 事件总线 / idb（IndexedDB v2）
│       └── views/      # Dashboard / Logs / Ai / Automation / Settings / Placeholder
├── desktop/            # Electron 壳：主窗口 + 桌面精灵 + 托盘
├── mobile/             # 说明文件（Android 工程已迁至 frontend/android）
├── docker-compose.yml  # 一键部署：backend + frontend（端口只绑 127.0.0.1）
├── CHANGELOG.md        # 版本迭代史
└── docs/               # 见 [docs/README.md](docs/README.md)：Charter / Architecture / Planning / iterations + RELEASE / DEPLOYMENT / DESIGN_SYSTEM / ROADMAP
```

## AI 配置

`backend/.env`（复制自 `.env.example`）：

- `OPENAI_API_KEY`：留空时使用本地规则分析（mock）；填写后走 OpenAI 兼容协议
- `OPENAI_BASE_URL`：兼容百炼等第三方 provider
- `OPENAI_MODEL`：模型名

## 版本与迭代

- 当前版本 **v0.6.0**（已于 2026-12-02 打 tag，同日挪至 M0 收工点 `ceec159`，未 push；M0 地基：后端 SQLAlchemy 2 + Alembic + 同步协议 v2、前端 outbox 对齐、本地质量闸门与 **61 例**回归），历史条目见 [CHANGELOG.md](CHANGELOG.md)
- **M1 工作中心进行中**（开工文档：[docs/30-PRODUCT/工作中心.md](docs/30-PRODUCT/工作中心.md)）：TD-25（分页 total）、TD-27（项目进度分母）、TD-28（`GET /stats/today` 不再写库）、TD-26（本地时区基准 + 0004 完成时间回填，生产库已升级）与 TD-29（计时器 UTC + 0005 防御性清洗，生产库已升级）已修，回归已扩到 **131 例**，以下数字描述的是工作区而不是已打的 tag
- 版本号真源只有一处（`backend/app/core/config.py:app_version`），其余 6 处手抄：[docs/RELEASE.md](docs/RELEASE.md) 步骤 3
- 迭代与发布流程（版本号同步位置、验证清单、打标、回滚约定）：[docs/RELEASE.md](docs/RELEASE.md)
- 部署与运维（本地开发 / Docker / 安全合规 / FAQ）：[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)
- 里程碑排期与验收口径（当前生效）：[docs/20-PLANNING/MILESTONES.md](docs/20-PLANNING/MILESTONES.md)
- 历史四周路线图（v0.5.0 沿革保留）：[docs/ROADMAP.md](docs/ROADMAP.md)
- 设计系统（色板 / 玻璃层级 / 动效）：[docs/DESIGN_SYSTEM.md](docs/DESIGN_SYSTEM.md)
- 旧 Streamlit 源码已于 v0.4.0 删除；原始数据备份保留在 `backend/data/worklog_data.db.bak`，当前生产数据为 `backend/data/worklog_data.db`——**两者均已移出 Git 跟踪**（用户拍板 1-A：只停跟踪，不清 Git 历史；历史提交与远端仍含旧库文件，如需清洗要单独授权）
