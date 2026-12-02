/**
 * 驾驶舱音效反馈：WebAudio 实时合成短音（零音频资产、零网络请求）。
 * 仅 cockpit 模式响应；开关存 localStorage（M 键 / SND 灯同效）。
 * 浏览器 autoplay 策略：首次用户手势前 context 处于 suspended，
 * boot/裁决类音效在 suspended 时直接跳过，避免手势恢复后迟发爆音。
 */
export type SoundKind = 'tick' | 'confirm' | 'toggle' | 'open' | 'alert' | 'boot' | 'go' | 'fail'

export const SOUND_EVENT = 'workai:sound'
const SOUND_KEY = 'workai:sound'

let ctx: AudioContext | null = null

export function isSoundOn(): boolean {
  return localStorage.getItem(SOUND_KEY) !== '0'
}

export function setSoundOn(on: boolean) {
  localStorage.setItem(SOUND_KEY, on ? '1' : '0')
  window.dispatchEvent(new CustomEvent(SOUND_EVENT, { detail: { on } }))
}

function ensureCtx(): AudioContext | null {
  const AC =
    window.AudioContext ??
    (window as Window & { webkitAudioContext?: typeof AudioContext }).webkitAudioContext
  if (!AC) return null
  ctx ??= new AC()
  return ctx
}

/** 单音：振荡器 + 起音/指数衰减包络，可选频率滑移。 */
function tone(
  c: AudioContext,
  freq: number,
  dur: number,
  type: OscillatorType,
  gain: number,
  delay = 0,
  slideTo?: number,
) {
  const t0 = c.currentTime + delay
  const o = c.createOscillator()
  const g = c.createGain()
  o.type = type
  o.frequency.setValueAtTime(freq, t0)
  if (slideTo) o.frequency.exponentialRampToValueAtTime(slideTo, t0 + dur)
  g.gain.setValueAtTime(0, t0)
  g.gain.linearRampToValueAtTime(gain, t0 + 0.012)
  g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur)
  o.connect(g)
  g.connect(c.destination)
  o.start(t0)
  o.stop(t0 + dur + 0.02)
}

const VOICES: Record<SoundKind, (c: AudioContext) => void> = {
  tick: (c) => tone(c, 880, 0.07, 'square', 0.045),
  confirm: (c) => {
    tone(c, 660, 0.09, 'sine', 0.07)
    tone(c, 990, 0.12, 'sine', 0.07, 0.09)
  },
  toggle: (c) => tone(c, 520, 0.09, 'triangle', 0.06, 0, 760),
  open: (c) => tone(c, 440, 0.1, 'sine', 0.055, 0, 660),
  alert: (c) => {
    tone(c, 233, 0.16, 'sawtooth', 0.05)
    tone(c, 233, 0.16, 'sawtooth', 0.05, 0.2)
  },
  boot: (c) => tone(c, 120, 0.5, 'sawtooth', 0.04, 0, 480),
  go: (c) => {
    tone(c, 523, 0.12, 'sine', 0.07)
    tone(c, 659, 0.12, 'sine', 0.07, 0.1)
    tone(c, 784, 0.22, 'sine', 0.07, 0.2)
  },
  fail: (c) => tone(c, 180, 0.3, 'square', 0.05, 0, 110),
}

/** 需已有用户手势的音效：suspended 时跳过（首启自检无手势，不迟发） */
const NEEDS_RUNNING: SoundKind[] = ['boot', 'go', 'fail']

export function playSound(kind: SoundKind) {
  if (!isSoundOn()) return
  if (document.documentElement.dataset.mode !== 'cockpit') return
  // boot/裁决类：尚无用户手势（ctx 未建或挂起）直接跳过，不创建 context 避免 autoplay 警告
  if (NEEDS_RUNNING.includes(kind) && (!ctx || ctx.state !== 'running')) return
  const c = ensureCtx()
  if (!c) return
  if (c.state === 'running') {
    VOICES[kind](c)
    return
  }
  void c.resume().then(() => {
    if (c.state === 'running') VOICES[kind](c)
  })
}