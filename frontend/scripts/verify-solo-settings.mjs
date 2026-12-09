/**
 * 单机模式（AUTH_ENABLED=false）设置页走查：验证 can() 放行修复。
 * 断言：无登录会话下 AI Provider / 提醒时段 / 评分区正常渲染且可编辑、可保存、无 403。
 * 前置：后端 8012（临时库）+ 前端 5182（VITE_API_BASE_URL 直连 8012）。
 * 运行：node scripts/verify-solo-settings.mjs（VERIFY_BASE 可覆盖默认 http://localhost:5182）。
 */
import puppeteer from 'puppeteer-core'

const BASE = process.env.VERIFY_BASE || 'http://localhost:5182'
const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const SHOT_DIR = 'scripts/.verify-shots'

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

const apiLog = []
page.on('response', (resp) => {
  const url = resp.url()
  if (url.includes('/api/v1/')) {
    apiLog.push({
      method: resp.request().method(),
      path: url.replace(/^https?:\/\/[^/]+/, ''),
      status: resp.status(),
    })
  }
})
page.on('dialog', (d) => d.accept())
page.on('console', (m) => {
  if (m.type() === 'error') console.log('[console.error]', m.text())
})

try {
  // 1) 进入设置页（单机模式无登录守卫）
  await page.goto(`${BASE}/settings`, { waitUntil: 'networkidle2', timeout: 90000 })

  // 2) 单机无会话：localStorage 无 workai:auth:session
  const session = await page.evaluate(() => localStorage.getItem('workai:auth:session'))
  check('S1 无登录会话（单机形态）', session === null, `session=${session}`)

  // 3) AI Provider 卡渲染完成（基址/模型可见，非「加载中…」）
  await page.waitForFunction(
    () => {
      const h3 = [...document.querySelectorAll('h3')].find((h) =>
        h.textContent?.includes('AI Provider'),
      )
      if (!h3) return false
      const card = h3.parentElement?.parentElement
      return Boolean(card?.textContent?.includes('基址') && card?.textContent?.includes('模型'))
    },
    { timeout: 30000 },
  )
  check('S2 AI Provider 卡渲染（基址/模型可见，非加载中）', true)

  // 4) 提醒时段输入可编辑
  await page.waitForFunction(() => document.querySelector('#notify-overdue')?.value, {
    timeout: 30000,
  })
  const notifyState = await page.evaluate(() => {
    const a = document.querySelector('#notify-overdue')
    const b = document.querySelector('#notify-review')
    return { a: a?.value, b: b?.value, aDisabled: a?.disabled, bDisabled: b?.disabled }
  })
  check('S3 提醒时段卡显示时刻', Boolean(notifyState.a && notifyState.b), `${notifyState.a} / ${notifyState.b}`)
  check(
    'S4 提醒时段输入可编辑（disabled=false）',
    notifyState.aDisabled === false && notifyState.bDisabled === false,
  )

  // 5) 评分区可写：开关 Segmented 存在、权重输入可用、恢复默认按钮存在、无只读文案
  const rank = await page.evaluate(() => {
    const h = [...document.querySelectorAll('h3')].find((x) =>
      x.textContent?.includes('排名与评分'),
    )
    if (!h) return null
    const card = h.parentElement?.parentElement
    if (!card) return null
    const readonlyP = [...card.querySelectorAll('.settings-desc')].some((p) =>
      p.textContent?.includes('只读，调整需 settings:*'),
    )
    const weights = [...card.querySelectorAll('input[type="number"]')]
    const resetBtn = [...card.querySelectorAll('button')].some((b) =>
      b.textContent?.includes('恢复默认'),
    )
    const saveBtn = [...h.parentElement.querySelectorAll('button')].some((b) =>
      b.textContent?.includes('保存'),
    )
    return {
      readonlyP,
      hasSeg: Boolean(card.querySelector('.segmented')),
      saveBtn,
      weightCount: weights.length,
      weightsDisabled: weights.some((w) => w.disabled),
      resetBtn,
    }
  })
  check('S5 评分区写入口可见（开关 + 保存 + 恢复默认）', Boolean(rank?.hasSeg && rank?.saveBtn && rank?.resetBtn))
  check('S6 无「只读，调整需 settings:*」文案（canWriteSettings=true）', rank?.readonlyP === false)
  check('S7 四项权重输入可编辑', rank?.weightCount === 4 && rank?.weightsDisabled === false, `n=${rank?.weightCount}`)

  // 6) 编辑提醒时段 → 保存 → toast + PUT 200
  await page.evaluate(() => {
    const setVal = (id, v) => {
      const el = document.getElementById(id)
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set
      setter.call(el, v)
      el.dispatchEvent(new Event('input', { bubbles: true }))
    }
    setVal('notify-overdue', '10:05')
    setVal('notify-review', '19:45')
  })
  await page.evaluate(() => {
    const h = [...document.querySelectorAll('h3')].find((x) =>
      x.textContent?.includes('提醒时段'),
    )
    h.parentElement.querySelector('button').click()
  })
  await page.waitForFunction(() => document.body.innerText.includes('提醒时段已保存'), {
    timeout: 15000,
  })
  check('S8 提醒时段保存成功（toast）', true)

  // 7) 评分开关 → 停用 → 保存 → toast + PUT 200
  await page.evaluate(() => {
    const h = [...document.querySelectorAll('h3')].find((x) =>
      x.textContent?.includes('排名与评分'),
    )
    const card = h.parentElement.parentElement
    const btn = [...card.querySelectorAll('.segmented button')].find(
      (b) => b.textContent.trim() === '停用',
    )
    btn.click()
  })
  await page.evaluate(() => {
    const h = [...document.querySelectorAll('h3')].find((x) =>
      x.textContent?.includes('排名与评分'),
    )
    h.parentElement.querySelector('button').click()
  })
  await page.waitForFunction(() => document.body.innerText.includes('排名配置已保存'), {
    timeout: 15000,
  })
  check('S9 排名配置保存成功（toast）', true)

  // 8) 请求账本断言
  const finds = (method, path, status) =>
    apiLog.filter((r) => r.method === method && r.path === path && r.status === status).length
  check('S10 GET /settings/ai 200', finds('GET', '/api/v1/settings/ai', 200) >= 1)
  check('S11 GET /settings/notify 200', finds('GET', '/api/v1/settings/notify', 200) >= 1)
  check('S12 GET /settings/ranking 200', finds('GET', '/api/v1/settings/ranking', 200) >= 1)
  check('S13 PUT /settings/notify 200', finds('PUT', '/api/v1/settings/notify', 200) >= 1)
  check('S14 PUT /settings/ranking 200', finds('PUT', '/api/v1/settings/ranking', 200) >= 1)
  const forbidden = apiLog.filter((r) => r.status === 403)
  check('S15 全程无 403（后端按 local super_admin 放行）', forbidden.length === 0, JSON.stringify(forbidden))

  // 9) 截图（整页）
  await page.screenshot({ path: `${SHOT_DIR}/solo-settings-1-editable.png`, fullPage: true })

  // 10) 刷新后回显（落库生效）
  await page.reload({ waitUntil: 'networkidle2', timeout: 90000 })
  await page.waitForFunction(() => document.querySelector('#notify-overdue')?.value, {
    timeout: 30000,
  })
  const after = await page.evaluate(() => ({
    a: document.querySelector('#notify-overdue').value,
    b: document.querySelector('#notify-review').value,
  }))
  check('S16 刷新后时段回显 10:05/19:45（落库生效）', after.a === '10:05' && after.b === '19:45', `${after.a}/${after.b}`)
  await page.screenshot({ path: `${SHOT_DIR}/solo-settings-2-persisted.png`, fullPage: true })

  console.log('\n=== API 账本 ===')
  for (const r of apiLog) console.log(`${r.method} ${r.path} -> ${r.status}`)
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