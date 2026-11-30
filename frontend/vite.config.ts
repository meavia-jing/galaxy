import { fileURLToPath, URL } from 'node:url'

import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    port: 5173,
    strictPort: true,
    // 显式绑定 IPv4：Vite 6 默认 host='localhost' 会只监听 ::1，
    // 导致冒烟 SMK-01（探 127.0.0.1:5173）和其它工具连不上。
    host: '127.0.0.1',
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: false,
      },
      '/media': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: false,
      },
      '/admin': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: false,
      },
    },
  },
})
