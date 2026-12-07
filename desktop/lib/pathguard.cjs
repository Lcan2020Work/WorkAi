/**
 * PathGuard（LOCAL-BRIDGE §六）：文件桥的执行层防线。
 *
 * 纯函数模块——不依赖 Electron，`node:test` 可直接单测（desktop/test/）。
 * 规则编号与文档一一对应；审计是记录层，不能替代这里（§六尾注：
 * 「PathGuard 是执行层防线；审计是记录层，二者不可互相替代」）。
 */

const fs = require('node:fs')
const path = require('node:path')

// 规则 8：扫描默认排除目录与深度/总量上限（截断不报错）
const EXCLUDE_DIRS = new Set([
  '.git',
  'node_modules',
  '__pycache__',
  '.venv',
  'dist',
  'build',
  '.next',
  '.cache',
])
const MAX_DEPTH = 8
const MAX_ENTRIES = 50000

const fail = (code, message) => ({ ok: false, code, message })

/** 规则 2：UNC（\\\\server\\share）、设备路径（\\\\.\\ / \\\\?\\）、双斜杠协议头。 */
function isDevicePath(target) {
  return /^[\\/]{2}/.test(target)
}

/** 规则 4/5：realpath 落在根内；Windows 大小写不敏感（比对前统一 toLowerCase）。 */
function insideRoot(rootReal, targetReal) {
  const fold = (value) => (process.platform === 'win32' ? value.toLowerCase() : value)
  const root = fold(rootReal)
  const real = fold(targetReal)
  if (real === root) return true
  const rel = path.relative(root, real)
  return Boolean(rel) && !rel.startsWith('..') && !path.isAbsolute(rel)
}

/**
 * 主校验：返回 `{ok:true, realpath, root}` 或 `{ok:false, code, message}`。
 *
 * @param {string} target 渲染进程传入的路径（只当字符串用，不拼命令）
 * @param {Array<{id:string, label?:string, realpath:string}>} roots 主进程白名单副本
 */
function guardPath(target, roots) {
  // 规则 1：必须绝对路径；空串 / NUL 直接拒
  if (typeof target !== 'string' || !target.trim() || target.includes('\0')) {
    return fail('PATH_INVALID', '路径为空或含非法字符')
  }
  if (!path.isAbsolute(target)) return fail('PATH_INVALID', '必须是绝对路径')
  // 规则 2：UNC / 设备路径
  if (isDevicePath(target)) return fail('PATH_DEVICE', '不允许 UNC 或设备路径')
  // 规则 3：先 realpath 解析符号链接/联接点，再比对（防止链接逃逸）
  let real
  try {
    real = fs.realpathSync(target)
  } catch {
    return fail('PATH_NOT_FOUND', '目标不存在')
  }
  // 规则 4/5/6：命中任一 active 根
  let stale = false
  for (const root of roots || []) {
    if (!root || !root.realpath) continue
    if (!fs.existsSync(root.realpath)) {
      stale = true // 规则 7：根被删除/改名（realpath 不可达）
      continue
    }
    if (insideRoot(root.realpath, real)) {
      return { ok: true, realpath: real, root }
    }
  }
  if (stale) return fail('ROOT_STALE', '已登记的根目录失效，请重新登记')
  return fail('PATH_NOT_ALLOWED', '路径不在已授权目录内')
}

module.exports = { guardPath, EXCLUDE_DIRS, MAX_DEPTH, MAX_ENTRIES }