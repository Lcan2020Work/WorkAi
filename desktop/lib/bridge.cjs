/**
 * Local Bridge（M2-C，LOCAL-BRIDGE §三/§五）：九通道 IPC 注册。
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
 * TD-33 起为**目录 mtime 游标增量**（算法在 lib/scan.cjs 纯模块）：有缓存且未截断时
 * 只回传变更行（mode=incremental）与删除清单（removed）；渲染进程分页拉取 →
 * 每页提交 `POST /files/index` → 全部成功后才调 fs:scan-commit 把本轮缓存落盘。
 * **未提交不入缓存**：中途失败/取消时旧缓存保持不动，下一轮重算增量，最坏多扫一轮。
 */

const fs = require('node:fs')
const path = require('node:path')
const crypto = require('node:crypto')
const { app, dialog, shell, BrowserWindow } = require('electron')
const { guardPath } = require('./pathguard.cjs')
const { walkFull, walkIncremental, encodeCache, decodeCache } = require('./scan.cjs')

const ROOTS_FILENAME = 'file-roots.json'
const SCAN_CACHE_DIRNAME = 'scan-cache'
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

/** 扫描状态：rootId → { entries, removed, truncated, mode, cache }（内存缓存，commit/remove 时清理） */
let scans = new Map()

const scanCacheDir = () => path.join(app.getPath('userData'), SCAN_CACHE_DIRNAME)
const scanCacheFile = (rootId) => path.join(scanCacheDir(), `${rootId}.json`)

/**
 * 读根的上轮扫描缓存；首次运行 / 文件损坏 / 版本不符 / realpath 不符（根改名或
 * 换目录重登记）→ null，调用方回退全量。缓存只含相对路径，绝对路径在外层校验。
 */
function loadScanCache(root) {
  try {
    const raw = JSON.parse(fs.readFileSync(scanCacheFile(root.id), 'utf8'))
    if (!raw || raw.realpath !== root.realpath) return null
    return decodeCache(raw)
  } catch {
    return null
  }
}

/** 把本轮缓存写盘（fs:scan-commit 调用；提交成功前不落盘）。 */
function saveScanCache(root, cacheMap) {
  fs.mkdirSync(scanCacheDir(), { recursive: true })
  const payload = { ...encodeCache(cacheMap), realpath: root.realpath, saved_at: new Date().toISOString() }
  fs.writeFileSync(scanCacheFile(root.id), JSON.stringify(payload), 'utf8')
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
    try {
      fs.rmSync(scanCacheFile(id), { force: true }) // 派生缓存随根移除，清理失败不阻塞
    } catch {
      /* best-effort */
    }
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
      // cursor=0 开新一轮：有缓存走增量（只回传变更 + 删除清单），否则全量
      const cache = loadScanCache(root)
      if (cache) {
        const inc = await walkIncremental(root, cache)
        state = {
          entries: inc.entries,
          // 截断时不做删除（与既有语义一致：未扫到的行不能被当成已删除）
          removed: inc.truncated ? [] : inc.removed,
          truncated: inc.truncated,
          mode: 'incremental',
          cache: inc.cache,
        }
      } else {
        const full = await walkFull(root)
        state = { entries: full.entries, removed: [], truncated: full.truncated, mode: 'full', cache: full.cache }
      }
      scans.set(rootId, state)
    }
    const slice = state.entries.slice(cursor, cursor + limit)
    // removed 与 entries 同窗口分页（同游标共进，前端每页原样转发）
    const removedSlice = state.removed.slice(cursor, cursor + limit)
    const totalItems = Math.max(state.entries.length, state.removed.length)
    const nextCursor = cursor + limit < totalItems ? cursor + limit : null
    return {
      ok: true,
      mode: state.mode,
      entries: slice,
      removed: removedSlice,
      nextCursor,
      total: state.entries.length,
      truncated: state.truncated,
    }
  })

  // 提交确认（TD-33）：渲染进程把所有页提交成功后调用，才把本轮缓存落盘。
  // 中途失败/取消不调 → 旧缓存保持不动，下轮重算增量（最坏多扫一轮，不会漏行）。
  ipcMain.handle('fs:scan-commit', (event, payload) => {
    if (!trusted(event)) return denied()
    const rootId = payload && payload.rootId
    const state = scans.get(rootId)
    if (!state) return { ok: true } // 幂等：无进行中扫描
    if (state.truncated) {
      scans.delete(rootId)
      return { ok: false, code: 'SCAN_TRUNCATED', message: '扫描被截断，缓存不推进' }
    }
    const root = loadRoots().find((item) => item.id === rootId)
    if (!root) {
      scans.delete(rootId)
      return { ok: false, code: 'ROOT_NOT_FOUND', message: '根不存在' }
    }
    try {
      saveScanCache(root, state.cache)
    } catch (err) {
      return { ok: false, code: 'CACHE_WRITE_FAILED', message: String((err && err.message) || err) }
    }
    scans.delete(rootId) // 页已取完，释放本轮内存
    return { ok: true }
  })
}

module.exports = { registerBridge }