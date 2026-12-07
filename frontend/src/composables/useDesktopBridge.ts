/**
 * 桌面桥唯一入口（M2-C，LOCAL-BRIDGE §九）：`window.workai` 不存在 = Web/APP 形态（D-17）。
 *
 * 页面纪律：
 * - 所有调用先看 `available`；不可用时按钮**必须置灰并标「桌面端可用」**，
 *   禁止渲染成可点击但点了没反应（与「available:false 不得渲染 0」同一原则）；
 * - 桥返回的拒绝码统一经 `bridgeMessage` 转可行动文案；
 * - 每次桥操作结果（ok/denied）经 `audit()` 上报后端（best-effort，失败静默，§八）——
 *   防线是 PathGuard，审计只用于事后追责与异常发现，二者不可互相替代。
 */

import { reportFileAudit } from '@/api/files'
import type { FileAuditPayload } from '@/types/files'

/** 拒绝码 → 可行动文案（LOCAL-BRIDGE §六 规则表）。 */
const MESSAGES: Record<string, string> = {
  PATH_INVALID: '路径非法（必须是绝对路径）',
  PATH_DEVICE: '不允许 UNC / 设备路径',
  PATH_NOT_FOUND: '目标不存在（可能已被移动或删除）',
  PATH_NOT_ALLOWED: '该路径不在已授权目录内，请先在文件管理登记',
  ROOT_STALE: '根目录已失效，请重新登记',
  ROOT_NOT_FOUND: '根不存在（可能来自旧标签页）',
  SENDER_DENIED: '调用来源不受信任',
  OPEN_FAILED: '系统未能打开该路径',
}

export function bridgeMessage(code: string | undefined, fallback = '操作失败'): string {
  return code ? (MESSAGES[code] ?? fallback) : fallback
}

export function useDesktopBridge() {
  const bridge = typeof window !== 'undefined' ? window.workai : undefined
  const available = Boolean(bridge?.fs)

  /** 审计上报（§八）：best-effort——任何失败都吞掉，绝不让审计反噬操作。 */
  function audit(payload: FileAuditPayload): void {
    if (!bridge) return
    void reportFileAudit(payload).catch(() => undefined)
  }

  return { bridge, available, audit }
}