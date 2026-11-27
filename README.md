# WorkAi · 智能工作流

本地优先的智能工作流工具：工作记录、今日概览、AI 工作分析。前后端分离工程，按四周路线图演进至 Web + APP 双端（见 [docs/ROADMAP.md](docs/ROADMAP.md)）。

## 架构

| 层 | 技术 | 位置 |
| --- | --- | --- |
| 前端 | Vue 3 + Vite + TypeScript + Tailwind CSS v4 + Pinia + Vue Router | `frontend/` |
| 后端 | FastAPI + SQLite（repository 模式，无 ORM） | `backend/` |
| APP | Capacitor 壳工程（W3 启用） | `mobile/` |
| 旧版 | Streamlit 单文件版（冻结保留，可回退） | `legacy/` |

## 快速开始

### 1. 后端（端口 8000）

```bash
cd backend
pip install -r requirements.txt
copy .env.example .env        # 可选：配置 OPENAI_API_KEY 接入真实大模型
python -m uvicorn app.main:app --reload --port 8000
```

接口前缀 `/api/v1`：`/logs`（CRUD + 过滤）、`/stats/today`、`/ai/chat`、`/health`。
交互式文档：http://localhost:8000/docs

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

## 目录结构

```
WorkAi/
├── backend/            # FastAPI 后端
│   ├── app/
│   │   ├── api/v1/     # 路由：logs / stats / ai
│   │   ├── core/       # 配置（.env）
│   │   ├── db/         # sqlite 连接 + repository
│   │   ├── schemas/    # Pydantic 模型
│   │   ├── services/   # AI provider 抽象
│   │   └── main.py     # 入口
│   ├── data/           # worklog_data.db
│   └── .env.example
├── frontend/           # Vue3 前端工程
│   └── src/
│       ├── api/        # axios 客户端与接口封装
│       ├── components/ # ui/ 基础组件 + business/ 业务组件
│       ├── composables/# useTheme / useLogs / useAiChat
│       ├── layouts/    # DefaultLayout（侧边栏 + Aurora 背景）
│       ├── router/     # 路由
│       ├── stores/     # Pinia：log / chat / theme / toast
│       ├── styles/     # 设计系统：tokens / glass / effects / index
│       ├── types/      # 与后端 schema 对齐的类型
│       ├── utils/      # 日期 / 状态语义映射
│       └── views/      # Dashboard / Logs / Ai / Settings
├── mobile/             # Capacitor 壳工程（W3）
├── legacy/             # 冻结的 Streamlit 旧版 + 原 DB 备份
└── docs/               # ROADMAP.md / DESIGN_SYSTEM.md
```

## AI 配置

`backend/.env`（复制自 `.env.example`）：

- `OPENAI_API_KEY`：留空时使用本地规则分析（mock）；填写后走 OpenAI 兼容协议
- `OPENAI_BASE_URL`：兼容百炼等第三方 provider
- `OPENAI_MODEL`：模型名

## 设计与演进

- 设计系统（色板 / 玻璃层级 / 动效）：[docs/DESIGN_SYSTEM.md](docs/DESIGN_SYSTEM.md)
- 四周路线图（SSE 流式、图表、APP 打包、工作流引擎）：[docs/ROADMAP.md](docs/ROADMAP.md)

## 旧版回退

```bash
pip install streamlit
streamlit run legacy/app.py
```

旧版数据备份位于 `legacy/worklog_data.db`；当前生产数据为 `backend/data/worklog_data.db`。
