import type { CapacitorConfig } from '@capacitor/cli'

const config: CapacitorConfig = {
  appId: 'com.workai.app',
  appName: 'WorkAi',
  webDir: 'dist',
  server: {
    androidScheme: 'https',
  },
  android: {
    backgroundColor: '#05070f',
    allowMixedContent: false,
  },
}

export default config
