import { storeToRefs } from 'pinia'

import { useThemeStore } from '@/stores/theme'

/** 主题读写入口：暗色为默认主视觉。 */
export function useTheme() {
  const store = useThemeStore()
  const { theme } = storeToRefs(store)
  return { theme, setTheme: store.setTheme, toggle: store.toggle }
}
