import { configDefaults, defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

export default defineConfig({
  plugins: [react(), tailwindcss()],
  test: {
    environment: 'jsdom',
    setupFiles: ['./tests/setup.ts'],
    css: true,
    // tests/e2e 是 Playwright 用例，由 playwright 自己跑，vitest 载入会直接报错
    exclude: [...configDefaults.exclude, 'tests/e2e/**'],
  },
});
