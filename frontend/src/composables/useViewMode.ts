import { storeToRefs } from 'pinia'

import { useViewModeStore } from '@/stores/viewMode'

/** 显示模式读写入口：驾驶舱（HUD）为默认主视觉，标准模式保留原玻璃风格。 */
export function useViewMode() {
  const store = useViewModeStore()
  const { mode } = storeToRefs(store)
  return { mode, setMode: store.setMode, toggle: store.toggle }
}
