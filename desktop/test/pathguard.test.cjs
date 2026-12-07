/**
 * PathGuard 单测（LOCAL-BRIDGE §六 尾注：穿越 / 符号链接 / UNC 各一条，node:test 零依赖）。
 *
 * 跑法：`npm test --prefix desktop`（= node --test）。
 * 用例用真实临时目录构造——这是执行层防线，mock 掉 fs 等于不测。
 */

const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')

const { guardPath } = require('../lib/pathguard.cjs')

function makeFixture() {
  const base = fs.mkdtempSync(path.join(os.tmpdir(), 'workai-guard-'))
  const root = path.join(base, 'workspace')
  fs.mkdirSync(root)
  const inside = path.join(root, 'notes.txt')
  fs.writeFileSync(inside, 'inside')
  const outsideDir = path.join(base, 'outside')
  fs.mkdirSync(outsideDir)
  const secret = path.join(outsideDir, 'secret.txt')
  fs.writeFileSync(secret, 'secret')
  const roots = [{ id: 'root-1', label: 'workspace', realpath: fs.realpathSync(root) }]
  return { base, root, inside, outsideDir, secret, roots }
}

test('规则 4：`..` 穿越被拒（PATH_NOT_ALLOWED）', () => {
  const { root, secret, roots } = makeFixture()
  const attempt = path.join(root, '..', 'outside', 'secret.txt')
  const result = guardPath(attempt, roots)
  assert.equal(result.ok, false)
  assert.equal(result.code, 'PATH_NOT_ALLOWED')
  // 直接传入根外真实路径同样被拒
  assert.equal(guardPath(secret, roots).code, 'PATH_NOT_ALLOWED')
})

test('规则 3：符号链接逃逸被拒（realpath 解析后比对）', () => {
  const { root, outsideDir, roots } = makeFixture()
  const link = path.join(root, 'escape')
  try {
    fs.symlinkSync(outsideDir, link, 'junction')
  } catch (err) {
    // 无 junction 权限的环境不静默跳过——符号链接用例是 §六 的必测项
    throw new Error(`无法创建目录联接（junction）：${err.message}`)
  }
  const viaLink = path.join(link, 'secret.txt')
  const result = guardPath(viaLink, roots)
  assert.equal(result.ok, false, '经链接访问根外文件必须被拒')
  assert.equal(result.code, 'PATH_NOT_ALLOWED')
  // 对照：链接指向根内目录时放行（规则不是无条件拒绝链接）
  const aliasRoot = path.join(root, 'alias-root')
  fs.symlinkSync(root, aliasRoot, 'junction')
  assert.equal(guardPath(path.join(aliasRoot, 'notes.txt'), roots).ok, true)
})

test('规则 2：UNC 与设备路径被拒（PATH_DEVICE）', () => {
  const { roots } = makeFixture()
  assert.equal(guardPath('\\\\server\\share\\x.txt', roots).code, 'PATH_DEVICE')
  assert.equal(guardPath('//server/share/x.txt', roots).code, 'PATH_DEVICE')
  assert.equal(guardPath('\\\\?\\C:\\Windows', roots).code, 'PATH_DEVICE')
})

test('规则 1：相对路径 / 空串 / NUL 被拒（PATH_INVALID）', () => {
  const { roots } = makeFixture()
  assert.equal(guardPath('relative\\x.txt', roots).code, 'PATH_INVALID')
  assert.equal(guardPath('', roots).code, 'PATH_INVALID')
  assert.equal(guardPath('C:\\a\u0000b', roots).code, 'PATH_INVALID')
})

test('规则 4：根内路径放行（含根自身）', () => {
  const { root, inside, roots } = makeFixture()
  assert.equal(guardPath(inside, roots).ok, true)
  assert.equal(guardPath(root, roots).ok, true)
})

test('规则 7：根被删除后提示 ROOT_STALE', () => {
  const { base } = makeFixture()
  const staleRoots = [{ id: 'root-x', realpath: path.join(base, 'gone') }]
  const target = path.join(base, 'outside', 'secret.txt')
  assert.equal(guardPath(target, staleRoots).code, 'ROOT_STALE')
})