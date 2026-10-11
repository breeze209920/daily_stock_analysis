import { configDefaults, defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: './src/setupTests.ts',
    // 本机只有 2 vCPU，且常与 warehouse 数据构建（16 workers）并发，单测里的
    // 渲染/await 会被显著拖慢。默认 5s 在这台机器上会把「慢」误判成「失败」，
    // 这里放宽到 20s；测试自身的正确性不受影响。
    testTimeout: 20000,
    hookTimeout: 20000,
    exclude: [...configDefaults.exclude, 'e2e/**', 'playwright.config.ts'],
    coverage: {
      provider: 'v8',
      include: ['src/**/*.{ts,tsx}'],
      exclude: [
        'src/**/__tests__/**',
        'src/**/__dbg__/**',
        'src/**/*.test.{ts,tsx}',
        'src/main.tsx',
        'src/App.tsx',
        'src/i18n/**',
        'src/locales/**',
      ],
      reporter: ['text', 'json-summary'],
      // 回归保护门槛：已达成验收目标（2026-08-04 第四阶段：statements 85.43 /
      // functions 84.23 / branches 74.16 / lines 87.26），门槛锁定目标值防止回退；
      // 验收标准与分阶段路径见 docs/质量验收标准.md
      thresholds: {
        statements: 85,
        branches: 73,
        functions: 84,
        lines: 85,
      },
    },
  },
});
