/**
 * 驾驶舱交互运行时验证（puppeteer-core 驱动系统 Chrome，真实字符键派发）。
 * 用法：node scripts/verify-cockpit-keys.mjs [keys|log|caution]
 *   keys   ：后端健康态——告警条隐藏 / H 键位表 / M 音量档位循环 / T+1/2/3 视图 / X 清筛选
 *   log    ：种入历史 → L 打开 ALERT·LOG → 类型统计芯片 → 筛选 → 回放 → ←/→↑/↓ Enter 键盘导航 → Tab 环绕 → 清空 → 叠层守卫
 *   caution：后端停机态——MASTER·CAUTION 出现 / 历史自动记账 / 芯片点击下达同步 / bench is-hot
 * 截图落 scripts/.verify-shots/；任一 FAIL 退出码 1。
 */
import { mkdirSync } from 'node:fs'
import { spawnSync } from 'node:child_process'

import puppeteer from 'puppeteer-core'

const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const BASE = process.env.VERIFY_BASE ?? 'http://localhost:5173'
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
  args: ['--window-size=1440,900', '--autoplay-policy=no-user-gesture-required'],
})
const page = await browser.newPage()
// WebAudio 振荡器间谍：记录 setValueAtTime 频率，验 alert 音（233Hz 双脉冲）联动
await page.evaluateOnNewDocument(() => {
  window.__osc = []
  const proto = window.AudioContext.prototype
  const orig = proto.createOscillator
  proto.createOscillator = function (...args) {
    const osc = orig.apply(this, args)
    const set = osc.frequency.setValueAtTime.bind(osc.frequency)
    osc.frequency.setValueAtTime = (v, t) => {
      window.__osc.push(v)
      return set(v, t)
    }
    return osc
  }
})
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
// 用户手势解锁 WebAudio（sticky activation）：等价真实场景「用户操作过后后端才断链」
await page.keyboard.press('Shift')
await page.waitForSelector('.hud-sysbar', { timeout: 20000 })
// 开机自检收幕（每会话一次，约 3s）
await page.waitForFunction(() => !document.querySelector('.boot-mask'), { timeout: 20000 })

if (phase === 'keys') {
  record(
    '0 nominal：无 caution / 无 data-alert（链路恢复）',
    // bench is-hot 还可由阻塞数据触发（数据态），不属于链路 nominal 判定
    !(await page.$('.caution-bar')) &&
      (await page.evaluate(() => !document.documentElement.dataset.alert)),
  )
  await page.screenshot({ path: `${OUT}/nominal.png` })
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
  await waitText('SND·3/3')
  record('3a M 音量 2/3→3/3', (await text()).includes('音效音量 3/3 · M'))
  await page.keyboard.press('m')
  await waitText('SND·OFF')
  record('3b M 静音（SND·OFF + toast）', (await text()).includes('音效已静音 · M'))
  await page.screenshot({ path: `${OUT}/snd-off.png` })
  await page.keyboard.press('m')
  await waitText('SND·1/3')
  record('3c M 音量 OFF→1/3', true)
  await page.keyboard.press('m')
  await waitText('SND·2/3')
  record('3d M 音量 1/3→2/3 归位', true)

  await page.keyboard.press('t')
  await page.waitForFunction(() => location.pathname === '/tasks/today', { timeout: 8000 })
  record('4a T 跳日志页', true)
  await page.waitForSelector('.page-hud', { timeout: 8000 })
  await page.keyboard.press('2')
  await page.waitForSelector('.kanban-grid', { timeout: 5000 })
  record('4b 2 → 看板', true)
  await page.screenshot({ path: `${OUT}/kanban.png` })
  await page.keyboard.press('3')
  await page.waitForSelector('.timeline', { timeout: 8000 })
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
  record(
    '9 data-alert=1（地平线/舱框线红联动）',
    await page.evaluate(() => document.documentElement.dataset.alert === '1'),
  )
  record(
    '10 舱框线 var 取 danger',
    await page.evaluate(() => {
      const s = getComputedStyle(document.documentElement)
      return s.getPropertyValue('--hud-frame').includes(s.getPropertyValue('--danger').trim())
    }),
  )
  await new Promise((r) => setTimeout(r, 400))
  const oscDump = await page.evaluate(() => JSON.stringify((window.__osc ?? []).slice(0, 16)))
  record('11 alert 音效联动 233Hz', oscDump.includes('233'), oscDump)
  await page.screenshot({ path: `${OUT}/caution.png` })

  // 12 告警自动记账：LINK·DOWN 出现时应写入历史，LOG 芯片可打开回放
  await page.click('.caution-log')
  await page.waitForSelector('.alertlog-box', { timeout: 5000 })
  const ht = await text()
  record('12 断链自动记账 LINK·DOWN raised', ht.includes('LINK·DOWN') && ht.includes('RAISED'))
  await page.screenshot({ path: `${OUT}/alertlog-live.png` })
  await page.keyboard.press('Escape')
  await page.waitForFunction(() => !document.querySelector('.alertlog-box'), { timeout: 5000 })

  await page.click('.caution-chip')
  await waitText('同步指令已下达')
  record('7 告警芯片点击下达同步', true)
} else if (phase === 'log') {
  // 种入五条历史（模拟过去的断链/失败/离线事件），reload 让 store 从 localStorage 读取
  await page.evaluate(() => {
    const now = Date.now()
    localStorage.setItem(
      'workai:alert-history',
      JSON.stringify([
        { id: 'seed-1', ts: now - 60000, key: 'fail', label: 'FAIL·2', change: 'raised' },
        { id: 'seed-2', ts: now - 120000, key: 'link', label: 'LINK·DOWN', change: 'cleared' },
        { id: 'seed-3', ts: now - 180000, key: 'fail', label: 'FAIL·2', change: 'cleared' },
        { id: 'seed-4', ts: now - 240000, key: 'link', label: 'LINK·DOWN', change: 'raised' },
        { id: 'seed-5', ts: now - 300000, key: 'net', label: 'NET·OFF', change: 'raised' },
      ]),
    )
  })
  await page.reload({ waitUntil: 'domcontentloaded' })
  await page.waitForSelector('.hud-sysbar', { timeout: 20000 })
  await page.keyboard.press('Shift')

  await page.keyboard.press('l')
  await page.waitForSelector('.alertlog-box', { timeout: 5000 })
  const lt = await text()
  // 芯片聚合与行标签解耦：FAIL·2 与种子行 label 字面相同，必须单独取芯片文本验证聚合
  const chips = await page.evaluate(() =>
    [...document.querySelectorAll('.alertlog-stat')].map((b) => b.textContent.trim()),
  )
  record(
    // 总数动态：种入 5 条 + 页面加载时 BLK 数据态可能额外记 1 条，故只验芯片存在与分型计数
    '13 L 打开 ALERT·LOG：记录 + 类型统计芯片',
    lt.includes('ALERT·LOG') &&
      lt.includes('LINK·DOWN') &&
      ['ALL·', 'NET·1', 'LINK·2', 'FAIL·2'].every((c) => chips.some((t) => t.startsWith(c))),
    chips.join('|'),
  )
  await page.screenshot({ path: `${OUT}/alertlog.png` })

  // 筛选回放：点 LINK·2 芯片 → 列表只剩 2 条 LINK 记录
  await page.evaluate(() => {
    ;[...document.querySelectorAll('.alertlog-stat')]
      .find((b) => b.textContent.includes('LINK·'))
      .click()
  })
  const filteredRows = await page.evaluate(() => document.querySelectorAll('.alertlog-row').length)
  record('14 筛选 LINK → 2 行', filteredRows === 2)
  await page.screenshot({ path: `${OUT}/alertlog-filter.png` })

  await page.click('.alertlog-replay')
  await page.waitForSelector('.alertlog-preview', { timeout: 3000 })
  record('15 筛选态逐条回放（REPLAY 预览）', (await text()).includes('REPLAY ·'))

  await page.evaluate(() => {
    ;[...document.querySelectorAll('.alertlog-stat')]
      .find((b) => b.textContent.includes('ALL·'))
      .click()
  })
  // 等 Vue 刷完再取行数，并与 ALL 芯片总数对账（总数随 BLK 数据态记账浮动）
  await page.waitForFunction(() => document.querySelectorAll('.alertlog-row').length >= 5, {
    timeout: 3000,
  })
  const allRows = await page.evaluate(() => document.querySelectorAll('.alertlog-row').length)
  const chipTotal = await page.evaluate(() => {
    const b = [...document.querySelectorAll('.alertlog-stat')].find((x) =>
      x.textContent.includes('ALL·'),
    )
    return Number(b.textContent.split('·')[1])
  })
  record(
    '16 ALL 复位 → 行数 = 统计总数',
    allRows === chipTotal && allRows >= 5,
    `rows=${allRows} chip=${chipTotal}`,
  )

  // 17 键盘导航：→ 光标进 NET（行数 = NET 芯片数 1），← 回 ALL
  await page.keyboard.press('ArrowRight')
  await page.waitForFunction(() => document.querySelectorAll('.alertlog-row').length === 1, {
    timeout: 3000,
  })
  const netActive = await page.evaluate(
    () => document.querySelector('.alertlog-stat.is-active')?.textContent?.trim() ?? '',
  )
  await page.keyboard.press('ArrowLeft')
  await page.waitForFunction(
    (n) => document.querySelectorAll('.alertlog-row').length === n,
    { timeout: 3000 },
    chipTotal,
  )
  record(
    '17 ←/→ 键盘切换筛选：→ NET / ← ALL',
    netActive.startsWith('NET·') && netActive.endsWith('1'),
    netActive,
  )

  // 18 环绕：ALL 时 ← 反向环绕到最后一个类型芯片，→ 环绕回 ALL
  const lastChip = await page.evaluate(() => {
    const bs = [...document.querySelectorAll('.alertlog-stat')]
    return bs[bs.length - 1].textContent.trim()
  })
  await page.keyboard.press('ArrowLeft')
  await page.waitForFunction(
    (chip) =>
      document.querySelector('.alertlog-stat.is-active')?.textContent?.trim() === chip,
    { timeout: 3000 },
    lastChip,
  )
  const wrapRows = await page.evaluate(() => document.querySelectorAll('.alertlog-row').length)
  await page.keyboard.press('ArrowRight')
  await page.waitForFunction(
    (n) =>
      document.querySelectorAll('.alertlog-row').length === n &&
      (document.querySelector('.alertlog-stat.is-active')?.textContent ?? '').includes('ALL·'),
    { timeout: 3000 },
    chipTotal,
  )
  record(
    '18 芯片环绕：← 反向到末位芯片 / → 环绕回 ALL',
    wrapRows === Number(lastChip.split('·')[1]),
    `${lastChip} rows=${wrapRows}`,
  )

  // 19 ↓ 移动行光标到第 2 行 + Enter 回放选中行
  // 先去噪：等 15 步旧预览消失（避免同标签命中旧元素），并 blur 15 步鼠标点 ▶ 后的残留焦点
  // （焦点在回放按钮上时 Enter 会走原生 click，绕过被测的窗口级分支）
  await page.waitForFunction(() => !document.querySelector('.alertlog-preview'), { timeout: 5000 })
  await page.evaluate(() => {
    if (document.activeElement instanceof HTMLElement) document.activeElement.blur()
  })
  const secondLabel = await page.evaluate(
    () => document.querySelectorAll('.alertlog-row')[1]?.querySelector('.alertlog-label')?.textContent?.trim() ?? '',
  )
  await page.keyboard.press('ArrowDown')
  await page.waitForFunction(
    () => document.querySelectorAll('.alertlog-row')[1]?.classList.contains('is-cursor'),
    { timeout: 3000 },
  )
  await page.keyboard.press('Enter')
  await page.waitForSelector('.alertlog-preview', { timeout: 3000 })
  record(
    '19 ↓ 选行 + Enter 回放选中项',
    secondLabel !== '' && (await text()).includes(`REPLAY · ${secondLabel}`),
    secondLabel,
  )

  // 20-22 Tab 焦点陷阱：末元素 → 首元素环绕、首元素 Shift+Tab → 末元素环绕、连续 Tab 不逃逸面板
  // page.focus 在元素缺失时直接抛错（evaluate 内 ?.focus 会静默 no-op，Tab 走「面板外回拉」分支造成假阳性）
  await page.focus('.alertlog-clear')
  record(
    '20a 焦点已置于末位清空按钮',
    await page.evaluate(() => document.activeElement?.classList.contains('alertlog-clear') ?? false),
  )
  await page.keyboard.press('Tab')
  record(
    '20 Tab 从末元素环绕回首枚芯片',
    await page.evaluate(() => document.activeElement?.classList.contains('alertlog-stat') ?? false),
    await page.evaluate(() => document.activeElement?.className ?? ''),
  )
  await page.keyboard.down('Shift')
  await page.keyboard.press('Tab')
  await page.keyboard.up('Shift')
  record(
    '21 Shift+Tab 从首元素环绕回清空按钮',
    await page.evaluate(() => document.activeElement?.classList.contains('alertlog-clear') ?? false),
  )
  const stay = []
  for (let i = 0; i < 12; i++) {
    await page.keyboard.press('Tab')
    stay.push(
      await page.evaluate(
        () => document.querySelector('.alertlog-box')?.contains(document.activeElement) ?? false,
      ),
    )
  }
  record('22 连续 Tab 12 次不逃逸面板', stay.every(Boolean), `in=${stay.filter(Boolean).length}/12`)

  await page.click('.alertlog-clear')
  await page.waitForSelector('.alertlog-empty', { timeout: 3000 })
  record('23 清空历史 → 空态', true)

  await page.keyboard.press('Escape')
  await page.waitForFunction(() => !document.querySelector('.alertlog-box'), { timeout: 5000 })
  record('24 Esc 关闭 ALERT·LOG', true)

  // 25 上层模态叠开守卫回归：命令面板叠开且焦点在 body 时，Tab 不得逃到遮罩后的背景控件
  // （2f88914 无条件让位把焦点交给原生顺序焦点 → 落到被遮罩的侧栏；现行守卫把焦点补进上层首个可聚焦元素）
  await page.keyboard.press('l')
  await page.waitForSelector('.alertlog-box', { timeout: 5000 })
  await page.keyboard.down('Control')
  await page.keyboard.press('k')
  await page.keyboard.up('Control')
  await page.waitForSelector('.palette-input', { timeout: 5000 })
  await page.evaluate(() => {
    if (document.activeElement instanceof HTMLElement) document.activeElement.blur()
  })
  record('25a 焦点已置于 body', await page.evaluate(() => document.activeElement === document.body))
  await page.keyboard.press('Tab')
  record(
    '25 命令面板叠开时 Tab 不逃向背景',
    await page.evaluate(() => {
      const a = document.activeElement
      const layers = [document.querySelector('.alertlog-box'), document.querySelector('.modal-mask')]
      return Boolean(a && layers.some((l) => l?.contains(a)))
    }),
    await page.evaluate(() => document.activeElement?.className ?? ''),
  )
  // 收尾：焦点在输入框时 Esc 只关命令面板（isTyping 拦下本层）——等其离场后再 Esc 关告警面板，
  // 避免离场过渡期（输入框仍在 DOM 且持有焦点）第二次 Esc 被 isTyping 吞掉
  await page.keyboard.press('Escape')
  await page.waitForFunction(() => !document.querySelector('.palette-mask'), { timeout: 5000 })
  await page.keyboard.press('Escape')
  await page.waitForFunction(() => !document.querySelector('.alertlog-box'), { timeout: 5000 })
}

record(
  '控制台无 JS 错误',
  // caution 相后端停机：代理 500 资源报错是预期告警源，不计入 JS 错误
  errors.filter((e) => !(phase === 'caution' && /Failed to load resource.*500/.test(e))).length === 0,
  errors
    .filter((e) => !(phase === 'caution' && /Failed to load resource.*500/.test(e)))
    .slice(0, 3)
    .join(' | '),
)
const failed = results.filter((r) => !r.ok).length
console.log(`\n${results.length - failed}/${results.length} PASS`)
// Windows headless Chrome 在 WebAudio/跨页导航后可能不收幕：close 3s 超时兑底 + 强杀进程树
const pid = browser.process()?.pid
await Promise.race([
  browser.close().catch(() => undefined),
  new Promise((r) => setTimeout(r, 3000)),
])
if (pid) spawnSync('taskkill', ['/pid', String(pid), '/T', '/F'], { stdio: 'ignore' })
process.exit(failed ? 1 : 0)