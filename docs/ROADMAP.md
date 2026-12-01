# WorkAi 迭代路线图（一个月 · 四周）

> ⚠️ **历史沿革文档**：本文件记录 v0.1.0 → v0.5.0 的四周交付计划（已完成部分不再改写）。
> **当前生效的排期、验收口径与风险登记在 [20-PLANNING/MILESTONES.md](20-PLANNING/MILESTONES.md)**；
> 本文件里未完成的条目（提醒中心、设置中心、projects/tags 表、SSE 流式）已并入 M1/M2/M4 的里程碑任务。

目标：集成为网页与 APP 都能正常使用的强大工作流工具。
状态标记：[x] 已完成 / [ ] 待实施

## W1 · 工程化重构与功能对齐 [x]（本次交付）

- 前后端分离：FastAPI（`backend/`）+ Vue 3 / Vite / TypeScript / Tailwind CSS v4 / Pinia / Vue Router（`frontend/`）
- 设计系统 v1：双主题 tokens、三级玻璃拟态、Aurora 背景、流光 / 扫光 / stagger / 打字光标等 AI 特效
- 工作记录 CRUD（含过滤、编辑、删除）、今日统计、AI 问答（同步接口，mock / 真实模型透明切换）
- 暗 / 亮主题切换与持久化；窄屏响应式布局
- 旧 Streamlit 代码冻结于 `legacy/`，数据迁移至 `backend/data/worklog_data.db`（源码已于 v0.4.0 删除，原始备份 `worklog_data.db.bak`）

## W2 · 数据智能与 AI 体验 [部分完成]

- [ ] AI 对话升级 SSE 流式输出（`/api/v1/ai/chat/stream`），聊天历史持久化（新增 `messages` 表）
- [x] 统计图表：周趋势面积折线 + 状态分布环图（零依赖 SVG 实现，未引入 ECharts）
- [ ] 项目与标签管理：`projects` / `tags` 表 + 管理页（当前为字符串字段 + 标签过滤）
- [x] 命令面板（Ctrl+K）：导航、主题、日报/周报、刷新、生成重复任务

## W3 · 双端与离线 [x]（本次交付，含桌面精灵追加项）

- [x] PWA：vite-plugin-pwa（manifest + Service Worker autoUpdate；静态壳离线缓存，GET 接口 NetworkFirst 兜底）
- [x] 离线写入队列：IndexedDB 暂存（`src/utils/idb.ts` + `stores/offline.ts`），axios 拦截器把失败的写操作自动入队，联网后按序重放（4xx 丢弃防死循环），侧栏显示待同步数
- [x] Capacitor Android 工程：`frontend/android/`（appId `com.workai.app`），`npm run cap:sync` 构建同步；APK 产出需 Android Studio / SDK
- [x] 桌面精灵（追加需求）：`desktop/` Electron 壳——透明置顶可拖拽特效图标（类 QQ 宠物），点击弹出菜单/今日进度气泡，支持系统托盘、主窗口联动
- [ ] 每日提醒：APP 本地通知插件（固定时间推送“记录今日工作”）
- [ ] iOS 打包（待证书就绪）

## W4 · 工作流引擎与发布 [x]（本次交付 v0.5.0）

- [x] 工作流规则引擎：触发器（记录创建 / 更新、状态流转、计时结束、专注写入）→ 条件（状态、优先级、标题 / 项目包含、标签、最小专注时长，AND）→ 动作（设置状态 / 优先级、添加标签 / 子任务、创建新记录、发送提醒）；`/workflow` 接口 + `/automation` 页面 + dry-run 试运行 + 运行历史
- [x] 工作流模板 v1：重复任务（每日 / 每周，v0.3.0 已交付）、状态机流转（看板拖拽 todo → doing → done / blocked）
- [ ] 提醒中心：截止日期字段 + 到期提醒（`notify` 动作目前仅写入运行历史，前端通知中心与每日推送待接）
- [ ] 设置中心：AI provider 可视化配置、主题编辑器（主色 / 圆角）、数据导出导入（JSON / CSV）
- [x] 部署与发布：Docker Compose 一键部署（nginx 托管 dist + 反代 `/api`，命名卷持久化，端口默认只绑回环）、版本号与发布检查清单（[RELEASE.md](RELEASE.md)）、部署文档（[DEPLOYMENT.md](DEPLOYMENT.md)）

## 里程碑验收口径

| 周 | 验收 |
| --- | --- |
| W1 | Web 端 CRUD / 统计 / AI 问答闭环，双主题可用，type-check / lint / build 全绿 |
| W2 | 流式对话可见打字机效果；图表页数据与记录一致 |
| W3 | PWA 可安装且离线可打开；断网写入进队、联网自动补同步；Android 工程可 `cap open` 出 APK；桌面精灵可拖拽/唤起主界面 |
| W4 | 模板任务自动生成；规则命中自动执行动作、可试运行并查运行历史；`docker compose up -d --build` 一条命令起前后端 |
