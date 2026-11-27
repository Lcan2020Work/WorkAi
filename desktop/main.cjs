/**
 * WorkAi 桌面壳：主窗口 + 桌面精灵（透明置顶可拖拽）+ 系统托盘。
 * 开发：先 `npm run dev`（frontend），再 `npm run start:dev`（desktop）。
 * 生产：先 `npm run build`（frontend），再 `npm start`（desktop）。
 */
const path = require('node:path')
const { app, BrowserWindow, Tray, Menu, ipcMain, screen } = require('electron')

const DEV = process.argv.includes('--dev') || process.env.WORKAI_DEV === '1'
const SMOKE = process.env.WORKAI_SMOKE === '1'
const DEV_URL = process.env.WORKAI_DEV_URL || 'http://localhost:5173'
const DIST = path.resolve(__dirname, '../frontend/dist')
const ICON = path.resolve(__dirname, '../frontend/public/icons/icon-192.png')
const PRELOAD = path.join(__dirname, 'preload.cjs')

let mainWin = null
let petWin = null
let tray = null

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
    mainWin.loadFile(path.join(DIST, 'index.html'))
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
    petWin.loadFile(path.join(DIST, 'pet.html'))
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

app.whenReady().then(() => {
  createMainWindow()
  createPetWindow()
  createTray()
  if (SMOKE) {
    // 冒烟模式：6 秒后自动退出（CI / 验证用）
    setTimeout(() => app.exit(0), 6000)
  }
})

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit()
})
