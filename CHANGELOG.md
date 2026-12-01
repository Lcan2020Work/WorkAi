# Changelog · WorkAi 版本迭代史

版本流程规范见 [docs/RELEASE.md](docs/RELEASE.md)，周路线图见 [docs/ROADMAP.md](docs/ROADMAP.md)。

## Unreleased（M0 地基，尚未 bump 版本，暂定下一版 v0.6.0）

> M0 拆为 M0-A（后端）/ M0-B（质量与 CI）/ M0-C（前端），执行顺序按用户拍板为 A → C → B。
> 详录：[docs/iterations/M0.md](docs/iterations/M0.md)（M0-A）、[docs/iterations/M0-C.md](docs/iterations/M0-C.md)（M0-C）。

- **后端地基（M0-A）**：SQLAlchemy 2 + Alembic 基线（`0001_baseline` / `0002_data_bridge` 旧数据桥接，旧表不删）、单 Engine + WAL + `session_scope` / `UnitOfWork`、统一 `ApiResponse[T]` 包裹与 `{DOMAIN}_{REASON}` 错误码、`/tasks` 新规范路由（游标分页 / 幂等 / 乐观锁 / 软删与恢复 / focus 工时）
- **同步协议 v2**：`change_log` 作为唯一事实流（自增 id 即游标）、`client_op_id` 幂等、`client_uuid` 离线映射、`base_version` 乐观锁、409 冲突在**独立短事务**落 `sync_conflicts`（外层回滚也不丢）
- **批量补传接口（M0-C）**：`POST /sync/push`（变更集批量，**逐条独立事务**，坏数据不连累整批，整批永远 200 并逐条给 `applied/duplicate/conflict/failed + details`）、`GET /sync/state`（`server_cursor / open_conflicts / server_time`）
- **离线队列重写（M0-C，需求 13 的关键闭环）**：IndexedDB 升级到 v2（`ops` 变更集 + `meta` 游标，**旧队列无损迁移**）；前端不再「重放 HTTP + 4xx 丢弃」，改为状态机批量补传，失败与冲突**留在队列等人处理**；同步自身请求标 `__noQueue` 避免自指排队；退避不拦手动“立即同步”
- **六板块 IA（M0-C，ADR-015）**：`src/config/nav.ts` 作为导航单一来源，同时驱动侧栏分组、路由生成与命令面板；未就绪页统一挂占位页并标里程碑；`/` → `/overview`，旧路径 `/logs` → `/tasks/today`、`/ai` → `/assistant` 重定向不砍
- **同步状态面板**：`SyncPanel.vue` + 侧栏/顶栏入口（带待处理角标），展示连接态、本机/服务端游标、待同步 / 失败 / 冲突，逐条可重试 / 丢弃 / 以本地为准 / 用服务端
- **回归与验证**：`scripts/smoke_api.py` 29 → **41 项断言**（新增批量 push 分桶、部分失败不回滚整批、整批重发幂等、`/sync/state`）；前端 type-check / lint / build 全绿；浏览器实跑断网 50 条 → 刷新不丢 → 恢复后自动补传 → 服务端 50 条无重复
- **仓库卫生（TD-09，用户拍板 1-A）**：`backend/data/*.db` 移出 Git 跟踪（`.gitignore` 取消注释 + `git rm --cached`，仅留 `.gitkeep`）；**不清 Git 历史**，历史提交与远端仍含旧库文件，彻底清洗需单独授权

## v0.5.0（当前 · W4 工作流引擎 + Docker 一键部署）

- **工作流规则引擎（自动化）**：触发器（记录创建 / 记录更新 / 状态流转 / 计时结束 / 专注写入）→ 条件（状态、优先级、标题包含、项目包含、标签、最小专注时长，多条 AND）→ 动作（设置状态、设置优先级、添加标签、添加子任务、创建新记录、发送提醒）
- **接口与可观测性**：`/workflow/rules` 增删改查、`/workflow/dry-run` 用现有记录试运行（不落库）、`/workflow/events` 运行历史与清空；命中即时执行并累计 `run_count` / `last_run_at`，`create_log` 动作不再回灌引擎，天然避免递归
- **前端自动化页**：新增 `/automation` 路由 + 侧栏导航 + 命令面板入口；规则编辑器（条件与动作动态增删）、概览统计（规则数 / 启用中 / 累计触发 / 最近运行）、试运行结果卡片、运行历史时间线
- **Docker 一键部署**：`backend/Dockerfile`（python:3.12-slim）+ `frontend/Dockerfile`（node:20-alpine 构建 → nginx:1.27-alpine 托管）+ `frontend/nginx.conf`（SPA 回退、`/api` 反代、sw.js 与 manifest 禁缓存）+ `docker-compose.yml`（命名卷持久化、健康检查、端口默认只绑 `127.0.0.1`）+ 双 `.dockerignore`（`.env` 与构建产物不入镜像）
- **部署文档**：新增 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)——本地开发、Docker 部署与运维备份、安全与合规要点（回环绑定 / 零外网依赖 / 密钥注入 / 代理环境注意事项）、生产化加强、FAQ
- 数据库增量迁移：新增 `workflow_rules`、`workflow_events` 两张表，旧表结构未改动

## v0.4.0（W3 双端与离线 + 桌面精灵 + 旧代码清理）

- **PWA**：vite-plugin-pwa（manifest + Service Worker autoUpdate），应用可安装；静态壳离线缓存，GET 接口 NetworkFirst 兜底
- **离线同步队列**：写操作断网自动存入 IndexedDB，联网后按序重放（4xx 丢弃防死循环）；侧栏实时显示「离线模式 / N 条待同步」
- **Capacitor Android**：原生工程生成于 `frontend/android/`（appId `com.workai.app`），`cap:sync` / `cap:open` 出 APK；后端 CORS 放行 `capacitor://localhost` / `https://localhost` / `null`
- **桌面精灵（Electron）**：`desktop/` 壳——透明置顶可拖拽特效光球（类 QQ 宠物），单击弹菜单（打开主界面 / 刷新今日进度 / 隐藏 / 退出），今日进度气泡播报，系统托盘，单实例锁
- **品牌图标**：零依赖 Node 脚本生成 192/512/1024 PNG + favicon.svg（`npm run icons`）
- **旧代码删除**：`legacy/` Streamlit 代码与根目录残留（空 package-lock.json、__pycache__）已移除；原 DB 备份迁至 `backend/data/worklog_data.db.bak`

## v0.3.0（记录维度与交互反馈增强）

- 记录维度：计时（start/end/duration_min）、番茄钟专注时长、优先级 + 截止日（逾期脉冲）、标签 + 关联链接、项目 + 子任务清单
- 流转与自动化：看板拖拽 / 列表 / 时间轴三视图；重复任务模板（每日 / 每周，幂等生成）
- AI 与特效：晨间简报（可朗读）、AI 智能填充、日报/周报弹窗、礼花、数字滚动、零依赖 SVG 渐变图表、命令面板（Ctrl+K）
- 后端增量迁移：log_entries 新字段 + subtasks / templates 表；timer / focus / subtasks / templates / stats(week) / ai(briefing·suggest·report) 接口

## v0.2.0（W1 工程化重构）

- 前后端分离：FastAPI + SQLite（repository 模式）/ Vue 3 + Vite + TypeScript strict + Tailwind CSS v4 + Pinia + Vue Router
- 设计系统 v1：双主题 tokens、三级玻璃拟态、Aurora 背景、流光 / 扫光 / stagger / 打字光标等 AI 特效
- 工作记录 CRUD（过滤 / 编辑 / 删除）、今日统计、AI 问答（mock / 真实模型透明切换）
- 旧 Streamlit 代码冻结于 `legacy/`，数据迁移至 `backend/data/worklog_data.db`

## v0.1.0（Streamlit 原型）

- 单文件 `app.py` + SQLite 的工作日志原型（AI 引擎 / 样式 / 数据库模块拆分）
- 已于 v0.4.0 删除源码；原始数据备份保留于 `backend/data/worklog_data.db.bak`

## 规划中

- W5：SSE 流式对话、聊天历史持久化、提醒中心（规则 `notify` 动作接入前端通知与每日推送）
- 每日本地通知（APP 插件）、iOS 打包（待证书）
- 规则引擎增强：OR / 分组条件、定时触发器、动作间条件分支、Webhook 出站动作
