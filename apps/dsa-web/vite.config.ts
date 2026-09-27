import { readFileSync } from 'node:fs'
import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import path from 'path'
import { VitePWA } from 'vite-plugin-pwa'

const packageJson = JSON.parse(
  readFileSync(new URL('./package.json', import.meta.url), 'utf-8'),
) as { version?: string }
const buildTime = new Date().toISOString()

const vendorChunkByPackage: Record<string, string> = {
  react: 'vendor-react',
  'react-dom': 'vendor-react',
  scheduler: 'vendor-react',
  'react-router': 'vendor-router',
  'react-router-dom': 'vendor-router',
  motion: 'vendor-motion',
  'framer-motion': 'vendor-motion',
  'motion-dom': 'vendor-motion',
  'motion-utils': 'vendor-motion',
  'lucide-react': 'vendor-icons',
  recharts: 'vendor-recharts',
  'victory-vendor': 'vendor-recharts',
  'lightweight-charts': 'vendor-lwcharts',
  '@reduxjs/toolkit': 'vendor-redux',
  'react-redux': 'vendor-redux',
  'decimal.js-light': 'vendor-utils',
  'es-toolkit': 'vendor-utils',
  eventemitter3: 'vendor-utils',
  immer: 'vendor-redux',
  reselect: 'vendor-redux',
  'tiny-invariant': 'vendor-utils',
  'use-sync-external-store': 'vendor-react',
  // Markdown renderer dependencies that are not covered by prefix rules below.
  'react-markdown': 'vendor-markdown',
  unified: 'vendor-markdown',
  vfile: 'vendor-markdown',
  'remove-markdown': 'vendor-markdown',
  bail: 'vendor-markdown',
  'comma-separated-tokens': 'vendor-markdown',
  'decode-named-character-reference': 'vendor-markdown',
  devlop: 'vendor-markdown',
  'html-url-attributes': 'vendor-markdown',
  'property-information': 'vendor-markdown',
  'space-separated-tokens': 'vendor-markdown',
  'trim-lines': 'vendor-markdown',
  'vfile-message': 'vendor-markdown',
}

const vendorChunkByPackagePrefix: Array<[string, string]> = [
  ['d3-', 'vendor-recharts'],
  ['remark-', 'vendor-markdown'],
  ['micromark', 'vendor-markdown'],
  ['mdast-util-', 'vendor-markdown'],
  ['hast-util-', 'vendor-markdown'],
  ['unist-util-', 'vendor-markdown'],
]

const getVendorPackageName = (id: string): string | undefined => {
  const normalizedId = id.replace(/\\/g, '/')
  const marker = '/node_modules/'
  const markerIndex = normalizedId.lastIndexOf(marker)
  if (markerIndex === -1) {
    return undefined
  }

  const packagePath = normalizedId.slice(markerIndex + marker.length)
  const [firstSegment, secondSegment] = packagePath.split('/')
  if (!firstSegment) {
    return undefined
  }

  if (firstSegment.startsWith('@')) {
    return secondSegment ? `${firstSegment}/${secondSegment}` : undefined
  }

  return firstSegment
}

const getVendorChunkName = (id: string): string | undefined => {
  const packageName = getVendorPackageName(id)
  if (!packageName) {
    return undefined
  }

  return (
    vendorChunkByPackage[packageName]
    ?? vendorChunkByPackagePrefix.find(([prefix]) => packageName.startsWith(prefix))?.[1]
    ?? 'vendor'
  )
}

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  // VITE_API_TARGET 优先；否则默认连接本机后端。
  const apiTarget = env.VITE_API_TARGET || 'http://127.0.0.1:8000'
  return {
  define: {
    __APP_PACKAGE_VERSION__: JSON.stringify(packageJson.version ?? '0.0.0'),
    __APP_BUILD_TIME__: JSON.stringify(buildTime),
  },
  plugins: [
    {
      name: 'strip-same-origin-crossorigin',
      enforce: 'post',
      transformIndexHtml(html) {
        const withoutCrossorigin = html.replace(/\s+crossorigin(?==|\s|>)/g, '')
        const moduleScript = withoutCrossorigin.match(
          /<script type="module"[^>]*src="([^"]+)"[^>]*><\/script>/,
        )
        if (!moduleScript) {
          return withoutCrossorigin
        }
        const entry = moduleScript[1]
        const bootScript = `<script>
          (function () {
            function showBootError(error) {
              var root = document.getElementById('root');
              var message = error && (error.stack || error.message) ? (error.stack || error.message) : String(error || 'unknown error');
              if (root) {
                root.innerHTML = '<div style="padding:24px;font:14px -apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;color:#fca5a5;background:#111;min-height:100vh">' +
                  '<strong>应用启动失败</strong><pre style="white-space:pre-wrap;margin-top:12px">' +
                  message.replace(/[&<>]/g, function (char) { return char === '&' ? '&amp;' : char === '<' ? '&lt;' : '&gt;'; }) +
                  '</pre></div>';
              }
              console.error('Application boot failed', error);
            }
            function boot() {
              import(${JSON.stringify(entry)}).catch(showBootError);
            }
            if (document.readyState === 'loading') {
              document.addEventListener('DOMContentLoaded', boot, { once: true });
            } else {
              boot();
            }
          })();
        </script>`
        return withoutCrossorigin
          .replace(moduleScript[0], '')
          .replace('</body>', `${bootScript}</body>`)
      },
    },
    tailwindcss(),
    react({
      babel: {
        plugins: [['babel-plugin-react-compiler']],
      },
    }),
    process.env.CAPACITOR_BUILD ? null : VitePWA({ disable: true, 
      registerType: 'autoUpdate',
      includeAssets: ['vite.svg', 'stocks.index.json'],
      workbox: {
        skipWaiting: true,
        navigateFallbackDenylist: [/^\/api/],
        // 显式告诉 workbox 不要拦截 /api 请求，避免影响 SSE 流式输出
        runtimeCaching: [
          {
            urlPattern: /^\/api\//,
            handler: 'NetworkOnly',
            options: {
              backgroundSync: {
                name: 'api-queue',
                options: {
                  maxRetentionTime: 24 * 60 // 24 hours
                }
              }
            }
          }
        ]
      },
      manifest: {
        name: '甲乙每日股票',
        short_name: '甲乙每日股票',
        description: 'AI-driven stock analysis platform',
        theme_color: '#08080c',
        background_color: '#08080c',
        display: 'standalone',
        icons: [
          {
            src: '/vite.svg',
            sizes: '192x192',
            type: 'image/svg+xml'
          },
          {
            src: '/vite.svg',
            sizes: '512x512',
            type: 'image/svg+xml'
          }
        ]
      }
    }),
  ],
  server: {
    host: '0.0.0.0',  // 允许公网访问
    port: 5173,       // 默认端口
    proxy: {
      '/api': {
        target: apiTarget,
        changeOrigin: true,
        configure: (proxy) => {
          proxy.on('error', (err) => console.warn('[proxy error]', err.message));
          proxy.on('proxyReq', (_, req) => console.log('[proxy →]', req.url));
        },
      },
    },
  },
  build: {
    target: 'safari15',
    cssTarget: 'safari15',
    modulePreload: false,
    // 打包输出到项目根目录的 static 文件夹
    outDir: path.resolve(__dirname, '../../static'),
    emptyOutDir: true,
    sourcemap: true,
    rollupOptions: {
      output: {
        manualChunks: getVendorChunkName,
      },
    },
  },
  }
})
