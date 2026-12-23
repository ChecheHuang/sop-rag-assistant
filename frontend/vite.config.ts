import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// 開發時把 /api 轉給後端；正式環境由 nginx 做同樣的轉發（見 frontend/nginx.conf）
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8080',
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
})
