<script setup lang="ts">
/**
 * three.js 粒子星云背景（full 级专属）。
 * - 动态 import('three') 独立 chunk，不阻塞首屏；WebGL 失败回落 CSS Aurora
 * - 双层粒子（近景大点 / 远景小点）缓慢漂移 + 鼠标视差
 * - 颜色读取 Design Tokens，主题切换即时换色；亮色用普通混合避免 additive 泛白
 * - DPR 上限 1.5；页面隐藏暂停 RAF；卸载时完整 dispose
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
let group: import('three').Group | null = null
let layers: {
  geometry: import('three').BufferGeometry
  material: import('three').PointsMaterial
}[] = []
let sprite: import('three').CanvasTexture | null = null
let raf = 0
let disposed = false
let starting = false
const pointer = { x: 0, y: 0 }

const LAYERS = [
  // 五轮收敛：近景推远 + 缩小 + 降不透明度，消除穿透面板的大糊点
  { count: 360, size: 1.7, spread: [110, 62, 70] as const, spin: 0.00016 },
  { count: 600, size: 1.0, spread: [150, 85, 110] as const, spin: -0.0001 },
]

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
  return new three.CanvasTexture(canvas)
}

function layerColors(three: ThreeModule, count: number, p: ChartPalette): Float32Array {
  const picks = [p.primary, p.primaryStrong, p.accent].map((c) => new three.Color(c))
  const arr = new Float32Array(count * 3)
  for (let i = 0; i < count; i++) {
    const c = picks[i % picks.length]
    arr[i * 3] = c.r
    arr[i * 3 + 1] = c.g
    arr[i * 3 + 2] = c.b
  }
  return arr
}

function applyTheme() {
  if (!THREE || !layers.length) return
  const p = palette.value
  layers.forEach(({ geometry, material }, i) => {
    const count = LAYERS[i].count
    geometry.setAttribute('color', new THREE!.BufferAttribute(layerColors(THREE!, count, p), 3))
    material.blending = p.isDark ? THREE!.AdditiveBlending : THREE!.NormalBlending
    // 亮色下收敛密度与亮度：小点 + 低不透明度，避免满屏彩点像噪点
    material.opacity = p.isDark ? 0.45 : 0.12
    material.size = LAYERS[i].size * (p.isDark ? 1 : 0.65)
    material.needsUpdate = true
  })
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
    el.appendChild(renderer.domElement)

    scene = new three.Scene()
    camera = new three.PerspectiveCamera(60, el.clientWidth / el.clientHeight, 0.1, 300)
    camera.position.z = 70

    sprite = makeSprite(three)
    group = new three.Group()

    LAYERS.forEach((cfg) => {
      const positions = new Float32Array(cfg.count * 3)
      for (let i = 0; i < cfg.count; i++) {
        positions[i * 3] = (Math.random() - 0.5) * cfg.spread[0] * 2
        positions[i * 3 + 1] = (Math.random() - 0.5) * cfg.spread[1] * 2
        positions[i * 3 + 2] = -Math.random() * cfg.spread[2]
      }
      const geometry = new three.BufferGeometry()
      geometry.setAttribute('position', new three.BufferAttribute(positions, 3))
      const material = new three.PointsMaterial({
        size: cfg.size,
        map: sprite,
        transparent: true,
        depthWrite: false,
        vertexColors: true,
        sizeAttenuation: true,
      })
      const points = new three.Points(geometry, material)
      group!.add(points)
      layers.push({ geometry, material })
    })
    scene.add(group)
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
  if (!renderer || !scene || !camera || !group) return
  const t = performance.now()
  group.children.forEach((child, i) => {
    child.rotation.y = t * LAYERS[i].spin
    child.rotation.x = Math.sin(t * 0.00004) * 0.05
  })
  camera.position.x += (pointer.x * 6 - camera.position.x) * 0.03
  camera.position.y += (-pointer.y * 4 - camera.position.y) * 0.03
  camera.lookAt(0, 0, -20)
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
  layers.forEach(({ geometry, material }) => {
    geometry.dispose()
    material.dispose()
  })
  layers = []
  sprite?.dispose()
  sprite = null
  renderer?.dispose()
  renderer?.domElement.remove()
  renderer = null
  scene = null
  camera = null
  group = null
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
  <div ref="host" class="particle-nebula" aria-hidden="true"></div>
</template>

<style scoped>
.particle-nebula {
  position: absolute;
  inset: 0;
  pointer-events: none;
}

.particle-nebula :deep(canvas) {
  display: block;
  width: 100%;
  height: 100%;
}
</style>
