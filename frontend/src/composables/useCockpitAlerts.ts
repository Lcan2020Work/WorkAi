import { computed, watch } from 'vue'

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
 * 告警数新增时联动 alert 音效；视觉联动见 HudCaution 与仪表 bench is-hot。
 */
export function useCockpitAlerts() {
  const offline = useOfflineStore()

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

  watch(
    () => alerts.value.length,
    (n, old) => {
      if (n > (old ?? 0)) playSound('alert')
    },
  )

  return { alerts }
}