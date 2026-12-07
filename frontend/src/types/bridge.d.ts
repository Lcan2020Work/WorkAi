/** Electron preload 注入的 Local Bridge（M2-C，LOCAL-BRIDGE §五）；Web/APP 形态为 undefined。 */
interface BridgeRoot {
  id: string
  label: string
  path: string
  realpath: string
  added_at?: string
  /** 读时校验：根被删除/改名 → true（主进程每次 list 重新判定） */
  stale?: boolean
}

interface BridgeDirEntry {
  name: string
  path: string
  isDir: boolean
  size: number | null
  mtime: string | null
}

interface BridgeScanEntry {
  rel_path: string
  name: string
  is_dir: boolean
  size: number | null
  mtime: string | null
}

/** 桥的拒绝码（PATH_INVALID / PATH_DEVICE / PATH_NOT_FOUND / PATH_NOT_ALLOWED / ROOT_STALE …） */
interface BridgeError {
  ok: false
  code: string
  message?: string
}

type BridgeResult<T> = ({ ok: true } & T) | BridgeError

interface WorkaiBridge {
  ping(): Promise<BridgeResult<{ version: string; platform: string }>>
  roots: {
    list(): Promise<BridgeResult<{ roots: BridgeRoot[] }>>
    add(): Promise<BridgeResult<{ canceled?: boolean; root?: BridgeRoot; existing?: boolean }>>
    remove(id: string): Promise<BridgeResult<Record<string, never>>>
  }
  fs: {
    list(
      path: string,
      limit?: number,
    ): Promise<BridgeResult<{ entries: BridgeDirEntry[]; truncated: boolean }>>
    openPath(path: string): Promise<BridgeResult<Record<string, never>>>
    showItem(path: string): Promise<BridgeResult<Record<string, never>>>
    scan(
      rootId: string,
      cursor?: number,
      limit?: number,
    ): Promise<
      BridgeResult<{
        entries: BridgeScanEntry[]
        nextCursor: number | null
        total: number
        truncated: boolean
      }>
    >
  }
  /** Electron 全局快捷键（Ctrl+Shift+Space）唤起；返回取消订阅函数。 */
  onCaptureHotkey(callback: () => void): () => void
}

interface Window {
  workai?: WorkaiBridge
}