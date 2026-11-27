import { createApp } from 'vue'
import { createPinia } from 'pinia'

import App from './App.vue'
import router from './router'
import { useOfflineStore } from './stores/offline'
import { useThemeStore } from './stores/theme'
import './styles/index.css'

const app = createApp(App)

app.use(createPinia())
app.use(router)

useThemeStore().init()
useOfflineStore().init()

app.mount('#app')
