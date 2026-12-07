/**
 * WorkAi 桌面壳：主窗口 + 桌面精灵（透明置顶可拖拽）+ 系统托盘。
 * 开发：先 `npm run dev`（frontend），再 `npm run start:dev`（desktop）。
 * 生产：先 `npm run build`（frontend），再 `npm start`（desktop）。
 * 生产模式下本进程在 127.0.0.1 临时端口自托管 frontend/dist（Node 内置 http，
 * 不装依赖、不访问外网）：file:// 下构建产物的绝对资源路径与 history 路由都会失效。
 */
const path = require('node:path')
const fs = require('node:fs')
const http = require('node:http')
const { app, BrowserWindow, Tray, Menu, ipcMain, screen, globalShortcut } = require('electron')
const { registerBridge } = require('./lib/bridge.cjs')

const DEV = process.argv.includes('--dev') || process.env.WORKAI_DEV === '1'
const SMOKE = process.env.WORKAI_SMOKE === '1'
const DEV_URL = process.env.WORKAI_DEV_URL || 'http://localhost:5173'
const DIST = path.resolve(__dirname, '../frontend/dist')
const ICON = path.resolve(__dirname, '../frontend/public/icons/icon-192.png')
const PRELOAD = path.join(__dirname, 'preload.cjs')

let mainWin = null
let petWin = null
let tray = null
// 生产模式的自托管地址，whenReady 里启动静态服务后赋值
let APP_BASE = ''

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.webmanifest': 'application/manifest+json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.map': 'application/json',
}

/** 只绑回环、端口由系统分配的静态服务器：托管 dist 并做 SPA 回退。 */
function startStaticServer() {
  return new Promise((resolve, reject) => {
    const server = http.createServer((req, res) => {
      const pathname = new URL(req.url, 'http://127.0.0.1').pathname
      let file = path.resolve(DIST, '.' + decodeURIComponent(pathname))
      // 防路径穿越：解析后必须仍在 dist 内
      if (file !== DIST && !file.startsWith(DIST + path.sep)) {
        res.writeHead(403)
        res.end('forbidden')
        return
      }
      if (pathname === '/' || !fs.existsSync(file) || fs.statSync(file).isDirectory()) {
        // 带扩展名的缺失资源直接 404，其余按 SPA 回退到 index.html
        if (pathname !== '/' && path.extname(pathname)) {
          res.writeHead(404)
          res.end('not found')
          return
        }
        file = path.join(DIST, 'index.html')
      }
      res.writeHead(200, {
        'Content-Type': MIME[path.extname(file).toLowerCase()] || 'application/octet-stream',
        'Cache-Control': 'no-cache',
      })
      fs.createReadStream(file).pipe(res)
    })
    server.on('error', reject)
    server.listen(0, '127.0.0.1', () => resolve(server.address().port))
  })
}

function createMainWindow() {
  if (mainWin && !mainWin.isDestroyed()) {
    mainWin.show()
    mainWin.focus()
    return mainWin
  }
  mainWin = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 1024,
    minHeight: 680,
    backgroundColor: '#05070f',
    autoHideMenuBar: true,
    icon: ICON,
    webPreferences: { preload: PRELOAD, contextIsolation: true },
  })
  if (DEV) {
    mainWin.loadURL(`${DEV_URL}/`)
  } else {
    mainWin.loadURL(`${APP_BASE}/`)
  }
  mainWin.on('closed', () => {
    mainWin = null
  })
  return mainWin
}

function createPetWindow() {
  if (petWin && !petWin.isDestroyed()) return petWin
  const { width, height } = screen.getPrimaryDisplay().workAreaSize
  const W = 220
  const H = 300
  petWin = new BrowserWindow({
    width: W,
    height: H,
    x: width - W - 24,
    y: height - H - 24,
    transparent: true,
    frame: false,
    resizable: false,
    alwaysOnTop: true,
    skipTaskbar: true,
    hasShadow: false,
    fullscreenable: false,
    maximizable: false,
    minimizable: false,
    webPreferences: { preload: PRELOAD, contextIsolation: true },
  })
  petWin.setAlwaysOnTop(true, 'screen-saver')
  petWin.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true })
  if (DEV) {
    petWin.loadURL(`${DEV_URL}/pet.html`)
  } else {
    petWin.loadURL(`${APP_BASE}/pet.html`)
  }
  petWin.on('closed', () => {
    petWin = null
  })
  return petWin
}

function createTray() {
  tray = new Tray(ICON)
  tray.setToolTip('WorkAi · 智能工作流')
  tray.setContextMenu(
    Menu.buildFromTemplate([
      { label: '打开主界面', click: () => createMainWindow() },
      { label: '显示桌面精灵', click: () => createPetWindow().show() },
      { label: '隐藏桌面精灵', click: () => petWin && !petWin.isDestroyed() && petWin.hide() },
      { type: 'separator' },
      { label: '退出', click: () => app.quit() },
    ]),
  )
  tray.on('double-click', () => createMainWindow())
}

// 精灵窗口拖拽：渲染进程上报屏幕坐标增量
ipcMain.on('pet:move', (_event, { dx, dy }) => {
  if (!petWin || petWin.isDestroyed()) return
  const [x, y] = petWin.getPosition()
  petWin.setPosition(Math.round(x + dx), Math.round(y + dy))
})

ipcMain.on('pet:action', (_event, action) => {
  if (action === 'open-main') {
    createMainWindow()
  } else if (action === 'hide-pet') {
    if (petWin && !petWin.isDestroyed()) petWin.hide()
  } else if (action === 'quit') {
    app.quit()
  }
})

if (!app.requestSingleInstanceLock()) {
  app.quit()
} else {
  app.on('second-instance', () => createMainWindow())
}

app.whenReady().then(async () => {
  if (!DEV) {
    const port = await startStaticServer()
    APP_BASE = `http://127.0.0.1:${port}`
    console.log(`[workai] 生产模式静态服务：${APP_BASE}（仅回环地址）`)
  }
  // Local Bridge（M2-C，LOCAL-BRIDGE §五）：八通道 + 可信来源名单。
  // sender 校验只认我们自己的页面：dev URL / 生产自托管 origin / file://（历史兼容）。
  registerBridge(ipcMain, { allowedOrigins: [DEV ? DEV_URL : APP_BASE, 'file://'] })
  // Electron 全局快捷键（信息管理 §七）：与页面内 QuickCapture 同键位——
  // 桌面端 OS 级拦截后页面收不到 keydown，故由主进程唤起主窗并发 'capture:focus'。
  const hotkeyOk = globalShortcut.register('CommandOrControl+Shift+Space', () => {
    const win = createMainWindow()
    win.show()
    win.focus()
    win.webContents.send('capture:focus')
  })
  if (!hotkeyOk) {
    console.warn('[workai] 全局快捷键 Ctrl+Shift+Space 注册失败（可能被其它应用占用）')
  }
  createMainWindow()
  createPetWindow()
  createTray()
  if (SMOKE) {
    // 冒烟模式：6 秒后自动退出（CI / 验证用）
    setTimeout(() => app.exit(0), 6000)
  }
})

app.on('will-quit', () => {
  globalShortcut.unregisterAll()
})

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit()
})
