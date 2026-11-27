# WorkAi 迭代路线图（一个月 · 四周）

目标：集成为网页与 APP 都能正常使用的强大工作流工具。
状态标记：[x] 已完成 / [ ] 待实施

## W1 · 工程化重构与功能对齐 [x]（本次交付）

- 前后端分离：FastAPI（`backend/`）+ Vue 3 / Vite / TypeScript / Tailwind CSS v4 / Pinia / Vue Router（`frontend/`）
- 设计系统 v1：双主题 tokens、三级玻璃拟态、Aurora 背景、流光 / 扫光 / stagger / 打字光标等 AI 特效
- 工作记录 CRUD（含过滤、编辑、删除）、今日统计、AI 问答（同步接口，mock / 真实模型透明切换）
- 暗 / 亮主题切换与持久化；窄屏响应式布局
- 旧 Streamlit 代码冻结于 `legacy/`，数据迁移至 `backend/data/worklog_data.db`

## W2 · 数据智能与 AI 体验 [ ]

- AI 对话升级 SSE 流式输出（`/api/v1/ai/chat/stream`），聊天历史持久化（新增 `messages` 表）
- ECharts 统计图表：周趋势折线、状态分布环图、项目投入条形
- 项目与标签管理：`projects` / `tags` 表 + 管理页
- 命令面板（Ctrl+K）：快速记录、跳转、切换主题

## W3 · 双端与离线 [ ]

- 移动端响应式精修 + PWA（manifest + Service Worker + 离线静态缓存）
- Capacitor 壳工程落地 `mobile/`：Android 打包首发（iOS 待证书就绪）
  - `npm i @capacitor/core @capacitor/cli @capacitor/android`
  - `npx cap init WorkAi com.workai.app --web-dir=../frontend/dist`
- 离线写入队列：IndexedDB 暂存 + 网络恢复自动同步（冲突以服务端为准）
- 每日提醒：APP 本地通知插件（固定时间推送"记录今日工作"）

## W4 · 工作流引擎与发布 [ ]

- 工作流模板 v1：重复任务（每日 / 每周）、状态机流转（todo → doing → done / blocked）
- 提醒中心：截止日期字段 + 到期提醒
- 设置中心：AI provider 可视化配置、主题编辑器（主色 / 圆角）、数据导出导入（JSON / CSV）
- 部署与发布：Docker Compose 一键部署（frontend dist 由后端托管）、版本号与发布检查清单

## 里程碑验收口径

| 周 | 验收 |
| --- | --- |
| W1 | Web 端 CRUD / 统计 / AI 问答闭环，双主题可用，type-check / lint / build 全绿 |
| W2 | 流式对话可见打字机效果；图表页数据与记录一致 |
| W3 | Android 真机安装 APK，离线记录可补同步 |
| W4 | 模板任务自动生成；Docker 部署一条命令启动 |
