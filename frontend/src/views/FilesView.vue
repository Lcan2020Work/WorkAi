<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'

import { deleteFileRoot, listFileRoots, registerFileRoot, submitFileIndex } from '@/api/files'
import GlassCard from '@/components/ui/GlassCard.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import { bridgeMessage, useDesktopBridge } from '@/composables/useDesktopBridge'
import { useToastStore } from '@/stores/toast'
import type { FileRoot } from '@/types/files'
import { prettyDateTime } from '@/utils/date'
import { fadeEnter, fadeLeave } from '@/utils/motion'

/**
 * 文件管理页（M2-C，信息管理 §七 + LOCAL-BRIDGE §九）。
 *
 * 身份两条铁律：
 * 1. **两种根不要混淆**：执行真源是主进程 `file-roots.json`（`BridgeRoot.id` 是 uuid），
 *    后端 `FileRoot.id` 是整数副本键——两份按 `path` 关联（归一化后比较大小写/分隔符）；
 * 2. **Web/APP 形态只读**（D-17）：`window.workai` 不存在时全部操作按钮置灰标「桌面端可用」，
 *    仅展示后端副本（目录/索引计数/上次扫描），不渲染成可点击但点了没反应。
 *
 * 两段写（LOCAL-BRIDGE §三）：
 * - 登记：主进程对话框写入白名单 → 后端 `POST /files/roots` 成功才算完成，失败回滚本机副本；
 * - 移除：主进程先移除（执行面收窄）→ 后端 DELETE 副本；后端失败时副本行残留为「仅副本」，
 *   可再次点移除收敛，不会阻塞本机操作。
 *
 * 扫描（§七）：主进程 `fs:scan` 分页（cursor=0 开新一轮）→ 每批 `POST /files/index` 提交；
 * 末页（nextCursor=null 且未截断）带 `final=true`。TD-33 起桥按目录 mtime 游标走
 * **增量**（mode=incremental，只回传变更行 + removed 删除清单；首轮/回退为 full 全量 diff）；
 * 全部页提交成功且未截断/取消后调 `fs:scan-commit` 才推进桥端缓存（失败不推进，下轮重扫）。
 * 取消 = 停止拉取，已提交批次无 final，不会误删任何行。
 */
const toast = useToastStore()
const { bridge, available, audit } = useDesktopBridge()

interface RootView {
  /** 展示名（登记时的 label） */
  label: string
  /** 登记路径（展示用，保留用户选择时的原始大小写） */
  path: string
  /** 执行路径（realpath；PathGuard / fs:list 都按它比对） */
  real: string
  bridge?: BridgeRoot
  server?: FileRoot
  stale: boolean
}

const bridgeRoots = ref<BridgeRoot[]>([])
const serverRoots = ref<FileRoot[]>([])
const backendOk = ref(true)
const loading = ref(true)
const adding = ref(false)
const removing = ref(false)

/** 归一化只用于「两份根按 path 关联」和子路径前缀判定，不用于展示。 */
function normalizePath(p: string): string {
  return p.replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase()
}

const rootViews = computed<RootView[]>(() => {
  const serverByPath = new Map<string, FileRoot>()
  for (const s of serverRoots.value) serverByPath.set(normalizePath(s.path), s)
  const views: RootView[] = []
  const seen = new Set<string>()
  for (const b of bridgeRoots.value) {
    const key = normalizePath(b.path)
    seen.add(key)
    const server = serverByPath.get(key)
    views.push({
      label: b.label || server?.label || b.path,
      path: b.path,
      real: b.realpath || b.path,
      bridge: b,
      server,
      stale: Boolean(b.stale),
    })
  }
  // 副本有、本机白名单没有：其它设备登记的根（跨端展示副本），本机不可执行
  for (const s of serverRoots.value) {
    if (seen.has(normalizePath(s.path))) continue
    views.push({ label: s.label, path: s.path, real: s.realpath, server: s, stale: s.stale })
  }
  return views
})

// ── 目录树（懒加载；expanded/dirChildren 以原始 path 为键）────────────────
interface RootFlatRow {
  type: 'root'
  root: RootView
  depth: number
  open: boolean
}
interface EntryFlatRow {
  type: 'entry'
  root: RootView
  entry: BridgeDirEntry
  depth: number
}
type FlatRow = RootFlatRow | EntryFlatRow

const expanded = ref<Set<string>>(new Set())
const dirChildren = ref<Map<string, BridgeDirEntry[]>>(new Map())
const dirBusy = ref<Set<string>>(new Set())

const flatRows = computed<FlatRow[]>(() => {
  const rows: FlatRow[] = []
  for (const root of rootViews.value) {
    const open = expanded.value.has(root.real)
    rows.push({ type: 'root', root, depth: 0, open })
    if (!open) continue
    const walk = (dirPath: string, depth: number) => {
      for (const entry of dirChildren.value.get(dirPath) ?? []) {
        rows.push({ type: 'entry', root, entry, depth })
        if (entry.isDir && expanded.value.has(entry.path)) walk(entry.path, depth + 1)
      }
    }
    walk(root.real, 1)
  }
  return rows
})

function rowKey(row: FlatRow): string {
  return row.type === 'root' ? `root:${row.root.real}` : `entry:${row.entry.path}`
}

/** 审计 detail 只记相对根的路径（§八：不含完整绝对路径）。 */
function relOf(root: RootView, fullPath: string): string {
  const base = normalizePath(root.real)
  const full = fullPath.replace(/\\/g, '/')
  if (full.toLowerCase().startsWith(`${base}/`)) return full.slice(base.length + 1)
  return ''
}

async function toggleDir(root: RootView, dirPath: string) {
  const b = bridge
  if (!b) return
  if (expanded.value.has(dirPath)) {
    const gone = normalizePath(dirPath)
    const next = new Set(expanded.value)
    next.delete(dirPath)
    // 折叠时连带收起子孙，避免下次展开残留孤儿节点
    for (const p of [...next]) {
      if (normalizePath(p).startsWith(`${gone}/`)) next.delete(p)
    }
    expanded.value = next
    return
  }
  if (!dirChildren.value.has(dirPath)) {
    if (dirBusy.value.has(dirPath)) return
    dirBusy.value = new Set(dirBusy.value).add(dirPath)
    try {
      const res = await b.fs.list(dirPath, 1000)
      if (!res.ok) {
        toast.push(bridgeMessage(res.code), 'danger')
        audit({
          op: 'list',
          result: 'denied',
          code: res.code,
          root_label: root.label,
          rel_path: relOf(root, dirPath),
        })
        return
      }
      const map = new Map(dirChildren.value)
      map.set(dirPath, res.entries)
      dirChildren.value = map
      if (res.truncated) toast.push('该目录超过 1000 项，仅显示前 1000 项', 'info')
    } finally {
      const next = new Set(dirBusy.value)
      next.delete(dirPath)
      dirBusy.value = next
    }
  }
  expanded.value = new Set(expanded.value).add(dirPath)
}

function onEntryRow(row: EntryFlatRow) {
  if (row.entry.isDir) void toggleDir(row.root, row.entry.path)
}

// ── 数据加载 ──────────────────────────────────────────────────────────
async function load() {
  loading.value = true
  try {
    if (available && bridge) {
      const res = await bridge.roots.list()
      if (res.ok) {
        bridgeRoots.value = res.roots
      } else {
        bridgeRoots.value = []
        toast.push(bridgeMessage(res.code), 'danger')
      }
    } else {
      bridgeRoots.value = []
    }
    try {
      const page = await listFileRoots()
      serverRoots.value = page.items
      backendOk.value = true
    } catch (err) {
      // 桌面端：桥仍可用，副本信息缺失只影响索引计数与扫描（扫描需后端在线）
      serverRoots.value = []
      backendOk.value = false
      if (!available) toast.pushError(err, '目录副本加载失败')
    }
  } finally {
    loading.value = false
  }
}

onMounted(() => void load())

// ── 登记 / 移除（两段写）────────────────────────────────────────────────
async function addRoot() {
  const b = bridge
  if (!b || adding.value) return
  adding.value = true
  try {
    const res = await b.roots.add()
    if (!res.ok) {
      toast.push(bridgeMessage(res.code), 'danger')
      return
    }
    if (res.canceled || !res.root) return
    const root = res.root
    if (res.existing) toast.push(`「${root.label}」已在白名单中`, 'info')
    try {
      await registerFileRoot({ path: root.path, realpath: root.realpath, label: root.label })
      if (!res.existing) toast.push(`已登记「${root.label}」`, 'info')
    } catch (err) {
      // §三：后端副本失败 → 回滚刚写入的本机副本，两处永不分叉
      if (!res.existing) {
        await b.roots.remove(root.id).catch(() => undefined)
        toast.pushError(err, '登记失败：后端副本同步失败，已回滚本机副本')
      } else {
        toast.pushError(err, '后端副本同步失败（本机白名单不受影响）')
      }
    }
    await load()
  } finally {
    adding.value = false
  }
}

async function removeRoot(root: RootView) {
  const b = bridge
  if (removing.value) return
  if (
    !window.confirm(
      `移除目录「${root.label}」？该根的索引会清空，已关联的资料将归档（不删除磁盘文件本身）。`,
    )
  ) {
    return
  }
  removing.value = true
  try {
    if (root.bridge && b) {
      const res = await b.roots.remove(root.bridge.id)
      audit({
        op: 'remove-root',
        result: res.ok ? 'ok' : 'denied',
        code: res.ok ? null : res.code,
        root_label: root.label,
      })
      if (!res.ok && res.code !== 'ROOT_NOT_FOUND') {
        toast.push(bridgeMessage(res.code), 'danger')
        return
      }
    }
    if (root.server) {
      try {
        await deleteFileRoot(root.server.id)
      } catch (err) {
        toast.pushError(
          err,
          root.bridge ? '本机已移除，后端副本清理失败（可稍后重试）' : '副本清理失败',
        )
        await load()
        return
      }
    }
    // 清掉该根的树缓存（含子孙）
    const gone = normalizePath(root.real)
    const nextMap = new Map(dirChildren.value)
    for (const key of [...nextMap.keys()]) {
      const n = normalizePath(key)
      if (n === gone || n.startsWith(`${gone}/`)) nextMap.delete(key)
    }
    dirChildren.value = nextMap
    expanded.value = new Set(
      [...expanded.value].filter((p) => {
        const n = normalizePath(p)
        return n !== gone && !n.startsWith(`${gone}/`)
      }),
    )
    toast.push(`已移除「${root.label}」`, 'info')
    await load()
  } finally {
    removing.value = false
  }
}

// ── 桥操作（打开 / 定位 / 扫描）──────────────────────────────────────────
async function openPath(root: RootView, target?: string) {
  const b = bridge
  if (!b) return
  const res = await b.fs.openPath(target ?? root.real)
  audit({
    op: 'open-path',
    result: res.ok ? 'ok' : 'denied',
    code: res.ok ? null : res.code,
    root_label: root.label,
    rel_path: target ? relOf(root, target) : '',
  })
  if (!res.ok) toast.push(bridgeMessage(res.code), 'danger')
}

async function showItem(root: RootView, entry: BridgeDirEntry) {
  const b = bridge
  if (!b) return
  const res = await b.fs.showItem(entry.path)
  audit({
    op: 'show-item',
    result: res.ok ? 'ok' : 'denied',
    code: res.ok ? null : res.code,
    root_label: root.label,
    rel_path: relOf(root, entry.path),
  })
  if (!res.ok) toast.push(bridgeMessage(res.code), 'danger')
}

const scan = reactive({
  rootId: null as string | null,
  done: 0,
  total: 0,
  cancel: false,
})
const isScanning = computed(() => scan.rootId !== null)
const scanPercent = computed(() =>
  scan.total > 0 ? Math.min(100, Math.round((scan.done / scan.total) * 100)) : 0,
)

async function scanRoot(root: RootView) {
  const b = bridge
  if (!b || !root.bridge || isScanning.value || !root.server) return
  const bridgeId = root.bridge.id
  const serverId = root.server.id
  scan.rootId = bridgeId
  scan.done = 0
  scan.total = 0
  scan.cancel = false
  const scanStartedAt = new Date().toISOString()
  let ok = true
  let code: string | undefined
  let completed = false
  let removedTotal = 0
  try {
    let cursor = 0
    for (;;) {
      const page = await b.fs.scan(bridgeId, cursor, 500)
      if (!page.ok) {
        ok = false
        code = page.code
        toast.push(bridgeMessage(page.code), 'danger')
        break
      }
      scan.total = page.total
      // 截断（>5 万条）时不做删除：本轮未扫到的行不能被当成「已删除」
      const final = page.nextCursor === null && !page.truncated
      await submitFileIndex({
        root_id: serverId,
        scan_started_at: scanStartedAt,
        final,
        mode: page.mode,
        removed: page.removed,
        entries: page.entries,
      })
      removedTotal += page.removed.length
      scan.done = Math.min(cursor + page.entries.length, page.total)
      if (page.nextCursor === null) {
        completed = !page.truncated
        if (page.truncated) {
          toast.push('目录超过 5 万条上限，已截断；本次不做全量 diff 删除', 'info')
        } else if (page.mode === 'incremental') {
          const cut = removedTotal ? `，删除 ${removedTotal} 条` : ''
          toast.push(`扫描完成：变更 ${page.total} 条${cut}`, 'info')
        } else {
          toast.push(`扫描完成：共 ${page.total} 条`, 'info')
        }
        break
      }
      if (scan.cancel) {
        toast.push('扫描已取消：已提交的批次保留，本轮未做删除', 'info')
        break
      }
      cursor = page.nextCursor
    }
    // 提交确认（TD-33）：全部页提交成功且未截断/取消，才推进桥端增量缓存
    if (completed) {
      const committed = await b.fs.scanCommit(bridgeId)
      if (!committed.ok) console.warn('[files] 扫描缓存未推进：', committed.code)
    }
  } catch (err) {
    ok = false
    toast.pushError(err, '索引提交失败')
  } finally {
    audit({ op: 'scan', result: ok ? 'ok' : 'denied', code: code ?? null, root_label: root.label })
    scan.rootId = null
    await load()
  }
}

// ── 展示辅助 ───────────────────────────────────────────────────────────
function formatSize(size: number | null | undefined): string {
  if (size == null) return '—'
  if (size < 1024) return `${size} B`
  let value = size
  let unit = 'B'
  for (const u of ['KB', 'MB', 'GB', 'TB']) {
    value /= 1024
    unit = u
    if (value < 1024) break
  }
  return `${value >= 100 ? Math.round(value) : value.toFixed(1)} ${unit}`
}

function scanTitle(root: RootView): string {
  if (!available) return '桌面端可用'
  if (!root.bridge) return '仅副本（非本机登记），本机不可启动扫描'
  if (root.stale) return '根目录已失效，请重新登记'
  if (!root.server)
    return backendOk.value
      ? '后端副本缺失（可能已被 db:reset 清空）：移除后重新登记'
      : '后端副本未同步（需联网），无法提交索引'
  if (isScanning.value) return '已有扫描进行中'
  return '扫描目录并提交索引（只读文件元数据，不读内容）'
}

function openTitle(root: RootView): string {
  if (!available) return '桌面端可用'
  if (!root.bridge) return '仅副本（非本机登记），本机不可执行'
  return '在系统文件管理器中打开该目录'
}

function expandTitle(root: RootView): string {
  if (!available) return '桌面端可用'
  if (!root.bridge) return '仅副本（非本机登记），本机不可浏览'
  if (root.stale) return '根目录已失效，请重新登记'
  return '展开 / 收起目录树（懒加载）'
}
</script>

<template>
  <div class="flex flex-col gap-6">
    <GlassCard :level="1" class="p-5">
      <div class="flex flex-wrap items-end gap-4">
        <div class="min-w-0 flex-1">
          <span class="field-label">本地工作区</span>
          <p class="m-0 mt-1 text-xs text-[var(--text-muted)]">
            只有登记过的目录允许浏览与打开（PathGuard 白名单）；只索引文件名与元数据，不读取文件内容（D-16）。
          </p>
        </div>
        <button
          class="btn-glow btn-primary btn-sm"
          type="button"
          :disabled="!available || adding"
          :title="available ? '通过系统对话框选择目录并登记' : '桌面端可用'"
          @click="addRoot"
        >
          {{ adding ? '登记中…' : '登记目录' }}
        </button>
        <button class="btn-glow btn-ghost btn-sm" type="button" :disabled="loading" @click="load">
          刷新
        </button>
      </div>
      <p v-if="!available" class="m-0 mt-3 text-xs text-[var(--warning)]">
        Web / APP 形态：目录浏览、打开与扫描需要桌面端（D-17）；下方为后端副本的只读展示。
      </p>
      <p v-else-if="!backendOk" class="m-0 mt-3 text-xs text-[var(--warning)]">
        后端离线：本机目录仍可浏览，但索引计数与扫描提交暂不可用（需联网）。
      </p>
    </GlassCard>

    <GlassCard :level="2" class="p-6">
      <header class="zone-head">
        <span class="zone-tick" aria-hidden="true"></span>
        <h3 class="zone-title">已登记目录</h3>
        <span class="zone-meta">共 {{ rootViews.length }} 个</span>
      </header>

      <div v-if="loading" class="flex flex-col gap-3">
        <Skeleton height="64px" />
        <Skeleton height="64px" />
        <Skeleton height="64px" />
      </div>
      <div v-else-if="!rootViews.length" class="empty-state">
        <p class="m-0">还没有登记的目录——把常用项目目录加进来</p>
        <button
          v-if="available"
          class="btn-glow btn-primary btn-sm"
          type="button"
          :disabled="adding"
          @click="addRoot"
        >
          登记目录
        </button>
        <p v-else class="m-0 text-xs text-[var(--text-muted)]">
          当前为 Web / APP 形态，登记需在桌面端完成（D-17）。
        </p>
      </div>

      <Transition v-else :css="false" mode="out-in" @enter="fadeEnter" @leave="fadeLeave">
        <div v-if="flatRows.length" key="list" class="flex flex-col gap-2">
          <template v-for="(row, i) in flatRows" :key="rowKey(row)">
            <div
              v-if="row.type === 'root'"
              class="outcome-row stagger-in"
              :style="{ '--i': Math.min(i, 8) }"
            >
              <div class="outcome-main">
                <span class="chip">目录</span>
                <span class="outcome-title">{{ row.root.label }}</span>
                <span v-if="row.root.stale" class="status-badge tone-warning">根已失效</span>
                <span
                  v-if="!row.root.bridge"
                  class="chip due-chip"
                  title="其它设备登记的根：本机不可执行，此处仅展示副本"
                >
                  仅副本
                </span>
                <span
                  v-if="row.root.bridge && !row.root.server && backendOk"
                  class="status-badge tone-slate"
                  title="本机已登记，但后端没有对应副本（可能被 db:reset 清空）：可移除后重新登记"
                >
                  副本缺失
                </span>
                <span v-if="row.root.server" class="chip due-chip">
                  索引 {{ row.root.server.node_count }} 条
                </span>
                <span v-if="row.root.server?.last_scan_at" class="chip due-chip">
                  上次扫描 {{ prettyDateTime(row.root.server.last_scan_at) }}
                </span>
                <div class="ml-auto flex shrink-0 gap-2">
                  <button
                    class="kind-btn"
                    type="button"
                    :disabled="!available || !row.root.bridge || row.root.stale"
                    :title="expandTitle(row.root)"
                    @click="toggleDir(row.root, row.root.real)"
                  >
                    {{ row.open ? '收起' : '展开' }}
                  </button>
                  <button
                    class="kind-btn on"
                    type="button"
                    :disabled="!row.root.bridge || !row.root.server || isScanning || row.root.stale"
                    :title="scanTitle(row.root)"
                    @click="scanRoot(row.root)"
                  >
                    扫描
                  </button>
                  <button
                    class="kind-btn"
                    type="button"
                    :disabled="!available || !row.root.bridge"
                    :title="openTitle(row.root)"
                    @click="openPath(row.root)"
                  >
                    打开
                  </button>
                  <button
                    class="kind-btn"
                    type="button"
                    :disabled="removing || (!row.root.bridge && !row.root.server)"
                    title="移除登记：清空索引，已关联的资料归档（不删磁盘文件）"
                    @click="removeRoot(row.root)"
                  >
                    移除
                  </button>
                </div>
              </div>
              <p class="m-0 mt-1 text-xs text-[var(--text-muted)]">{{ row.root.path }}</p>
              <div
                v-if="row.root.bridge && scan.rootId === row.root.bridge.id"
                class="mt-2 flex items-center gap-3"
              >
                <div class="project-track min-w-0 flex-1">
                  <i :style="{ width: `${scanPercent}%` }"></i>
                </div>
                <span class="shrink-0 text-xs text-[var(--text-muted)]">
                  {{ scan.done }} / {{ scan.total || '…' }}
                </span>
                <button class="kind-btn" type="button" @click="scan.cancel = true">取消</button>
              </div>
            </div>

            <div
              v-else
              class="outcome-row stagger-in"
              :class="{ 'cursor-pointer': row.entry.isDir }"
              :style="{ '--i': Math.min(i, 8), paddingLeft: `${18 + row.depth * 18}px` }"
              @click="onEntryRow(row)"
            >
              <div class="outcome-main">
                <span class="chip">{{ row.entry.isDir ? '目录' : '文件' }}</span>
                <span class="outcome-title">{{ row.entry.name }}</span>
                <span v-if="row.entry.isDir && !expanded.has(row.entry.path)" class="text-xs text-[var(--text-muted)]">
                  点击展开
                </span>
                <span class="ml-auto shrink-0 text-xs text-[var(--text-muted)]">
                  {{ row.entry.isDir ? '' : formatSize(row.entry.size) }}
                </span>
                <span class="shrink-0 text-xs text-[var(--text-muted)]">
                  {{ row.entry.mtime ? prettyDateTime(row.entry.mtime) : '' }}
                </span>
                <button
                  v-if="row.entry.isDir"
                  class="kind-btn"
                  type="button"
                  :title="'在系统文件管理器中打开该目录'"
                  @click.stop="openPath(row.root, row.entry.path)"
                >
                  打开
                </button>
                <button
                  v-else
                  class="kind-btn"
                  type="button"
                  title="在系统文件管理器中定位该文件"
                  @click.stop="showItem(row.root, row.entry)"
                >
                  定位
                </button>
              </div>
            </div>
          </template>
        </div>
      </Transition>

      <p class="m-0 mt-4 text-xs text-[var(--text-muted)]">
        单次扫描上限 5 万条 / 深度 8 层，超出时截断且不做全量 diff 删除；移除根会清空该根索引，
        已关联的资料归档但不会被删除。审计只记录操作与相对路径，不记录完整绝对路径（§八）。
      </p>
    </GlassCard>
  </div>
</template>