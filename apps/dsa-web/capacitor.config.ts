import { CapacitorConfig } from '@capacitor/cli';

const config: CapacitorConfig = {
  appId: 'com.dailystock.app',
  appName: '甲乙每日股票',
  webDir: '../../static',
  server: {
    cleartext: true,
  },
  bundledWebRuntime: false,
  plugins: {
    CapacitorHttp: {
      enabled: true,
    },
    CapacitorCookies: {
      enabled: true,
    }
  },
};

export default config;
