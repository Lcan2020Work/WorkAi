import { createApp } from 'vue'
import { createPinia } from 'pinia'

import App from './App.vue'
import router from './router'
import { useOfflineStore } from './stores/offline'
import { useThemeStore } from './stores/theme'
import { applyFxAttr } from './utils/motion'
import './styles/index.css'

const app = createApp(App)

app.use(createPinia())
app.use(router)

useThemeStore().init()
useOfflineStore().init()
applyFxAttr()

app.mount('#app')
