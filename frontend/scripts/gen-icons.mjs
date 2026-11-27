/**
 * 零依赖生成 WorkAi 品牌 PNG 图标（node zlib 原生编码）。
 * 用法：node scripts/gen-icons.mjs
 * 产物：public/icons/icon-192.png / icon-512.png / icon-1024.png
 */
import { deflateSync } from 'node:zlib'
import { mkdirSync, writeFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const OUT = resolve(HERE, '../public/icons')

// ---------- 极简 PNG 编码器 ----------
const CRC_TABLE = (() => {
  const table = new Int32Array(256)
  for (let n = 0; n < 256; n++) {
    let c = n
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1
    table[n] = c
  }
  return table
})()

function crc32(buf) {
  let c = -1
  for (let i = 0; i < buf.length; i++) c = CRC_TABLE[(c ^ buf[i]) & 0xff] ^ (c >>> 8)
  return (c ^ -1) >>> 0
}

function chunk(type, data) {
  const len = Buffer.alloc(4)
  len.writeUInt32BE(data.length)
  const body = Buffer.concat([Buffer.from(type, 'ascii'), data])
  const crc = Buffer.alloc(4)
  crc.writeUInt32BE(crc32(body))
  return Buffer.concat([len, body, crc])
}

function encodePng(size, rgba) {
  const ihdr = Buffer.alloc(13)
  ihdr.writeUInt32BE(size, 0)
  ihdr.writeUInt32BE(size, 4)
  ihdr[8] = 8 // bit depth
  ihdr[9] = 6 // RGBA
  const raw = Buffer.alloc(size * (size * 4 + 1))
  for (let y = 0; y < size; y++) {
    raw[y * (size * 4 + 1)] = 0 // filter none
    rgba.copy(raw, y * (size * 4 + 1) + 1, y * size * 4, (y + 1) * size * 4)
  }
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk('IHDR', ihdr),
    chunk('IDAT', deflateSync(raw, { level: 9 })),
    chunk('IEND', Buffer.alloc(0)),
  ])
}

// ---------- 绘制 ----------
const STOPS = [
  [34, 211, 238], // #22d3ee
  [99, 102, 241], // #6366f1
  [167, 139, 250], // #a78bfa
]

function rampColor(t) {
  const seg = t < 0.5 ? [STOPS[0], STOPS[1], t * 2] : [STOPS[1], STOPS[2], (t - 0.5) * 2]
  const [a, b, p] = seg
  return [a[0] + (b[0] - a[0]) * p, a[1] + (b[1] - a[1]) * p, a[2] + (b[2] - a[2]) * p]
}

// 字母 W 折线（相对中心，单位 = S）
const W_PTS = [
  [-0.155, -0.1],
  [-0.075, 0.115],
  [0, -0.02],
  [0.075, 0.115],
  [0.155, -0.1],
]

function distToSegment(px, py, ax, ay, bx, by) {
  const vx = bx - ax
  const vy = by - ay
  const wx = px - ax
  const wy = py - ay
  const len = vx * vx + vy * vy
  const t = Math.max(0, Math.min(1, (wx * vx + wy * vy) / len))
  const dx = px - (ax + t * vx)
  const dy = py - (ay + t * vy)
  return Math.hypot(dx, dy)
}

function draw(size) {
  const rgba = Buffer.alloc(size * size * 4)
  const c = size / 2
  const R = size * 0.3 // 光环半径
  const stroke = size * 0.055
  const radius = size * 0.22 // 圆角
  const half = size / 2
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const i = (y * size + x) * 4
      // 圆角矩形遮罩
      const qx = Math.max(Math.abs(x - half) - (half - radius), 0)
      const qy = Math.max(Math.abs(y - half) - (half - radius), 0)
      if (Math.hypot(qx, qy) > radius) {
        rgba[i + 3] = 0
        continue
      }
      // 底色 #05070f，内盘 #0b1020
      const d = Math.hypot(x - c, y - c)
      let r = 5
      let g = 7
      let b = 15
      if (d < R) {
        const p = 1 - d / R
        r = 5 + 6 * p
        g = 7 + 9 * p
        b = 15 + 17 * p
      }
      // 角度渐变光环 + 外发光
      const angle = (Math.atan2(y - c, x - c) + Math.PI) / (2 * Math.PI)
      const [cr, cg, cb] = rampColor(angle)
      const glow = Math.exp(-((d - R) ** 2) / (2 * (stroke * 1.15) ** 2))
      const band = Math.abs(d - R) < stroke / 2 ? 1 : 0
      const mix = Math.min(1, glow * 0.75 + band)
      r = r + (cr - r) * mix
      g = g + (cg - g) * mix
      b = b + (cb - b) * mix
      // 字母 W：先青色描边光晕，再白色主体
      const ux = (x - c) / size
      const uy = (y - c) / size
      let dw = Infinity
      for (let s = 0; s < W_PTS.length - 1; s++) {
        dw = Math.min(dw, distToSegment(ux, uy, W_PTS[s][0], W_PTS[s][1], W_PTS[s + 1][0], W_PTS[s + 1][1]))
      }
      const halo = size * 0.055
      const core = size * 0.032
      if (dw < halo / size + 0.04) {
        const hm = Math.max(0, 1 - dw / (halo / size + 0.04)) * 0.55
        r = r + (34 - r) * hm
        g = g + (211 - g) * hm
        b = b + (238 - b) * hm
      }
      if (dw < core / size) {
        r = 255
        g = 255
        b = 255
      }
      rgba[i] = Math.round(r)
      rgba[i + 1] = Math.round(g)
      rgba[i + 2] = Math.round(b)
      rgba[i + 3] = 255
    }
  }
  return rgba
}

mkdirSync(OUT, { recursive: true })
for (const size of [192, 512, 1024]) {
  const png = encodePng(size, draw(size))
  writeFileSync(resolve(OUT, `icon-${size}.png`), png)
  console.log(`icon-${size}.png ${png.length} bytes`)
}
