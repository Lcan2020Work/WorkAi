/**
 * 文件名索引扫描（LOCAL-BRIDGE §七）：全量走查 + 目录 mtime 游标增量（TD-33）。
 *
 * 纯模块——不依赖 Electron，`node:test` 直接单测（desktop/test/scan.test.cjs）。
 *
 * 增量口径（2026-12-13 销 TD-33）：
 * - 缓存按**相对目录**组织：Map<relDir, { m: 目录 mtimeMs, d: [子目录名], f: [文件条目] }>，
 *   只存相对路径——绝对路径不落缓存文件（隐私纪律与 file-roots 副本之外的收敛）；
 * - 新一轮扫描仍下钻**所有**子目录（每个目录 stat 一次比 mtime）。目录 mtime 只在
 *   目录条目（增/删/改名）变化时才变，因此文件集合（搜索主键 name）始终准确；
 * - mtime 未变的目录：复用缓存文件条目（不 readdir、不逐文件 stat），按缓存子目录下钻；
 * - mtime 变了：readdir + stat 重扫该目录，与缓存对比产出 changed（新增/元数据变化）
 *   与 removed（消失的文件 + 整棵被删子树的目录行/文件行）；
 * - **已知取舍**：纯内容修改不 bump 所在目录 mtime → 该文件 size/mtime 列可能滞后到
 *   目录下次条目变化。两列当前无消费方（全局搜索只用 name；界面展示走 fs:list 实时
 *   读盘），故可接受；未来「最近打开/占用统计」要用时需配 watcher 或按需全量。
 * - 截断（MAX_ENTRIES）/ 缓存缺失/损坏 / realpath 不符 → 回退全量（调用方决定）。
 */

const fs = require('node:fs')
const path = require('node:path')
const { EXCLUDE_DIRS, MAX_DEPTH, MAX_ENTRIES } = require('./pathguard.cjs')

const CACHE_VERSION = 1

const relJoin = (prefix, name) => (prefix ? `${prefix}/${name}` : name)

/** 目录 stat；失败返回 null（调用方按「不可达」处理，与全量扫描 readdir 跳过的语义一致）。 */
function dirStat(dir) {
  try {
    return fs.statSync(dir)
  } catch {
    return null
  }
}

function entryOf(relPath, name, isDir, stat) {
  return {
    rel_path: relPath,
    name,
    is_dir: isDir,
    size: stat && !isDir ? stat.size : null,
    mtime: stat ? stat.mtime.toISOString() : null,
  }
}

/** 逐目录让出事件循环，避免长扫描把主进程拖到无响应（与旧 scanRoot 同一条纪律）。 */
const yieldLoop = () => new Promise((resolve) => setImmediate(resolve))

/**
 * 全量走查：逐目录 readdir + 逐条 stat（M2-C 原算法，行为不变）。
 * 同时收集缓存（目录 mtime + 子目录名 + 文件条目），供本轮提交成功后落盘。
 *
 * @param {{realpath: string}} root 主进程白名单根（realpath 已解析）
 * @returns {Promise<{entries: object[], truncated: boolean, cache: Map<string, object>}>}
 */
async function walkFull(root) {
  const entries = []
  const cache = new Map()
  let truncated = false
  let visited = 0
  const queue = [{ dir: root.realpath, rel: '', depth: 0 }]
  while (queue.length && !truncated) {
    const { dir, rel, depth } = queue.shift()
    const st = dirStat(dir)
    const record = { m: st ? st.mtimeMs : null, d: [], f: [] }
    cache.set(rel, record)
    let dirents
    try {
      dirents = fs.readdirSync(dir, { withFileTypes: true })
    } catch {
      await yieldLoop() // 权限不足等：跳过该目录，不中断整次扫描
      continue
    }
    for (const dirent of dirents) {
      if (visited >= MAX_ENTRIES) {
        truncated = true
        break
      }
      if (dirent.isDirectory() && EXCLUDE_DIRS.has(dirent.name)) continue
      const full = path.join(dir, dirent.name)
      const stat = dirStat(full)
      const isDir = stat ? stat.isDirectory() : dirent.isDirectory()
      const entry = entryOf(relJoin(rel, dirent.name), dirent.name, isDir, stat)
      entries.push(entry)
      visited += 1
      if (isDir) {
        record.d.push(dirent.name)
        if (depth + 1 <= MAX_DEPTH) {
          queue.push({ dir: full, rel: entry.rel_path, depth: depth + 1 })
        }
      } else {
        record.f.push([entry.rel_path, entry.name, entry.size, entry.mtime])
      }
    }
    await yieldLoop()
  }
  return { entries, truncated, cache }
}

/** 收集被删子树的索引行：目录行自身 + 其下全部文件行 + 递归子目录。 */
function collectSubtree(cache, relDir, removed) {
  removed.push(relDir)
  const record = cache.get(relDir)
  if (!record) return
  for (const f of record.f) removed.push(f[0])
  for (const name of record.d) collectSubtree(cache, relJoin(relDir, name), removed)
}

/**
 * 增量走查（目录 mtime 游标）：以 cache 为基线，产出 changed（upsert）与 removed（删除）。
 *
 * @param {{realpath: string}} root
 * @param {Map<string, object>} cache 上一轮完整扫描的缓存（walkFull / walkIncremental 产出）
 * @returns {Promise<{entries: object[], removed: string[], truncated: boolean, cache: Map<string, object>}>}
 */
async function walkIncremental(root, cache) {
  const changed = new Map() // rel_path -> entry（同键覆盖：父目录扫到的目录行与子目录自报一致）
  const removed = []
  const nextCache = new Map()
  let truncated = false
  let visited = 0
  const queue = [{ dir: root.realpath, rel: '', depth: 0 }]
  while (queue.length && !truncated) {
    const { dir, rel, depth } = queue.shift()
    const st = dirStat(dir)
    const cached = cache.get(rel)
    if (!st) {
      // 目录不可达：其下条目在索引里不可见（与全量最终 diff 会删它们的语义一致）
      if (cached) collectSubtree(cache, rel, removed)
      continue
    }
    if (cached && cached.m === st.mtimeMs) {
      // 目录条目未变：复用缓存（不 readdir、不逐文件 stat），只按缓存的子目录下钻
      visited += cached.f.length + cached.d.length
      nextCache.set(rel, cached)
      for (const name of cached.d) {
        if (depth + 1 > MAX_DEPTH) continue
        queue.push({ dir: path.join(dir, name), rel: relJoin(rel, name), depth: depth + 1 })
      }
      if (visited >= MAX_ENTRIES) truncated = true
      continue
    }
    // ── 目录条目变化（或新目录）：重扫本目录 ──
    // 目录自身行（非根）：mtime 变了也要更新索引里的目录行
    if (rel) {
      changed.set(rel, entryOf(rel, path.basename(rel), true, st))
    }
    let dirents
    try {
      dirents = fs.readdirSync(dir, { withFileTypes: true })
    } catch {
      if (cached) collectSubtree(cache, rel, removed) // 不可读 = 子项不可见（同上）
      await yieldLoop()
      continue
    }
    const record = { m: st.mtimeMs, d: [], f: [] }
    nextCache.set(rel, record)
    const freshDirs = new Set()
    const freshFiles = new Set()
    const cachedFiles = new Map(cached ? cached.f.map((f) => [f[1], f]) : [])
    for (const dirent of dirents) {
      if (visited >= MAX_ENTRIES) {
        truncated = true
        break
      }
      if (dirent.isDirectory() && EXCLUDE_DIRS.has(dirent.name)) continue
      const full = path.join(dir, dirent.name)
      const stat = dirStat(full)
      const isDir = stat ? stat.isDirectory() : dirent.isDirectory()
      visited += 1
      const entry = entryOf(relJoin(rel, dirent.name), dirent.name, isDir, stat)
      if (isDir) {
        freshDirs.add(dirent.name)
        record.d.push(dirent.name)
        const subCached = cache.get(entry.rel_path)
        if (!subCached || subCached.m !== (stat ? stat.mtimeMs : null)) {
          changed.set(entry.rel_path, entry)
        }
        if (depth + 1 <= MAX_DEPTH) {
          queue.push({ dir: full, rel: entry.rel_path, depth: depth + 1 })
        }
      } else {
        freshFiles.add(dirent.name)
        record.f.push([entry.rel_path, entry.name, entry.size, entry.mtime])
        const prior = cachedFiles.get(dirent.name)
        if (!prior || prior[2] !== entry.size || prior[3] !== entry.mtime) {
          changed.set(entry.rel_path, entry)
        }
      }
    }
    if (truncated) break
    // ── 删除对比：缓存里有的、本轮没扫到的 ──
    if (cached) {
      for (const name of cached.d) {
        if (!freshDirs.has(name)) collectSubtree(cache, relJoin(rel, name), removed)
      }
      for (const f of cached.f) {
        if (!freshFiles.has(f[1])) removed.push(f[0])
      }
    }
    await yieldLoop()
  }
  return { entries: [...changed.values()], removed, truncated, cache: nextCache }
}

/**
 * 缓存序列化（紧凑数组，只含相对路径）：
 * `{ version, dirs: [[relDir, mtimeMs, [子目录名], [[relPath, name, size, mtime], …]], …] }`
 */
function encodeCache(cache) {
  const dirs = []
  for (const [rel, record] of cache) {
    dirs.push([rel, record.m, record.d, record.f])
  }
  return { version: CACHE_VERSION, dirs }
}

/**
 * 缓存反序列化；版本不符 / 结构损坏 → null（调用方回退全量）。
 * realpath 一致性由调用方用缓存外层字段校验（纯函数不碰磁盘）。
 */
function decodeCache(raw) {
  if (!raw || typeof raw !== 'object' || raw.version !== CACHE_VERSION) return null
  if (!Array.isArray(raw.dirs)) return null
  const cache = new Map()
  try {
    for (const item of raw.dirs) {
      if (!Array.isArray(item) || item.length !== 4) return null
      const [rel, m, d, f] = item
      if (typeof rel !== 'string' || !Array.isArray(d) || !Array.isArray(f)) return null
      const files = []
      for (const entry of f) {
        if (!Array.isArray(entry) || entry.length !== 4) return null
        files.push(entry)
      }
      cache.set(rel, { m: typeof m === 'number' ? m : null, d, f: files })
    }
  } catch {
    return null
  }
  return cache
}

module.exports = { walkFull, walkIncremental, encodeCache, decodeCache, CACHE_VERSION }