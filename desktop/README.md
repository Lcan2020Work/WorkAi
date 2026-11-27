# WorkAi 桌面壳（Electron · 桌面精灵）

类 QQ 宠物的桌面体验：一个透明、置顶、可拖拽的特效精灵图标常驻桌面，点击弹出菜单（打开主界面 / 刷新今日进度 / 隐藏 / 退出），配套系统托盘与主窗口。

## 组成

| 文件 | 作用 |
| --- | --- |
| `main.cjs` | Electron 主进程：主窗口 + 精灵窗口（透明/置顶/无边框）+ 托盘 + IPC |
| `preload.cjs` | contextBridge 注入 `window.petBridge`（move / action） |
| `../frontend/pet.html` + `src/pet/` | 精灵渲染层（Vite 多页入口，独立样式，不依赖主应用） |

## 运行

```powershell
# 开发模式（热更新，先启动 frontend 的 vite dev）
cd frontend; npm run dev
cd ../desktop; npm install; npm run start:dev

# 生产模式（加载 frontend/dist 构建产物）
cd frontend; npm run build
cd ../desktop; npm start
```

## 交互

- **拖拽精灵**：按住光球拖动，位置实时跟随（IPC 增量移动窗口）
- **单击精灵**：弹出菜单——打开主界面 / 刷新今日进度 / 隐藏精灵 / 退出
- **气泡**：启动问候与每 60s 今日进度播报（直连后端 `http://localhost:8000/api/v1`，未连接时提示离线队列兜底）
- **托盘**：双击打开主界面；右键菜单控制精灵显隐与退出
- 浏览器直接打开 `http://localhost:5173/pet.html` 可预览精灵动画（拖拽降级为页内移动）

## 打包发布（可选，后续）

使用 electron-builder / electron-forge 时可复用 `../frontend/public/icons/icon-1024.png` 作为安装图标；当前仓库未引入打包器，以开发/绿色方式运行为主。
