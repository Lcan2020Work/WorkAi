/**
 * 驾驶舱十轮交互运行时验证（puppeteer-core 驱动系统 Chrome，真实字符键派发）。
 * 用法：node scripts/verify-cockpit-keys.mjs [keys|caution]
 *   keys   ：后端健康态——告警条隐藏 / H 键位表 / M 音效开关 / T+1/2/3 视图 / X 清筛选
 *   caution：后端停机态——MASTER·CAUTION 出现 / 芯片点击下达同步 / bench is-hot
 * 截图落 scripts/.verify-shots/；任一 FAIL 退出码 1。
 */
import { mkdirSync } from 'node:fs'

import puppeteer from 'puppeteer-core'

const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const BASE = 'http://localhost:5173'
const OUT = new URL('./.verify-shots/', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1')
mkdirSync(OUT, { recursive: true })

const phase = process.argv[2] ?? 'keys'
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

const text = () => page.evaluate(() => document.body.innerText)
const waitText = (s, timeout = 8000) =>
  page.waitForFunction((t) => document.body.innerText.includes(t), { timeout }, s)

await page.goto(`${BASE}/overview`, { waitUntil: 'domcontentloaded' })
await page.waitForSelector('.hud-sysbar', { timeout: 20000 })
// 开机自检收幕（每会话一次，约 3s）
await page.waitForFunction(() => !document.querySelector('.boot-mask'), { timeout: 20000 })

if (phase === 'keys') {
  record('1 告警条隐藏态（后端健康）', !(await page.$('.caution-bar')))

  await page.keyboard.press('h')
  await page.waitForSelector('.keymap-box', { timeout: 5000 })
  const km = await text()
  record('2a H 呼出 KEY·MAP', km.includes('KEY·MAP') && km.includes('SOUND'))
  await page.screenshot({ path: `${OUT}/keymap.png` })
  await page.keyboard.press('Escape')
  await page.waitForFunction(() => !document.querySelector('.keymap-box'), { timeout: 5000 })
  record('2b Esc 关闭 KEY·MAP', true)

  await page.keyboard.press('m')
  await waitText('SND·OFF')
  record('3a M 静音（SND·OFF + toast）', (await text()).includes('音效反馈已静音 · M'))
  await page.screenshot({ path: `${OUT}/snd-off.png` })
  await page.keyboard.press('m')
  await waitText('SND·ON')
  record('3b M 恢复（SND·ON + toast）', (await text()).includes('音效反馈已开启 · M'))

  await page.keyboard.press('t')
  await page.waitForFunction(() => location.pathname === '/tasks/today', { timeout: 8000 })
  record('4a T 跳日志页', true)
  await page.waitForSelector('.page-hud', { timeout: 8000 })
  await page.keyboard.press('2')
  await page.waitForSelector('.kanban-grid', { timeout: 5000 })
  record('4b 2 → 看板', true)
  await page.screenshot({ path: `${OUT}/kanban.png` })
  await page.keyboard.press('3')
  await page.waitForSelector('.timeline', { timeout: 5000 })
  record('4c 3 → 时间轴', true)
  await page.keyboard.press('1')
  await page.waitForFunction(
    () => !document.querySelector('.kanban-grid') && !document.querySelector('.timeline'),
    { timeout: 5000 },
  )
  record('4d 1 → 列表', true)

  await page.click('.scope-blip')
  await waitText('FLT·1')
  record('5a blip 点击设筛选 FLT·1', true)
  await page.keyboard.press('x')
  await waitText('FLT·0')
  record('5b X 清筛选 FLT·0', true)
} else if (phase === 'caution') {
  await page.waitForSelector('.caution-bar', { timeout: 25000 })
  const t = await text()
  record(
    '6 MASTER·CAUTION 出现（LINK·DOWN）',
    t.includes('MASTER·CAUTION') && t.includes('LINK·DOWN'),
  )
  record('8 仪表 bench 框线转红 is-hot', Boolean(await page.$('.gauges-strip.is-hot')))
  await page.screenshot({ path: `${OUT}/caution.png` })
  await page.click('.caution-chip')
  await waitText('同步指令已下达')
  record('7 告警芯片点击下达同步', true)
}

record(
  '控制台无 JS 错误',
  // caution 相后端停机：代理 500 资源报错是预期告警源，不计入 JS 错误
  errors.filter((e) => !(phase === 'caution' && /Failed to load resource.*500/.test(e))).length === 0,
  errors.slice(0, 3).join(' | '),
)
await browser.close()
const failed = results.filter((r) => !r.ok).length
console.log(`\n${results.length - failed}/${results.length} PASS`)
process.exit(failed ? 1 : 0)