/**
 * TD-36 标签三域并轨 + TD-45「副本缺失」badge 浏览器走查。
 *
 * 覆盖：
 * - 资料域：新建资料填「逗号分隔多标签」→ POST body 为去空格/去重后的数组 → 列表多 chip；
 * - 经验域：资料「存为素材」→ 列表多 chip → 点编辑断言 tagsToInput 回填 → 改标签保存 → 列表刷新；
 * - 知识库域：新建文档填标签 → 保存 → 刷新后重新选中断言 tagsToInput 回填；
 * - 文件域：注入 mock window.workai（本机有根、后端无副本）→ 断言「副本缺失」badge 与扫描按钮文案。
 *
 * 前置：后端 8000（单机模式）+ 前端 5173（vite dev，/api 代理到 8000）。
 * 运行：cd frontend && node scripts/verify-td36-td45.mjs（VERIFY_BASE 可覆盖默认 http://localhost:5173）。
 * 脚本末尾会通过 UI 删除全部测试数据。
 */
import puppeteer from 'puppeteer-core'

const BASE = process.env.VERIFY_BASE || 'http://localhost:5173'
const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const SHOT_DIR = 'scripts/.verify-shots'

const TITLE = 'TD36 验证-多标签资料'
const DOC_TITLE = 'TD36 验证-多标签文档'
const TAGS_INPUT = '工作, 效率, 学习, 工作' // 含重复与空格：验证服务端口径 trim + 去重保序
const TAGS_EXPECT = ['工作', '效率', '学习']

const results = []
function check(id, ok, detail = '') {
  results.push({ id, ok })
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${id}  ${detail}`)
}

const browser = await puppeteer.launch({
  executablePath: CHROME,
  headless: true,
  args: ['--no-sandbox', '--disable-gpu', '--force-device-scale-factor=1'],
})
const page = await browser.newPage()
await page.setViewport({ width: 1440, height: 1000 })
page.on('dialog', (d) => d.accept())
page.on('console', (m) => {
  if (m.type() === 'error') console.log('[console.error]', m.text())
})

const apiLog = []
const materialPosts = []
page.on('response', (resp) => {
  const url = resp.url()
  if (url.includes('/api/v1/')) {
    apiLog.push({
      method: resp.request().method(),
      path: url.replace(/^https?:\/\/[^/]+/, '').split('?')[0],
      status: resp.status(),
    })
  }
})
page.on('request', (req) => {
  if (req.method() === 'POST' && req.url().includes('/api/v1/materials')) {
    try {
      materialPosts.push(JSON.parse(req.postData() ?? '{}'))
    } catch {
      materialPosts.push(null)
    }
  }
})

/** 关掉开机自检 HUD（截图用：点「点击跳过」并等遮罩消失）。 */
async function dismissHud(target = page) {
  await target
    .evaluate(() => {
      const btn = [...document.querySelectorAll('button, div, span, a')].find(
        (n) => n.textContent?.trim() === '点击跳过',
      )
      btn?.click()
    })
    .catch(() => {})
  await target
    .waitForFunction(() => !document.body.innerText.includes('点击跳过'), { timeout: 8000 })
    .catch(() => {})
}

/** 页面内工具：native setter 填 v-model 输入框/文本域。 */
async function setInput(selector, value) {
  await page.evaluate(
    (sel, val) => {
      const el = document.querySelector(sel)
      if (!el) throw new Error(`未找到 ${sel}`)
      const proto =
        el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype
      Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, val)
      el.dispatchEvent(new Event('input', { bubbles: true }))
    },
    selector,
    value,
  )
}

/** 在包含 title 的行内点按钮（按文本精确匹配）。 */
async function clickRowButton(title, label) {
  await page.evaluate(
    (t, l) => {
      const row = [...document.querySelectorAll('.outcome-row')].find((r) => r.innerText.includes(t))
      if (!row) throw new Error(`未找到行「${t}」`)
      const btn = [...row.querySelectorAll('button')].find((b) => b.textContent.trim() === l)
      if (!btn) throw new Error(`行「${t}」内未找到按钮「${l}」`)
      btn.click()
    },
    title,
    label,
  )
}

/** 取行内标签 chip 文本。 */
async function rowChips(title) {
  return page.evaluate((t) => {
    const row = [...document.querySelectorAll('.outcome-row')].find((r) => r.innerText.includes(t))
    if (!row) return null
    return [...row.querySelectorAll('.chip.due-chip')].map((c) => c.textContent.trim())
  }, title)
}

try {
  // ── 预清理：删除上轮异常退出可能残留的同名测试数据 ─────────────────────
  await page.goto(`${BASE}/materials`, { waitUntil: 'networkidle2', timeout: 90000 })
  const preCleaned = await page.evaluate(
    async (title, docTitle) => {
      const headers = { 'Content-Type': 'application/json' }
      const targets = [
        { list: '/api/v1/materials?size=100', del: (id) => `/api/v1/materials/${id}` },
        { list: '/api/v1/experience?size=100', del: (id) => `/api/v1/experience/${id}` },
      ]
      let removed = 0
      for (const t of targets) {
        const res = await fetch(t.list)
        const body = await res.json()
        for (const row of body.data ?? []) {
          if (row.title === title) {
            await fetch(t.del(row.id), { method: 'DELETE', headers })
            removed += 1
          }
        }
      }
      const tree = await (await fetch('/api/v1/kb/tree')).json()
      for (const meta of tree.data ?? []) {
        if (meta.title === docTitle) {
          await fetch(`/api/v1/kb/${meta.id}`, { method: 'DELETE', headers })
          removed += 1
        }
      }
      return removed
    },
    TITLE,
    DOC_TITLE,
  )
  if (preCleaned) console.log(`[pre-clean] 清理残留测试数据 ${preCleaned} 条`)

  // ── 资料域：新建 + 多 chip ──────────────────────────────────────────────
  await page.goto(`${BASE}/materials`, { waitUntil: 'networkidle2', timeout: 90000 })
  await dismissHud()
  await page.waitForFunction(
    () => [...document.querySelectorAll('button')].some((b) => b.textContent.trim() === '新建资料'),
    { timeout: 30000 },
  )
  await page.evaluate(() => {
    ;[...document.querySelectorAll('button')].find((b) => b.textContent.trim() === '新建资料').click()
  })
  await page.waitForSelector('#material-title', { timeout: 10000 })
  await setInput('#material-title', TITLE)
  await setInput('#material-url', 'https://example.com/td36')
  await setInput('#material-tags', TAGS_INPUT)
  await page.evaluate(() => {
    document.querySelector('#material-url').closest('form').querySelector('button[type="submit"]').click()
  })
  await page.waitForFunction(() => document.body.innerText.includes('已入库'), { timeout: 20000 })
  await page.waitForFunction(
    (t) => [...document.querySelectorAll('.outcome-row')].some((r) => r.innerText.includes(t)),
    { timeout: 20000 },
    TITLE,
  )
  const mPost = materialPosts.at(-1)
  // 前端 helper 只做 split/trim/去空（清洗唯一实现在服务端 clean_tag_names），
  // 故 POST 里保留重复项是预期契约；去重保序由服务端落库时完成（见 M2）。
  check(
    'M1 POST /materials body.tags 为数组（split + trim，不去重）',
    Boolean(mPost) &&
      Array.isArray(mPost.tags) &&
      mPost.tags.join(',') === `${TAGS_EXPECT.join(',')},工作`,
    `tags=${JSON.stringify(mPost?.tags)}`,
  )
  const mChips = await rowChips(TITLE)
  check(
    'M2 资料列表多 chip：服务端去重保序后 3 个标签各占一 chip',
    Array.isArray(mChips) && mChips.length === 3 && TAGS_EXPECT.every((t) => mChips.includes(t)),
    JSON.stringify(mChips),
  )
  await page.screenshot({ path: `${SHOT_DIR}/td36-1-materials-chips.png`, fullPage: true })

  // ── 经验域：转存 → 多 chip → 编辑回填 → 改标签保存 ─────────────────────
  await clickRowButton(TITLE, '存为素材')
  await page.waitForFunction(() => document.body.innerText.includes('已存为经验素材'), {
    timeout: 20000,
  })
  await page.goto(`${BASE}/experience`, { waitUntil: 'networkidle2', timeout: 90000 })
  await dismissHud()
  await page.waitForFunction(
    (t) => [...document.querySelectorAll('.outcome-row')].some((r) => r.innerText.includes(t)),
    { timeout: 30000 },
    TITLE,
  )
  const eChips = await rowChips(TITLE)
  check(
    'E1 转存素材列表多 chip（3 个）',
    Array.isArray(eChips) && eChips.length === 3 && TAGS_EXPECT.every((t) => eChips.includes(t)),
    JSON.stringify(eChips),
  )
  await clickRowButton(TITLE, '编辑')
  await page.waitForFunction(
    () => document.querySelector('#exp-tags')?.value === '工作, 效率, 学习',
    { timeout: 15000 },
  )
  check('E2 编辑回填：tagsToInput 合并为 "工作, 效率, 学习"', true)
  await setInput('#exp-tags', '工作, 效率, 学习, 追加')
  await page.evaluate(() => {
    document.querySelector('#exp-tags').closest('form').querySelector('button[type="submit"]').click()
  })
  await page.waitForFunction(() => document.body.innerText.includes('已保存（标题 / 正文 / 标签变更）'), {
    timeout: 20000,
  })
  await page.waitForFunction(
    (t) => {
      const row = [...document.querySelectorAll('.outcome-row')].find((r) => r.innerText.includes(t))
      if (!row) return false
      const chips = [...row.querySelectorAll('.chip.due-chip')].map((c) => c.textContent.trim())
      return chips.length === 4 && chips.includes('追加')
    },
    { timeout: 20000 },
    TITLE,
  )
  check('E3 修改标签保存后列表 4 chip（含追加）', true)
  check(
    'E4 PATCH 素材走 /experience/{id} 200',
    apiLog.some((r) => r.method === 'PATCH' && r.path.startsWith('/api/v1/experience/') && r.status === 200),
    JSON.stringify(apiLog.filter((r) => r.path.startsWith('/api/v1/experience')).slice(-3)),
  )
  await page.screenshot({ path: `${SHOT_DIR}/td36-2-experience-edit.png`, fullPage: true })

  // ── 知识库域：新建文档 → 保存 → 刷新后回填 ─────────────────────────────
  await page.goto(`${BASE}/kb`, { waitUntil: 'networkidle2', timeout: 90000 })
  await dismissHud()
  await page.waitForFunction(
    () => [...document.querySelectorAll('button')].some((b) => b.textContent.trim() === '+ 新建'),
    { timeout: 30000 },
  )
  await page.evaluate(() => {
    ;[...document.querySelectorAll('button')].find((b) => b.textContent.trim() === '+ 新建').click()
  })
  await page.waitForFunction(() => document.body.innerText.includes('已新建文档'), { timeout: 20000 })
  await page.waitForSelector('input[aria-label="标签"]', { timeout: 15000 })
  await setInput('input[aria-label="文档标题"]', DOC_TITLE)
  await setInput('input[aria-label="标签"]', '甲, 乙, 丙')
  await setInput('textarea[placeholder^="# 正文"]', 'TD36 验证正文：标签并轨后 document.tags 为字符串数组。')
  await page.evaluate(() => {
    ;[...document.querySelectorAll('button')].find((b) => b.textContent.trim() === '保存').click()
  })
  await page.waitForFunction(() => document.body.innerText.includes('已保存（每保存落一版快照）'), {
    timeout: 20000,
  })
  await page.reload({ waitUntil: 'networkidle2', timeout: 90000 })
  await dismissHud()
  await page.waitForFunction(
    (t) => [...document.querySelectorAll('.kb-node-title')].some((b) => b.textContent.includes(t)),
    { timeout: 30000 },
    DOC_TITLE,
  )
  await page.evaluate((t) => {
    ;[...document.querySelectorAll('.kb-node-title')].find((b) => b.textContent.includes(t)).click()
  }, DOC_TITLE)
  await page.waitForFunction(
    (expectedTitle) =>
      document.querySelector('input[aria-label="标签"]')?.value === '甲, 乙, 丙' &&
      document.querySelector('input[aria-label="文档标题"]')?.value === expectedTitle,
    { timeout: 20000 },
    DOC_TITLE,
  )
  check('K1 文档保存后刷新重开：标题与标签回填 "甲, 乙, 丙"', true)
  await page.screenshot({ path: `${SHOT_DIR}/td36-3-kb-tags-refill.png`, fullPage: true })

  // ── 文件域：mock 桥 → 副本缺失 badge ─────────────────────────────────
  const page2 = await browser.newPage()
  await page2.setViewport({ width: 1440, height: 1000 })
  await page2.evaluateOnNewDocument(() => {
    // 本机白名单有根，但后端副本没有该路径 → 命中「副本缺失」分支（TD-45）
    window.workai = {
      ping: async () => ({ ok: true, version: 'mock', platform: 'win32' }),
      roots: {
        list: async () => ({
          ok: true,
          roots: [
            {
              id: 'mock-root-td45',
              label: 'Mock 工作区（TD45 验证）',
              path: 'D:/MockWorkspaceTD45',
              realpath: 'D:/MockWorkspaceTD45',
              added_at: '2026-12-13T00:00:00Z',
            },
          ],
        }),
        add: async () => ({ ok: true, canceled: true }),
        remove: async () => ({ ok: true }),
      },
      fs: {
        list: async () => ({ ok: true, entries: [], truncated: false }),
        openPath: async () => ({ ok: true }),
        showItem: async () => ({ ok: true }),
        scan: async () => ({ ok: false, code: 'PATH_NOT_ALLOWED' }),
        scanCommit: async () => ({ ok: true }),
      },
      onCaptureHotkey: () => () => {},
    }
  })
  await page2.goto(`${BASE}/files`, { waitUntil: 'networkidle2', timeout: 90000 })
  await dismissHud(page2)
  await page2.waitForFunction(() => document.body.innerText.includes('Mock 工作区'), {
    timeout: 30000,
  })
  const fileRow = await page2.evaluate(() => {
    const row = [...document.querySelectorAll('.outcome-row')].find((r) =>
      r.innerText.includes('Mock 工作区'),
    )
    if (!row) return null
    const badges = [...row.querySelectorAll('.status-badge')].map((b) => b.textContent.trim())
    const missing = [...row.querySelectorAll('.status-badge')].find((b) =>
      b.textContent.includes('副本缺失'),
    )
    const scanBtn = [...row.querySelectorAll('button')].find((b) => b.textContent.trim() === '扫描')
    return {
      badges,
      hasMissing: Boolean(missing),
      badgeTitle: missing?.title ?? '',
      onlyCopy: row.innerText.includes('仅副本'),
      indexed: row.innerText.includes('索引'),
      scanDisabled: scanBtn?.disabled ?? null,
      scanTitle: scanBtn?.title ?? '',
    }
  })
  check('F1 本机有根、后端无副本 → 显示「副本缺失」badge', fileRow?.hasMissing === true, JSON.stringify(fileRow?.badges))
  check('F2 同行无「仅副本」chip、无「索引 N 条」chip', fileRow?.onlyCopy === false && fileRow?.indexed === false)
  check(
    'F3 扫描按钮置灰，title 指向「副本缺失」',
    fileRow?.scanDisabled === true && (fileRow?.scanTitle || '').includes('副本缺失'),
    fileRow?.scanTitle,
  )
  check(
    'F4 badge title 提示「移除后重新登记」',
    (fileRow?.badgeTitle || '').includes('重新登记'),
    fileRow?.badgeTitle,
  )
  await page2.screenshot({ path: `${SHOT_DIR}/td45-4-files-missing-badge.png`, fullPage: true })

  // ── 清理测试数据（全走 UI 删除）──────────────────────────────────────
  await page.bringToFront()
  await page.evaluate(() => {
    ;[...document.querySelectorAll('button')].find((b) => b.textContent.trim() === '删除')?.click()
  })
  await page.waitForFunction(() => document.body.innerText.includes('已删除文档'), { timeout: 20000 })
  check('C1 测试文档已删除', true)

  await page.goto(`${BASE}/experience`, { waitUntil: 'networkidle2', timeout: 90000 })
  await page.waitForFunction(
    (t) => [...document.querySelectorAll('.outcome-row')].some((r) => r.innerText.includes(t)),
    { timeout: 30000 },
    TITLE,
  )
  await clickRowButton(TITLE, '删除')
  await page.waitForFunction(
    (t) => ![...document.querySelectorAll('.outcome-row')].some((r) => r.innerText.includes(t)),
    { timeout: 20000 },
    TITLE,
  )
  check('C2 测试素材已删除', true)

  await page.goto(`${BASE}/materials`, { waitUntil: 'networkidle2', timeout: 90000 })
  await page.waitForFunction(
    (t) => [...document.querySelectorAll('.outcome-row')].some((r) => r.innerText.includes(t)),
    { timeout: 30000 },
    TITLE,
  )
  // infoCache.mirror 只做 upsert、不清服务端缺席行（删除靠 change 流落 deleted_at），
  // 故这里不断言行消失，改在数据层确认 DELETE 生效 + 服务端列表不再返回。
  const knownDeletes = apiLog.filter(
    (r) => r.method === 'DELETE' && r.path.startsWith('/api/v1/materials/'),
  ).length
  await clickRowButton(TITLE, '删除')
  let delOk = false
  for (let i = 0; i < 75 && !delOk; i += 1) {
    delOk =
      apiLog.filter((r) => r.method === 'DELETE' && r.path.startsWith('/api/v1/materials/')).length >
      knownDeletes
    if (!delOk) await new Promise((res) => setTimeout(res, 200))
  }
  check('C3 测试资料删除：DELETE /materials/{id} 200', delOk)
  const remaining = await page.evaluate(async (t) => {
    const body = await (await fetch('/api/v1/materials?size=100')).json()
    return (body.data ?? []).filter((r) => r.title === t).length
  }, TITLE)
  check('C4 服务端资料列表已无测试数据', remaining === 0, `remaining=${remaining}`)

  console.log('\n=== API 账本（末 15 条）===')
  for (const r of apiLog.slice(-15)) console.log(`${r.method} ${r.path} -> ${r.status}`)
} catch (err) {
  console.error('脚本异常：', err.message)
  results.push({ id: 'EXCEPTION', ok: false })
} finally {
  const failed = results.filter((r) => !r.ok)
  console.log(`\n=== 汇总：${results.length - failed.length}/${results.length} PASS ===`)
  await new Promise((res) => setTimeout(res, 300))
  await browser.close().catch(() => {})
  process.exit(failed.length ? 1 : 0)
}