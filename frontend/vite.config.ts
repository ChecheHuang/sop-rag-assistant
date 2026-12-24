import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// 開發時把 /api 轉給後端；正式環境由 nginx 做同樣的轉發（見 frontend/nginx.conf）
export default defineConfig({
  plugins: [react()],
  build: {
    rolldownOptions: {
      // redirect.html 是 Microsoft 登入彈出視窗的回呼頁（見 src/entra.ts）
      input: { main: 'index.html', redirect: 'redirect.html' },
    },
  },
  server: {
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8080',
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
})
