import path from 'node:path'
import { fileURLToPath } from 'node:url'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

const dirname = path.dirname(fileURLToPath(import.meta.url))

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  let neonAuthTarget = ''
  try {
    neonAuthTarget = env.VITE_NEON_AUTH_URL
      ? new URL(env.VITE_NEON_AUTH_URL).origin
      : ''
  } catch {
    neonAuthTarget = ''
  }

  return {
    plugins: [react(), tailwindcss()],
    resolve: {
      alias: {
        '@': path.resolve(dirname, './src'),
      },
    },
    server: {
      // Dev only: same-origin /neondb/auth proxies to Neon Auth so the
      // session/Bearer flow works without third-party cookies.
      proxy: neonAuthTarget
        ? {
            '/neondb': {
              target: neonAuthTarget,
              changeOrigin: true,
              secure: true,
            },
          }
        : {},
    },
  }
})
