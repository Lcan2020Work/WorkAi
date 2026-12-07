/**
 * Local Bridge（M2-C，LOCAL-BRIDGE §三/§五）：八通道 IPC 注册。
 *
 * 三条纪律：
 * 1. **通道名单固定**：逐条 `ipcMain.handle` 声明，不接受「通道名 + 参数」的泛化转发
 *    （杜绝把 ipcRenderer.invoke 变成任意通道代理）；
 * 2. **sender 校验**：只有我们自己的页面（dev URL / 生产自托管 origin / file://）
 *    能调桥——`event.senderFrame.url` 前缀匹配；
 * 3. **白名单真源在本进程**（D-14/D-15）：`file-roots.json` 持久化在 userData，
 *    路径只经系统对话框产生；后端 `file_roots` 表是副本，由渲染进程在
 *    roots:add / roots:remove 成功后两段写同步（失败回滚本副本）。
 *
 * 文件扫描（fs:scan）逐目录让出事件循环，避免长扫描把主进程拖到无响应；
 * 结果缓存在内存，渲染进程分页拉取 → 批量提交 `POST /files/index`。
 */

const fs = require('node:fs')
const path = require('node:path')
const crypto = require('node:crypto')
const { app, dialog, shell, BrowserWindow } = require('electron')
const { guardPath, EXCLUDE_DIRS, MAX_DEPTH, MAX_ENTRIES } = require('./pathguard.cjs')

const ROOTS_FILENAME = 'file-roots.json'
const DEFAULT_PAGE = 500

function rootsFile() {
  return path.join(app.getPath('userData'), ROOTS_FILENAME)
}

function loadRoots() {
  try {
    const parsed = JSON.parse(fs.readFileSync(rootsFile(), 'utf8'))
    return Array.isArray(parsed) ? parsed : []
  } catch {
    return [] // 首次运行 / 文件损坏：空白名单，不是崩溃点
  }
}

function saveRoots(roots) {
  fs.writeFileSync(rootsFile(), JSON.stringify(roots, null, 2), 'utf8')
}

const denied = () => ({
  ok: false,
  code: 'SENDER_DENIED',
  message: '调用来源不受信任（仅限本应用页面）',
})

/** 扫描状态：rootId → { entries, truncated }（内存缓存，roots:remove 时清理） */
let scans = new Map()

/** 逐目录让出事件循环的广度扫描；排除名单 / 深度 8 / 上限 5 万条（§六 规则 8）。 */
async function scanRoot(root) {
  const entries = []
  let truncated = false
  const queue = [{ dir: root.realpath, depth: 0 }]
  while (queue.length && !truncated) {
    const { dir, depth } = queue.shift()
    let dirents
    try {
      dirents = fs.readdirSync(dir, { withFileTypes: true })
    } catch {
      continue // 权限不足等：跳过该目录，不中断整次扫描
    }
    for (const dirent of dirents) {
      if (entries.length >= MAX_ENTRIES) {
        truncated = true
        break
      }
      if (dirent.isDirectory() && EXCLUDE_DIRS.has(dirent.name)) continue
      const full = path.join(dir, dirent.name)
      let stat = null
      try {
        stat = fs.statSync(full)
      } catch {
        /* 悬挂链接等：只登记条目，元数据置空 */
      }
      entries.push({
        rel_path: path.relative(root.realpath, full).split(path.sep).join('/'),
        name: dirent.name,
        is_dir: stat ? stat.isDirectory() : dirent.isDirectory(),
        size: stat && !stat.isDirectory() ? stat.size : null,
        mtime: stat ? stat.mtime.toISOString() : null,
      })
      if (dirent.isDirectory() && depth + 1 <= MAX_DEPTH) {
        queue.push({ dir: full, depth: depth + 1 })
      }
    }
    await new Promise((resolve) => setImmediate(resolve))
  }
  return { entries, truncated }
}

/**
 * 注册八通道 + 全局快捷键。
 * @param {import('electron').IpcMain} ipcMain
 * @param {{ allowedOrigins: string[] }} options 可信页面前缀（dev URL / 自托管 origin / file://）
 */
function registerBridge(ipcMain, options) {
  const allowedOrigins = (options.allowedOrigins || []).filter(Boolean)
  scans = new Map()

  const trusted = (event) => {
    try {
      const url = event.senderFrame ? event.senderFrame.url : event.sender.getURL()
      return allowedOrigins.some((prefix) => url.startsWith(prefix))
    } catch {
      return false
    }
  }

  ipcMain.handle('bridge:ping', (event) => {
    if (!trusted(event)) return denied()
    return { ok: true, version: app.getVersion(), platform: process.platform }
  })

  ipcMain.handle('roots:list', (event) => {
    if (!trusted(event)) return denied()
    const roots = loadRoots().map((root) => ({
      ...root,
      stale: !fs.existsSync(root.realpath),
    }))
    return { ok: true, roots }
  })

  ipcMain.handle('roots:add', async (event) => {
    if (!trusted(event)) return denied()
    // D-14：路径只能由系统对话框产生，渲染进程无法在此提交任意字符串
    const win = BrowserWindow.fromWebContents(event.sender) || undefined
    const result = await dialog.showOpenDialog(win, {
      title: '登记工作目录（加入文件管理白名单）',
      buttonLabel: '登记',
      properties: ['openDirectory'],
    })
    if (result.canceled || !result.filePaths.length) return { ok: true, canceled: true }
    const picked = result.filePaths[0]
    let realpath
    try {
      realpath = fs.realpathSync(picked)
    } catch {
      return { ok: false, code: 'PATH_NOT_FOUND', message: '所选目录不可访问' }
    }
    const roots = loadRoots()
    const existing = roots.find((item) => item.path === picked || item.realpath === realpath)
    if (existing) return { ok: true, root: { ...existing, stale: false }, existing: true }
    const root = {
      id: crypto.randomUUID(),
      label: path.basename(realpath) || realpath,
      path: picked,
      realpath,
      added_at: new Date().toISOString(),
    }
    roots.push(root)
    saveRoots(roots)
    return { ok: true, root, existing: false }
  })

  ipcMain.handle('roots:remove', (event, payload) => {
    if (!trusted(event)) return denied()
    const id = payload && payload.id
    if (!id) return { ok: false, code: 'PATH_INVALID', message: '缺少根 id' }
    const roots = loadRoots()
    const next = roots.filter((item) => item.id !== id)
    if (next.length === roots.length) {
      return { ok: false, code: 'ROOT_NOT_FOUND', message: '根不存在' }
    }
    saveRoots(next)
    scans.delete(id)
    return { ok: true }
  })

  ipcMain.handle('fs:list', (event, payload) => {
    if (!trusted(event)) return denied()
    const limit = Math.min(Math.max(Number(payload && payload.limit) || DEFAULT_PAGE, 1), 1000)
    const guard = guardPath(payload && payload.path, loadRoots())
    if (!guard.ok) return guard
    let dirents
    try {
      dirents = fs.readdirSync(guard.realpath, { withFileTypes: true })
    } catch {
      return { ok: false, code: 'PATH_NOT_FOUND', message: '目录不可读' }
    }
    const entries = dirents.slice(0, limit).map((dirent) => {
      const full = path.join(guard.realpath, dirent.name)
      let stat = null
      try {
        stat = fs.statSync(full)
      } catch {
        /* 悬挂链接：isDir 退回 dirent 判断 */
      }
      return {
        name: dirent.name,
        path: full,
        isDir: stat ? stat.isDirectory() : dirent.isDirectory(),
        size: stat && !stat.isDirectory() ? stat.size : null,
        mtime: stat ? stat.mtime.toISOString() : null,
      }
    })
    entries.sort((a, b) =>
      a.isDir === b.isDir ? a.name.localeCompare(b.name, 'zh') : a.isDir ? -1 : 1,
    )
    return { ok: true, entries, truncated: dirents.length > limit }
  })

  ipcMain.handle('fs:open-path', async (event, payload) => {
    if (!trusted(event)) return denied()
    const guard = guardPath(payload && payload.path, loadRoots())
    if (!guard.ok) return guard
    // shell.openPath 是官方 API：无 shell 拼接、无命令执行（§三 第④道闸）
    const error = await shell.openPath(guard.realpath)
    return error ? { ok: false, code: 'OPEN_FAILED', message: error } : { ok: true }
  })

  ipcMain.handle('fs:show-item', (event, payload) => {
    if (!trusted(event)) return denied()
    const guard = guardPath(payload && payload.path, loadRoots())
    if (!guard.ok) return guard
    shell.showItemInFolder(guard.realpath)
    return { ok: true }
  })

  ipcMain.handle('fs:scan', async (event, payload) => {
    if (!trusted(event)) return denied()
    const rootId = payload && payload.rootId
    const cursor = Math.max(Number(payload && payload.cursor) || 0, 0)
    const limit = Math.min(Math.max(Number(payload && payload.limit) || DEFAULT_PAGE, 1), 2000)
    const root = loadRoots().find((item) => item.id === rootId)
    if (!root) return { ok: false, code: 'ROOT_NOT_FOUND', message: '根不存在' }
    if (!fs.existsSync(root.realpath)) {
      return { ok: false, code: 'ROOT_STALE', message: '根目录已失效，请重新登记' }
    }
    let state = scans.get(rootId)
    if (!state || cursor === 0) {
      state = await scanRoot(root) // cursor=0 开新一轮（上一次的缓存直接覆盖）
      scans.set(rootId, state)
    }
    const slice = state.entries.slice(cursor, cursor + limit)
    const nextCursor = cursor + slice.length < state.entries.length ? cursor + slice.length : null
    return {
      ok: true,
      entries: slice,
      nextCursor,
      total: state.entries.length,
      truncated: state.truncated,
    }
  })
}

module.exports = { registerBridge }