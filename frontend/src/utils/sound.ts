/**
 * 驾驶舱音效反馈：WebAudio 实时合成短音（零音频资产、零网络请求）。
 * 仅 cockpit 模式响应；音量 0–3 档与音高/音色微调存 localStorage
 * （M 键循环档位 / 总览 SND 灯段 / 设置中心音效卡同源）。
 * 浏览器 autoplay 策略：首次用户手势前 context 处于 suspended，
 * boot/裁决类音效在 suspended 时直接跳过，避免手势恢复后迟发爆音。
 */
export type SoundKind = 'tick' | 'confirm' | 'toggle' | 'open' | 'alert' | 'boot' | 'go' | 'fail'

export const SOUND_EVENT = 'workai:sound'
/** 兼容十轮旧值：'0'=静音，'1'=开启（按 1 档读） */
const LEVEL_KEY = 'workai:sound'
const TUNE_KEY = 'workai:sound-tune'

export type VolumeLevel = 0 | 1 | 2 | 3
export type TuneDir = -1 | 0 | 1
export interface SoundTuning {
  /** 音高：-1 低沉 / 0 标准 / 1 明亮（全声部频率倍率） */
  pitch: TuneDir
  /** 音色：-1 暖 / 0 标准 / 1 亮（母带低通截止频率） */
  tone: TuneDir
}

const DEFAULT_LEVEL: VolumeLevel = 2
const LEVEL_GAIN: Record<1 | 2 | 3, number> = { 1: 0.42, 2: 0.7, 3: 1 }
const PITCH_FACTOR: Record<TuneDir, number> = { '-1': 0.88, 0: 1, 1: 1.12 }
const CUTOFF_HZ: Record<TuneDir, number> = { '-1': 2200, 0: 4600, 1: 8600 }

let ctx: AudioContext | null = null
let master: GainNode | null = null
let toneFilter: BiquadFilterNode | null = null

export function getVolumeLevel(): VolumeLevel {
  const raw = localStorage.getItem(LEVEL_KEY)
  if (raw === '0') return 0
  if (raw === '1' || raw === '2' || raw === '3') return Number(raw) as VolumeLevel
  return DEFAULT_LEVEL
}

export function getSoundTuning(): SoundTuning {
  try {
    const raw = localStorage.getItem(TUNE_KEY)
    if (raw) {
      const o = JSON.parse(raw) as Partial<SoundTuning>
      const dir = (v: unknown): TuneDir => (v === -1 || v === 1 ? v : 0)
      return { pitch: dir(o.pitch), tone: dir(o.tone) }
    }
  } catch {
    // 解析失败回落默认调校
  }
  return { pitch: 0, tone: 0 }
}

function applyLevel() {
  if (!master || !ctx) return
  const level = getVolumeLevel()
  master.gain.setTargetAtTime(level === 0 ? 0 : LEVEL_GAIN[level], ctx.currentTime, 0.02)
}

function applyTuning() {
  if (!toneFilter || !ctx) return
  toneFilter.frequency.setTargetAtTime(CUTOFF_HZ[getSoundTuning().tone], ctx.currentTime, 0.02)
}

export function setVolumeLevel(level: VolumeLevel) {
  localStorage.setItem(LEVEL_KEY, String(level))
  applyLevel()
  window.dispatchEvent(new CustomEvent(SOUND_EVENT, { detail: { level } }))
}

/** 循环音量档：0 → 1 → 2 → 3 → 0（M 键 / SND 灯段共用）。 */
export function cycleVolume(): VolumeLevel {
  const next = ((getVolumeLevel() + 1) % 4) as VolumeLevel
  setVolumeLevel(next)
  return next
}

/** 三入口统一档位文案（M 键 toast / SND 灯段 / 设置中心同源）：OFF、1/3、2/3、3/3。 */
export function volumeLabel(level: VolumeLevel): string {
  return level === 0 ? 'OFF' : `${level}/3`
}

/** 三入口统一档位提示语（静音特判，其余与 volumeLabel 同口径）。 */
export function volumeToast(level: VolumeLevel): string {
  return level === 0 ? '音效已静音 · M' : `音效音量 ${volumeLabel(level)} · M`
}

export function setSoundTuning(patch: Partial<SoundTuning>) {
  const tuning = { ...getSoundTuning(), ...patch }
  localStorage.setItem(TUNE_KEY, JSON.stringify(tuning))
  applyTuning()
  window.dispatchEvent(new CustomEvent(SOUND_EVENT, { detail: { ...tuning } }))
}

function ensureCtx(): AudioContext | null {
  const AC =
    window.AudioContext ??
    (window as Window & { webkitAudioContext?: typeof AudioContext }).webkitAudioContext
  if (!AC) return null
  if (!ctx) {
    ctx = new AC()
    // 母带链：voice → master 增益（音量档）→ 低通（音色）→ destination
    master = ctx.createGain()
    toneFilter = ctx.createBiquadFilter()
    toneFilter.type = 'lowpass'
    toneFilter.Q.value = 0.7
    master.connect(toneFilter)
    toneFilter.connect(ctx.destination)
    applyLevel()
    applyTuning()
  }
  return ctx
}

/** 单音：振荡器 + 起音/指数衰减包络，可选频率滑移；频率随音高微调倍率。 */
function tone(
  c: AudioContext,
  out: AudioNode,
  freq: number,
  dur: number,
  type: OscillatorType,
  gain: number,
  delay = 0,
  slideTo?: number,
) {
  const t0 = c.currentTime + delay
  const factor = PITCH_FACTOR[getSoundTuning().pitch]
  const o = c.createOscillator()
  const g = c.createGain()
  o.type = type
  o.frequency.setValueAtTime(freq * factor, t0)
  if (slideTo) o.frequency.exponentialRampToValueAtTime(slideTo * factor, t0 + dur)
  g.gain.setValueAtTime(0, t0)
  g.gain.linearRampToValueAtTime(gain, t0 + 0.012)
  g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur)
  o.connect(g)
  g.connect(out)
  o.start(t0)
  o.stop(t0 + dur + 0.02)
}

const VOICES: Record<SoundKind, (c: AudioContext, out: AudioNode) => void> = {
  tick: (c, out) => tone(c, out, 880, 0.07, 'square', 0.045),
  confirm: (c, out) => {
    tone(c, out, 660, 0.09, 'sine', 0.07)
    tone(c, out, 990, 0.12, 'sine', 0.07, 0.09)
  },
  toggle: (c, out) => tone(c, out, 520, 0.09, 'triangle', 0.06, 0, 760),
  open: (c, out) => tone(c, out, 440, 0.1, 'sine', 0.055, 0, 660),
  alert: (c, out) => {
    tone(c, out, 233, 0.16, 'sawtooth', 0.05)
    tone(c, out, 233, 0.16, 'sawtooth', 0.05, 0.2)
  },
  boot: (c, out) => tone(c, out, 120, 0.5, 'sawtooth', 0.04, 0, 480),
  go: (c, out) => {
    tone(c, out, 523, 0.12, 'sine', 0.07)
    tone(c, out, 659, 0.12, 'sine', 0.07, 0.1)
    tone(c, out, 784, 0.22, 'sine', 0.07, 0.2)
  },
  fail: (c, out) => tone(c, out, 180, 0.3, 'square', 0.05, 0, 110),
}

/** 浏览器 sticky activation：首次交互前为 false（旧浏览器无该 API 时按已激活处理）。 */
function hasUserGesture(): boolean {
  return navigator.userActivation?.hasBeenActive ?? true
}

export function playSound(kind: SoundKind) {
  if (getVolumeLevel() === 0) return
  if (document.documentElement.dataset.mode !== 'cockpit') return
  // 尚无用户手势时全部静默：创建 suspended context 会触发 autoplay 警告，
  // 且首屏告警/自检音不应延迟到手势后爆响（告警记账与本机持久化不受影响）
  if ((!ctx || ctx.state !== 'running') && !hasUserGesture()) return
  const c = ensureCtx()
  const out = master
  if (!c || !out) return
  if (c.state === 'running') {
    VOICES[kind](c, out)
    return
  }
  void c.resume().then(() => {
    if (c.state === 'running') VOICES[kind](c, out)
  })
}
