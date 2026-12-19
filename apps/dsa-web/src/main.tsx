import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import './ui-unified.css'
import App from './App.tsx'
import { ThemeProvider } from './components/theme/ThemeProvider'

// ── 屏蔽 Chrome 扩展消息通道关闭产生的噪音错误 ──
// 错误特征: "A listener indicated an asynchronous response by returning true,
//            but the message channel closed before a response was received"
// 来源: 浏览器扩展（如 AdBlock、React DevTools 等）内部通信，与本应用无关
if (typeof window !== 'undefined') {
  window.addEventListener('unhandledrejection', (event) => {
    const msg = (event.reason?.message ?? String(event.reason ?? '')).toLowerCase();
    if (
      msg.includes('message channel closed') ||
      msg.includes('listener indicated an asynchronous response') ||
      msg.includes('only the active worker can claim clients') ||
      msg.includes('invalidstateerror')
    ) {
      event.preventDefault();
      // 在一些浏览器中，即使 preventDefault 也可能会抛出到控制台
    }
  });

  // 拦截 console.error，防止因扩展抛出的未捕获 promise 打印红字
  const originalConsoleError = console.error;
  console.error = (...args: unknown[]) => {
    const msg = typeof args[0] === 'string' ? args[0].toLowerCase() : 
                (args[0] instanceof Error ? args[0].message.toLowerCase() : '');
    if (
      msg.includes('message channel closed') ||
      msg.includes('listener indicated an asynchronous response') ||
      msg.includes('only the active worker can claim clients') ||
      msg.includes('invalidstateerror')
    ) {
      return;
    }
    originalConsoleError.apply(console, args);
  };
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ThemeProvider>
      <App />
    </ThemeProvider>
  </StrictMode>,
)
