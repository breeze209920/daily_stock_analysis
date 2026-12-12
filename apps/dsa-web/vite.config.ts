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
  // GitHub Pages 静态模式：仓库子路径部署，前端 apiClient 装配静态数据 adapter。
  // 注意：base 用字面量而非 env 读取——Windows/Git Bash 下 Vite 会把 env 里的
  // "/xxx/" 当相对路径 resolve 成本机盘符路径，导致产物引用到本机安装目录。
  // CI 与本地都用 vite.pages.config.ts（显式字面量 base），环境变量只控开关。
  const isStaticData = env.VITE_STATIC_DATA === '1'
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
    var CLEANED = 'dsa:sw-cleanup-at';
    function textOf(error) {
      return error && (error.stack || error.message) ? (error.stack || error.message) : String(error || 'unknown error');
    }
    function paint(title, message) {
      var root = document.getElementById('root');
      if (!root) { return; }
      root.innerHTML = '<div style="padding:24px;font:14px -apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;color:#fca5a5;background:#111;min-height:100vh">' +
        '<strong>' + title + '</strong><pre style="white-space:pre-wrap;margin-top:12px">' +
        message.replace(/[&<>]/g, function (char) { return char === '&' ? '&amp;' : char === '<' ? '&lt;' : '&gt;'; }) +
        '</pre>' +
        '<button type="button" onclick="location.reload()" style="margin-top:16px;padding:8px 14px;border:0;border-radius:6px;background:#dc2626;color:#fff;font:inherit;cursor:pointer">重新加载</button>' +
        '</div>';
    }
    var collected = [];
    function record(label, error) {
      collected.push(label + ': ' + textOf(error));
      console.error('[boot] ' + label, error);
    }
    window.addEventListener('error', function (event) { record('error', event.error || event.message); });
    window.addEventListener('unhandledrejection', function (event) { record('unhandledrejection', event.reason); });

    // ① 历史 PWA 缓存自救：仅当设备上确实残留 Service Worker 注册时才重新注册 /sw.js
    //    （sw.js 会自我注销 + 清空 caches + 重载所有客户端），避免对普通访客造成刷新循环。
    try {
      if ('serviceWorker' in navigator) {
        navigator.serviceWorker.getRegistrations().then(function (registrations) {
          if (!registrations.length) { return; }
          var stamp = 0;
          try { stamp = Number(localStorage.getItem(CLEANED) || '0'); } catch (e) { stamp = 0; }
          if (Date.now() - stamp < 60000) { return; }
          try { localStorage.setItem(CLEANED, String(Date.now())); } catch (e) {}
          navigator.serviceWorker.register('/sw.js', { updateViaCache: 'none' }).catch(function () {});
        }).catch(function () {});
      }
    } catch (e) { record('sw cleanup', e); }

    function boot() {
      import(${JSON.stringify(entry)}).catch(function (error) {
        record('import', error);
        paint('应用启动失败', collected.join('\\n\\n'));
      });
      // ② 设备侧兜底诊断：根节点 45s 仍为空（白页）才把现场画出来，便于手机端直接截图定位
      var waited = 0;
      var timer = window.setInterval(function () {
        waited += 2000;
        var root = document.getElementById('root');
        if ((root && root.childNodes.length > 0) || waited >= 45000) {
          window.clearInterval(timer);
          if (root && root.childNodes.length === 0) {
            paint('应用启动超时', (collected.length ? collected.join('\\n\\n') : '(未捕获到异常，可能是资源未加载或脚本被拦截)') + '\\n\\nUA: ' + navigator.userAgent);
          }
        }
      }, 2000);
    }
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', boot, { once: true });
    } else {
      boot();
    }
  })();
</script>`
        const modulePreload = `<link rel="modulepreload" href="${entry}">`
        return withoutCrossorigin
          .replace(moduleScript[0], '')
          .replace('</head>', `${modulePreload}\n</head>`)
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
      // 实时推理中枢的 WebSocket 同源代理：前端统一连 window.location.host/ws，
      // 由 Vite 转发到后端，保证 localhost / 局域网 IP 访问时也能带上会话 Cookie。
      '/ws': {
        target: apiTarget,
        ws: true,
        changeOrigin: true,
      },
    },
  },
  build: {
    target: 'safari15',
    cssTarget: 'safari15',
    // 入口的静态依赖（vendor 分包）由 HTML modulepreload 与入口并行拉取，
    // 避免慢链路上要等入口 JS 下载解析完才串行发现 vendor 分包。
    modulePreload: true,
    // Build into a staging directory. The publish script swaps index.html atomically
    // so a running build never empties the live static directory.
    outDir: path.resolve(__dirname, '../../static-stage'),
    emptyOutDir: true,
    // 生产环境不生成 source map：
    // 149 个 .map 共 15.88 MB（占构建产物 76%），既暴露未压缩源码，
    // 又拖慢跨境链路下载。源码调试走本地 dev server 或独立 source map 包。
    sourcemap: false,
    rollupOptions: {
      output: {
        manualChunks: getVendorChunkName,
      },
    },
  },
  }
})
