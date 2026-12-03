/**
 * 空态 CTA 聚焦运行时验证（puppeteer-core 驱动系统 Chrome）。
 * 今日记录被并发会话写满时浏览器实测无法复现空态——本脚本用请求拦截
 * 把 GET /logs 与 GET /stats/today mock 为空（只读拦截，不写真实库）。
 * 注意：这两个是 legacy 旧接口，返回裸 payload（非 ApiResponse 包裹）。
 * 验证「记下第一条」→ 快速记录展开 + 标题输入框获焦。
 * 用法：node scripts/verify-empty-cta.mjs；截图落 scripts/.verify-shots/。
 */
import { mkdirSync } from 'node:fs'
import { spawnSync } from 'node:child_process'

import puppeteer from 'puppeteer-core'

const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const BASE = process.env.VERIFY_BASE ?? 'http://localhost:5173'
const OUT = new URL('./.verify-shots/', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1')
mkdirSync(OUT, { recursive: true })

const results = []
function record(name, ok, extra = '') {
  results.push({ name, ok })
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${extra ? `  — ${extra}` : ''}`)
}

const browser = await puppeteer.launch({
  executablePath: CHROME,
  headless: true,
  args: ['--window-size=1440,900'],
})
const page = await browser.newPage()
await page.setViewport({ width: 1440, height: 900 })
const errors = []
page.on('pageerror', (e) => errors.push(String(e)))
page.on('console', (m) => {
  if (m.type() === 'error') errors.push(m.text())
})

const EMPTY_STATS = {
  total: 0,
  by_type: { done: 0, doing: 0, todo: 0, blocked: 0, note: 0 },
  focus_min: 0,
}

await page.setRequestInterception(true)
page.on('request', (req) => {
  const url = req.url()
  if (req.method() === 'GET' && /\/api\/v1\/logs(\?|$)/.test(url)) {
    void req.respond({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify([]),
    })
    return
  }
  if (req.method() === 'GET' && url.includes('/api/v1/stats/today')) {
    void req.respond({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(EMPTY_STATS),
    })
    return
  }
  void req.continue()
})

await page.goto(`${BASE}/overview`, { waitUntil: 'domcontentloaded' })
await page.waitForFunction(() => !document.querySelector('.boot-mask'), { timeout: 20000 })
await page.waitForSelector('.empty-state .radar', { timeout: 10000 })
record('1 空态雷达渲染（mock 空数据）', true)

await page.evaluate(() => {
  const btn = [...document.querySelectorAll('.empty-state button')].find((b) =>
    b.textContent.includes('记下第一条'),
  )
  btn?.click()
})
await page.waitForSelector('.form-more.open', { timeout: 5000 })
record('2 CTA 点击后快速记录扩展字段展开', true)

const focus = await page.evaluate(() => {
  const el = document.activeElement
  return { tag: el?.tagName ?? '', placeholder: el?.getAttribute?.('placeholder') ?? '' }
})
record(
  '3 标题输入框获焦',
  focus.tag === 'INPUT' && focus.placeholder.includes('例如'),
  `${focus.tag} / ${focus.placeholder}`,
)
await page.screenshot({ path: `${OUT}/empty-cta.png` })

const toggleText = await page.evaluate(
  () => document.querySelector('.expand-toggle')?.textContent?.trim() ?? '',
)
record('4 卡头切换钮同步为「收起」', toggleText.includes('收起'), toggleText)

record('控制台无 JS 错误', errors.length === 0, errors.slice(0, 3).join(' | '))
const failed = results.filter((r) => !r.ok).length
console.log(`\n${results.length - failed}/${results.length} PASS`)
// Windows headless Chrome 收幕兑底：close 3s 超时 + 强杀进程树，避免僵尸进程
const pid = browser.process()?.pid
await Promise.race([
  browser.close().catch(() => undefined),
  new Promise((r) => setTimeout(r, 3000)),
])
if (pid) spawnSync('taskkill', ['/pid', String(pid), '/T', '/F'], { stdio: 'ignore' })
process.exit(failed ? 1 : 0)