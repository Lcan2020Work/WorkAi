<script setup lang="ts">
/**
 * three.js 驾驶舱全息地平线（cockpit 模式 + full 级专属）。
 * - 动态 import('three') 独立 chunk；WebGL 失败回落 CSS Aurora
 * - 三层结构：波浪线框网格地板（顶点波前进感，雾衰减收在地平线）+ 地平线双全息环 + 远景星点
 * - 颜色读取 Design Tokens，主题切换即时换色；亮色收敛不透明度
 * - DPR 上限 1.5；页面隐藏暂停 RAF；卸载时完整 dispose
 * 与 ParticleNebula 互斥挂载（由 DefaultLayout 按显示模式 v-if 切换），避免双 WebGL 上下文。
 */
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

import { useChartTheme, type ChartPalette } from '@/utils/chartTheme'
import { FX_TIER_EVENT, getFxTier } from '@/utils/motion'

type ThreeModule = typeof import('three')

const host = ref<HTMLElement | null>(null)
const palette = useChartTheme()

let THREE: ThreeModule | null = null
let renderer: import('three').WebGLRenderer | null = null
let scene: import('three').Scene | null = null
let camera: import('three').PerspectiveCamera | null = null
let grid: import('three').Mesh | null = null
let gridBase: Float32Array | null = null
let rings: import('three').Mesh[] = []
let stars: import('three').Points | null = null
let disposables: { dispose: () => void }[] = []
let raf = 0
let disposed = false
let starting = false
const pointer = { x: 0, y: 0 }

const GRID = { w: 300, h: 200, segW: 52, segH: 36 }
const STAR_COUNT = 320

function makeSprite(three: ThreeModule): import('three').CanvasTexture {
  const canvas = document.createElement('canvas')
  canvas.width = 64
  canvas.height = 64
  const ctx = canvas.getContext('2d')!
  const grad = ctx.createRadialGradient(32, 32, 0, 32, 32, 32)
  grad.addColorStop(0, 'rgba(255,255,255,1)')
  grad.addColorStop(0.35, 'rgba(255,255,255,0.55)')
  grad.addColorStop(1, 'rgba(255,255,255,0)')
  ctx.fillStyle = grad
  ctx.fillRect(0, 0, 64, 64)
  const tex = new three.CanvasTexture(canvas)
  disposables.push(tex)
  return tex
}

function applyTheme() {
  if (!THREE) return
  const p: ChartPalette = palette.value
  const three = THREE
  // 告警态：网格/双环/星点整体转 danger 红，MASTER·CAUTION 的地平线联动
  const hot = p.alert
  const cPrimary = hot ? p.danger : p.primary
  const cAccent = hot ? p.danger : p.accent
  const cStrong = hot ? p.danger : p.primaryStrong
  // 雾色跟背景基色：远端网格溶进 CSS 背景，地平线干净不糊
  if (scene?.fog) (scene.fog as import('three').Fog).color.set(p.bgBase)
  if (grid) {
    const mat = grid.material as import('three').MeshBasicMaterial
    mat.color.set(cPrimary)
    mat.opacity = hot ? (p.isDark ? 0.22 : 0.18) : p.isDark ? 0.16 : 0.14
  }
  rings.forEach((ring, i) => {
    const mat = ring.material as import('three').MeshBasicMaterial
    mat.color.set(i === 0 ? cAccent : cPrimary)
    mat.opacity = hot ? (p.isDark ? 0.6 : 0.4) : p.isDark ? 0.5 : 0.32
  })
  if (stars) {
    const mat = stars.material as import('three').PointsMaterial
    mat.blending = p.isDark ? three.AdditiveBlending : three.NormalBlending
    mat.opacity = p.isDark ? 0.5 : 0.12
    const count = STAR_COUNT
    const picks = [cPrimary, cStrong, cAccent].map((c) => new three.Color(c))
    const arr = new Float32Array(count * 3)
    for (let i = 0; i < count; i++) {
      const c = picks[i % picks.length]
      arr[i * 3] = c.r
      arr[i * 3 + 1] = c.g
      arr[i * 3 + 2] = c.b
    }
    stars.geometry.setAttribute('color', new three.BufferAttribute(arr, 3))
    mat.needsUpdate = true
  }
}

async function setup() {
  if (renderer || starting || disposed || !host.value) return
  starting = true
  try {
    THREE ??= await import('three')
    if (disposed || !host.value) return
    const three = THREE
    const el = host.value

    renderer = new three.WebGLRenderer({
      alpha: true,
      antialias: false,
      powerPreference: 'low-power',
    })
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.5))
    renderer.setSize(el.clientWidth, el.clientHeight)
    // 局部裁剪：全息环在网格面以下被切掉，线框网格本身不遮挡
    renderer.localClippingEnabled = true
    el.appendChild(renderer.domElement)

    scene = new three.Scene()
    // 线性雾：网格远端淡出到背景色，避免亮青网格铺满半屏
    scene.fog = new three.Fog(0x05070f, 90, 230)
    camera = new three.PerspectiveCamera(60, el.clientWidth / el.clientHeight, 0.1, 500)
    camera.position.set(0, 6, 60)

    // 网格地板：XY 平面绕 X 放倒，顶点 z 波即世界高度；压低到视口底部约 30%
    const gridGeo = new three.PlaneGeometry(GRID.w, GRID.h, GRID.segW, GRID.segH)
    disposables.push(gridGeo)
    gridBase = Float32Array.from(gridGeo.attributes.position.array)
    const gridMat = new three.MeshBasicMaterial({
      wireframe: true,
      transparent: true,
      depthWrite: false,
    })
    disposables.push(gridMat)
    grid = new three.Mesh(gridGeo, gridMat)
    grid.rotation.x = -Math.PI / 2
    grid.position.set(0, -40, -70)
    scene.add(grid)

    // 地平线双全息环：半沉入网格面（升起构图），细线框不受雾影响保持 crisp
    const ringCfg = [
      { r: 16, tube: 0.16, z: -110, y: -44 },
      { r: 9, tube: 0.12, z: -110, y: -44 },
    ]
    ringCfg.forEach((cfg) => {
      const geo = new three.TorusGeometry(cfg.r, cfg.tube, 6, 96)
      const mat = new three.MeshBasicMaterial({
        wireframe: true,
        transparent: true,
        depthWrite: false,
        fog: false,
        clippingPlanes: [new three.Plane(new three.Vector3(0, 1, 0), 40)],
      })
      disposables.push(geo, mat)
      const ring = new three.Mesh(geo, mat)
      ring.position.set(0, cfg.y, cfg.z)
      scene!.add(ring)
      rings.push(ring)
    })

    // 远景星点：只分布在地平线以上的天空区
    const sprite = makeSprite(three)
    const positions = new Float32Array(STAR_COUNT * 3)
    for (let i = 0; i < STAR_COUNT; i++) {
      positions[i * 3] = (Math.random() - 0.5) * 320
      positions[i * 3 + 1] = Math.random() * 80 + 4
      positions[i * 3 + 2] = -Math.random() * 160 - 20
    }
    const starGeo = new three.BufferGeometry()
    starGeo.setAttribute('position', new three.BufferAttribute(positions, 3))
    const starMat = new three.PointsMaterial({
      size: 1.5,
      map: sprite,
      transparent: true,
      depthWrite: false,
      vertexColors: true,
      sizeAttenuation: true,
    })
    disposables.push(starGeo, starMat)
    stars = new three.Points(starGeo, starMat)
    scene.add(stars)

    applyTheme()
    start()
  } catch {
    // WebGL 不可用：静默回落 CSS Aurora
    teardown()
  } finally {
    starting = false
  }
}

function tick() {
  raf = requestAnimationFrame(tick)
  if (!renderer || !scene || !camera) return
  const t = performance.now() * 0.001

  // 顶点波：相位沿网格纵深推进，制造向前飞行的地平线
  if (grid && gridBase) {
    const attr = (grid.geometry as import('three').BufferGeometry).attributes
      .position as import('three').BufferAttribute
    const arr = attr.array as Float32Array
    for (let i = 0; i < arr.length; i += 3) {
      const x = gridBase[i]
      const y = gridBase[i + 1]
      arr[i + 2] = Math.sin(x * 0.075 + t * 0.9) * Math.cos(y * 0.06 + t * 0.7) * 1.8
    }
    attr.needsUpdate = true
  }

  rings.forEach((ring, i) => {
    ring.rotation.z = t * (i === 0 ? 0.12 : -0.2)
    ring.rotation.x = Math.sin(t * 0.3 + i) * 0.25
  })
  if (stars) stars.rotation.y = t * 0.008

  camera.position.x += (pointer.x * 7 - camera.position.x) * 0.03
  camera.position.y += (6 - pointer.y * 3 - camera.position.y) * 0.03
  camera.lookAt(0, 6, -60)
  renderer.render(scene, camera)
}

function start() {
  if (!raf && renderer && !document.hidden) raf = requestAnimationFrame(tick)
}

function pause() {
  cancelAnimationFrame(raf)
  raf = 0
}

function teardown() {
  pause()
  disposables.forEach((d) => d.dispose())
  disposables = []
  rings = []
  grid = null
  gridBase = null
  stars = null
  renderer?.dispose()
  renderer?.domElement.remove()
  renderer = null
  scene = null
  camera = null
}

function onResize() {
  if (!renderer || !camera || !host.value) return
  const w = host.value.clientWidth
  const h = host.value.clientHeight
  renderer.setSize(w, h)
  camera.aspect = w / h
  camera.updateProjectionMatrix()
}

function onPointer(e: PointerEvent) {
  pointer.x = (e.clientX / window.innerWidth) * 2 - 1
  pointer.y = (e.clientY / window.innerHeight) * 2 - 1
}

function onVisibility() {
  if (document.hidden) pause()
  else start()
}

function onTierChange() {
  if (getFxTier() === 'full') void setup()
  else teardown()
}

watch(palette, applyTheme)

onMounted(() => {
  window.addEventListener('resize', onResize)
  window.addEventListener('pointermove', onPointer)
  document.addEventListener('visibilitychange', onVisibility)
  window.addEventListener(FX_TIER_EVENT, onTierChange)
  if (getFxTier() === 'full') void setup()
})

onBeforeUnmount(() => {
  disposed = true
  window.removeEventListener('resize', onResize)
  window.removeEventListener('pointermove', onPointer)
  document.removeEventListener('visibilitychange', onVisibility)
  window.removeEventListener(FX_TIER_EVENT, onTierChange)
  teardown()
})
</script>

<template>
  <div ref="host" class="holo-horizon" aria-hidden="true"></div>
</template>

<style scoped>
.holo-horizon {
  position: absolute;
  inset: 0;
  pointer-events: none;
  /* 最近端网格（屏幕底边）渐隐收敛，避免亮线贴底噪 */
  -webkit-mask-image: linear-gradient(to top, transparent 0, #000 14%);
  mask-image: linear-gradient(to top, transparent 0, #000 14%);
}

.holo-horizon :deep(canvas) {
  display: block;
  width: 100%;
  height: 100%;
}
</style>
