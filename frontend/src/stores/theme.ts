import { defineStore } from 'pinia'
import { ref } from 'vue'

export type ThemeMode = 'dark' | 'light'

const STORAGE_KEY = 'workai-theme'

export const useThemeStore = defineStore('theme', () => {
  const theme = ref<ThemeMode>('dark')

  function apply() {
    document.documentElement.dataset.theme = theme.value
  }

  function init() {
    const saved = localStorage.getItem(STORAGE_KEY)
    theme.value = saved === 'light' ? 'light' : 'dark'
    apply()
  }

  function setTheme(mode: ThemeMode) {
    theme.value = mode
    localStorage.setItem(STORAGE_KEY, mode)
    apply()
  }

  function toggle() {
    setTheme(theme.value === 'dark' ? 'light' : 'dark')
  }

  return { theme, init, setTheme, toggle }
})
