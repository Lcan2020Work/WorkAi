/**
 * 运行时验证：代理 500 时离线队列入队判定（ADR-004 不丢数据）。
 * esbuild 打包真实 src/api/client.ts（stub offline/toast store 仅记录入队调用），
 * 经真实 Vite proxy 发请求：
 *   A 相（后端未起）：POST /logs → 代理 500 非 JSON → 必须入队 + 广播 up:false
 *   B 相（后端活着）：PATCH /tasks/999999 → 真 404 JSON → 不得入队 + 广播 up:true
 * 用法：node scripts/verify-offline-queue.mjs A|B
 */
import { build } from 'esbuild'
import { spawnSync } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.dirname(path.dirname(fileURLToPath(import.meta.url)))
const phase = process.argv[2] === 'B' ? 'B' : 'A'

const stubs = {
  '@/stores/offline':
    'export function useOfflineStore() { return { enqueueRequest: async (m, u, d) => { globalThis.__queued.push({ method: m, url: u, data: d }) } } }',
  '@/stores/toast':
    'export function useToastStore() { return { push: (...a) => { globalThis.__toasts.push(a) } } }',
}

const entry = `
import client from '@/api/client'
globalThis.__queued = []
globalThis.__toasts = []
globalThis.__events = []
globalThis.__status = 0
globalThis.window = {
  dispatchEvent: (e) => { globalThis.__events.push(e.detail); return true },
  addEventListener: () => {},
  removeEventListener: () => {},
}
const run = async () => {
  const phase = ${JSON.stringify(phase)}
  try {
    if (phase === 'A') {
      await client.post('/logs', { title: 'queue-probe', type: 'todo', date: '2026-12-02' })
      console.log('UNEXPECTED: POST succeeded while backend down')
    } else {
      await client.patch('/tasks/999999', { title: 'probe' })
      console.log('UNEXPECTED: PATCH 999999 succeeded')
    }
  } catch (e) {
    globalThis.__status = e.response?.status ?? 0
    console.log('status=' + (e.response?.status ?? 'network'))
    console.log('message=' + e.message)
    console.log('queuedFlag=' + Boolean(e.queued))
  }
  console.log('enqueueCalls=' + JSON.stringify(globalThis.__queued))
  console.log('backendEvents=' + JSON.stringify(globalThis.__events))
  const ok =
    phase === 'A'
      ? globalThis.__status === 500 &&
        globalThis.__queued.length === 1 &&
        globalThis.__events.some((d) => d.up === false)
      : globalThis.__status === 404 &&
        globalThis.__queued.length === 0 &&
        globalThis.__events.some((d) => d.up === true)
  console.log(ok ? 'PHASE ' + phase + ' PASS' : 'PHASE ' + phase + ' FAIL')
  process.exit(ok ? 0 : 1)
}
run()
`

const outfile = path.join(root, 'node_modules', '.verify-offline-queue.cjs')
await build({
  stdin: { contents: entry, resolveDir: root, sourcefile: 'verify-entry.ts', loader: 'ts' },
  bundle: true,
  platform: 'node',
  format: 'cjs',
  outfile,
  tsconfig: path.join(root, 'tsconfig.json'),
  define: { 'import.meta.env.VITE_API_BASE_URL': '"http://localhost:5173/api/v1"' },
  plugins: [
    {
      name: 'store-stubs',
      setup(b) {
        for (const id of Object.keys(stubs)) {
          b.onResolve({ filter: new RegExp(`^${id.replace('/', '\\/')}$`) }, () => ({
            path: id,
            namespace: 'stub',
          }))
        }
        b.onLoad({ filter: /.*/, namespace: 'stub' }, (args) => ({
          contents: stubs[args.path],
          loader: 'js',
        }))
      },
    },
  ],
  logLevel: 'silent',
})
const r = spawnSync(process.execPath, [outfile], { stdio: 'inherit' })
process.exit(r.status ?? 1)