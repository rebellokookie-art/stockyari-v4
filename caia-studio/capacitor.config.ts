import type { CapacitorConfig } from '@capacitor/cli'

const config: CapacitorConfig = {
  appId: 'com.caia.studio',
  appName: 'CAIA Studio',
  webDir: 'dist',
  backgroundColor: '#070b14',
  server: {
    androidScheme: 'https',
  },
}

export default config
