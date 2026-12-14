import React, { useEffect, useState, useRef } from 'react';

type LogEntry = {
  timestamp: string;
  level: 'log' | 'warn' | 'error';
  message: string;
};

export const DebugConsole: React.FC = () => {
  const [enabled, setEnabled] = useState(() => {
    if (import.meta.env.DEV) return true;
    if (typeof window === 'undefined') return false;
    try {
      return new URLSearchParams(window.location.search).get('debugConsole') === '1'
        || window.localStorage.getItem('dsa:debug-console') === '1';
    } catch {
      return false;
    }
  });
  const [isOpen, setIsOpen] = useState(false);
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!enabled) return undefined;

    const originalLog = console.log;
    const originalWarn = console.warn;
    const originalError = console.error;

    const addLog = (level: 'log' | 'warn' | 'error', args: any[]) => {
      const message = args.map(arg => {
        if (arg instanceof Error) return arg.stack || arg.message;
        if (typeof arg === 'object') {
          try {
            return JSON.stringify(arg, null, 2);
          } catch {
            return String(arg);
          }
        }
        return String(arg);
      }).join(' ');

      setLogs(prev => {
        const next = [...prev, {
          timestamp: new Date().toLocaleTimeString(),
          level,
          message,
        }];
        // Keep last 100 logs
        return next.length > 100 ? next.slice(next.length - 100) : next;
      });
    };

    console.log = (...args) => {
      addLog('log', args);
      originalLog.apply(console, args);
    };
    
    console.warn = (...args) => {
      addLog('warn', args);
      originalWarn.apply(console, args);
    };
    
    console.error = (...args) => {
      addLog('error', args);
      originalError.apply(console, args);
    };

    const handleWindowError = (event: ErrorEvent) => {
      addLog('error', ['[Window Error]', event.message, event.error]);
    };
    
    const handleUnhandledRejection = (event: PromiseRejectionEvent) => {
      addLog('error', ['[Unhandled Rejection]', event.reason]);
    };

    window.addEventListener('error', handleWindowError);
    window.addEventListener('unhandledrejection', handleUnhandledRejection);

    return () => {
      console.log = originalLog;
      console.warn = originalWarn;
      console.error = originalError;
      window.removeEventListener('error', handleWindowError);
      window.removeEventListener('unhandledrejection', handleUnhandledRejection);
    };
  }, [enabled]);

  useEffect(() => {
    const handleToggle = () => {
      setEnabled(true);
      setIsOpen(true);
    };
    window.addEventListener('toggle-debug-console', handleToggle);
    return () => window.removeEventListener('toggle-debug-console', handleToggle);
  }, []);

  useEffect(() => {
    if (isOpen && scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [logs, isOpen]);

  if (!enabled) return null;

  return (
    <>

      {isOpen && (
        <div style={{
          position: 'fixed',
          top: '5%',
          left: '5%',
          width: '90%',
          height: '90%',
          backgroundColor: '#1e1e1e',
          color: '#fff',
          zIndex: 10000,
          borderRadius: '8px',
          display: 'flex',
          flexDirection: 'column',
          boxShadow: '0 0 20px rgba(0,0,0,0.8)',
          fontFamily: 'monospace'
        }}>
          <div style={{ padding: '12px', borderBottom: '1px solid #444', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <strong>Debug Console</strong>
            <div>
              <button onClick={() => setLogs([])} style={{ marginRight: '12px', padding: '4px 8px', background: '#444', color: 'white', border: 'none', borderRadius: '4px' }}>Clear</button>
              <button onClick={() => setIsOpen(false)} style={{ padding: '4px 8px', background: '#d9534f', color: 'white', border: 'none', borderRadius: '4px' }}>Close</button>
            </div>
          </div>
          <div ref={scrollRef} style={{ flex: 1, overflowY: 'auto', padding: '12px' }}>
            {logs.map((log, i) => (
              <div key={`${log.timestamp}-${i}`} style={{
                marginBottom: '8px', 
                paddingBottom: '8px',
                borderBottom: '1px solid #333',
                color: log.level === 'error' ? '#ff6b6b' : log.level === 'warn' ? '#feca57' : '#c8d6e5',
                wordBreak: 'break-all',
                whiteSpace: 'pre-wrap'
              }}>
                <span style={{ color: '#888', marginRight: '8px', fontSize: 'var(--font-size-nano)' }}>[{log.timestamp}]</span>
                {log.message}
              </div>
            ))}
            {logs.length === 0 && <div style={{ color: '#666', textAlign: 'center', marginTop: '20px' }}>No logs yet</div>}
          </div>
        </div>
      )}
    </>
  );
};
