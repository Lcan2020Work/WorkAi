import { computed, watch } from 'vue'

import { useAlertHistoryStore } from '@/stores/alerts'
import { useOfflineStore } from '@/stores/offline'
import { playSound } from '@/utils/sound'

/** 驾驶舱 master 告警条目：点击落地动作 sync=立即同步 / panel=开同步面板。 */
export interface CockpitAlert {
  key: string
  label: string
  count: number
  action: 'sync' | 'panel'
}

/**
 * 驾驶舱告警源（跨页共享）：断网 / 后端断链 / 失败 / 冲突。
 * 告警新增时联动 alert 音效，并按 key 增删记账进告警历史（raised / cleared）。
 */
export function useCockpitAlerts() {
  const offline = useOfflineStore()
  const history = useAlertHistoryStore()

  const alerts = computed<CockpitAlert[]>(() => {
    const list: CockpitAlert[] = []
    if (!offline.online) {
      list.push({ key: 'net', label: 'NET·OFF', count: 1, action: 'panel' })
    } else if (offline.backendUp === false) {
      list.push({ key: 'link', label: 'LINK·DOWN', count: 1, action: 'sync' })
    }
    if (offline.failedOps.length) {
      list.push({
        key: 'fail',
        label: `FAIL·${offline.failedOps.length}`,
        count: offline.failedOps.length,
        action: 'panel',
      })
    }
    if (offline.conflictOps.length) {
      list.push({
        key: 'conf',
        label: `CONF·${offline.conflictOps.length}`,
        count: offline.conflictOps.length,
        action: 'panel',
      })
    }
    return list
  })

  // 按 key 集合差分记账：长度相同但条目换人（link 解除、fail 出现）也能正确 raised/cleared。
  // immediate：路由异步导航可能晚于后端断链事件，setup 时已处告警态也要补记一条 raised。
  const prev = new Map<string, string>()
  watch(
    alerts,
    (list) => {
      const cur = new Map(list.map((a) => [a.key, a.label]))
      let raised = 0
      for (const [key, label] of cur) {
        if (!prev.has(key)) {
          history.record({ key, label, change: 'raised' })
          raised += 1
        }
      }
      for (const [key, label] of prev) {
        if (!cur.has(key)) history.record({ key, label, change: 'cleared' })
      }
      prev.clear()
      for (const [key, label] of cur) prev.set(key, label)
      // 无手势时 ctx 挂起，resume 队列会在首次交互后补播（caution 首次交互自报）
      if (raised > 0) playSound('alert')
    },
    { immediate: true },
  )

  return { alerts }
}
