/**
 * 文件名索引扫描单测（TD-33：目录 mtime 游标增量，LOCAL-BRIDGE §七）。
 *
 * 跑法：`npm test --prefix desktop`（= node --test）。
 * 用例用真实临时目录构造——增量判定依赖真实目录 mtime，mock fs 等于不测。
 * Windows/NTFS 上目录 mtime 粒度足够细；每次改动前留 50ms 保证可区分（防同刻度假红）。
 */

const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')

const { walkFull, walkIncremental, encodeCache, decodeCache } = require('../lib/scan.cjs')

const wait = (ms = 50) => new Promise((resolve) => setTimeout(resolve, ms))

const rels = (entries) => entries.map((e) => e.rel_path).sort()

function makeTree() {
  const base = fs.mkdtempSync(path.join(os.tmpdir(), 'workai-scan-'))
  const root = path.join(base, 'workspace')
  fs.mkdirSync(root)
  fs.writeFileSync(path.join(root, 'a.txt'), 'a')
  fs.mkdirSync(path.join(root, 'src'))
  fs.writeFileSync(path.join(root, 'src', 'b.ts'), 'b')
  fs.mkdirSync(path.join(root, 'src', 'deep'))
  fs.writeFileSync(path.join(root, 'src', 'deep', 'c.md'), 'c')
  // 排除名单：不进索引（规则 8）
  fs.mkdirSync(path.join(root, 'node_modules'))
  fs.writeFileSync(path.join(root, 'node_modules', 'skip.js'), 'x')
  return { base, root, realpath: fs.realpathSync(root) }
}

function cleanup(base) {
  fs.rmSync(base, { recursive: true, force: true })
}

test('全量扫描：条目齐全、排除目录不进索引、缓存可编解码往返', async () => {
  const { base, realpath } = makeTree()
  try {
    const full = await walkFull({ realpath })
    assert.deepEqual(rels(full.entries), [
      'a.txt',
      'src',
      'src/b.ts',
      'src/deep',
      'src/deep/c.md',
    ])
    assert.equal(full.truncated, false)

    // 缓存往返（落盘格式 = JSON 字符串）
    const round = decodeCache(JSON.parse(JSON.stringify(encodeCache(full.cache))))
    assert.ok(round, '合法缓存必须能解码')
    assert.equal(round.size, full.cache.size)

    // 解码后的缓存必须能直接驱动增量（无变化 → 空 diff）
    const inc = await walkIncremental({ realpath }, round)
    assert.deepEqual(rels(inc.entries), [])
    assert.deepEqual(inc.removed, [])
    assert.equal(inc.truncated, false)
  } finally {
    cleanup(base)
  }
})

test('增量：新增文件与新增目录 → 只出变更行', async () => {
  const { base, root, realpath } = makeTree()
  try {
    const full = await walkFull({ realpath })
    await wait()
    fs.writeFileSync(path.join(root, 'src', 'new.ts'), 'n')
    fs.mkdirSync(path.join(root, 'docs'))
    fs.writeFileSync(path.join(root, 'docs', 'guide.md'), 'g')

    const inc = await walkIncremental({ realpath }, decodeCache(encodeCache(full.cache)))
    // 新文件 + 所在目录自身行（mtime 变化）+ 新目录行 + 新目录内文件
    assert.deepEqual(rels(inc.entries), ['docs', 'docs/guide.md', 'src', 'src/new.ts'])
    assert.deepEqual(inc.removed, [])
  } finally {
    cleanup(base)
  }
})

test('增量：删除文件与改名 → 旧路径 removed、新路径 changed', async () => {
  const { base, root, realpath } = makeTree()
  try {
    const full = await walkFull({ realpath })
    await wait()
    fs.rmSync(path.join(root, 'a.txt'))
    fs.renameSync(path.join(root, 'src', 'b.ts'), path.join(root, 'src', 'b2.ts'))

    const inc = await walkIncremental({ realpath }, decodeCache(encodeCache(full.cache)))
    assert.deepEqual(rels(inc.entries), ['src', 'src/b2.ts'])
    assert.deepEqual([...inc.removed].sort(), ['a.txt', 'src/b.ts'])
  } finally {
    cleanup(base)
  }
})

test('增量：删除整棵子树 → 目录行与全部文件行进 removed', async () => {
  const { base, root, realpath } = makeTree()
  try {
    const full = await walkFull({ realpath })
    await wait()
    fs.rmSync(path.join(root, 'src', 'deep'), { recursive: true })

    const inc = await walkIncremental({ realpath }, decodeCache(encodeCache(full.cache)))
    assert.deepEqual(rels(inc.entries), ['src']) // 父目录 mtime 变化 → 自身行刷新
    assert.deepEqual([...inc.removed].sort(), ['src/deep', 'src/deep/c.md'])
  } finally {
    cleanup(base)
  }
})

test('增量：纯内容修改不 bump 目录 mtime → 不出变更（已知取舍锁定）', async () => {
  const { base, root, realpath } = makeTree()
  try {
    const full = await walkFull({ realpath })
    await wait()
    // 原地覆盖内容：文件 mtime 变，但目录条目集合没变 → 目录 mtime 不变
    fs.writeFileSync(path.join(root, 'src', 'b.ts'), 'b-changed')

    const inc = await walkIncremental({ realpath }, decodeCache(encodeCache(full.cache)))
    assert.deepEqual(rels(inc.entries), [], '内容修改按设计不触发增量（size/mtime 列滞后，见模块注释）')
    assert.deepEqual(inc.removed, [])
  } finally {
    cleanup(base)
  }
})

test('缓存校验：版本不符 / 结构损坏 → decodeCache 返回 null（回退全量）', () => {
  assert.equal(decodeCache(null), null)
  assert.equal(decodeCache({ version: 999, dirs: [] }), null)
  assert.equal(decodeCache({ version: 1, dirs: 'bad' }), null)
  assert.equal(decodeCache({ version: 1, dirs: [['x', 1, [], [[1]]]] }), null)
  const ok = decodeCache({ version: 1, dirs: [['', 1, ['src'], [['src/a.ts', 'a.ts', 3, null]]]] })
  assert.ok(ok && ok.get('').f.length === 1)
})