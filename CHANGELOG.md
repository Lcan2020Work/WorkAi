# Changelog · WorkAi 版本迭代史

版本流程规范见 [docs/RELEASE.md](docs/RELEASE.md)，周路线图见 [docs/ROADMAP.md](docs/ROADMAP.md)。

## v0.4.0（当前 · W3 双端与离线 + 桌面精灵 + 旧代码清理）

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

- W4：SSE 流式对话、聊天历史持久化、工作流引擎（状态机）、提醒中心、Docker Compose 一键部署
- 每日本地通知（APP 插件）、iOS 打包（待证书）
