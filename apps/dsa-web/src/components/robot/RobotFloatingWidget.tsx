import React, { useState, useEffect } from 'react';
import { motion, useDragControls } from 'framer-motion';
import { useRobotStore } from '../../stores/robotStore';
import { useStockPoolStore } from '../../stores/stockPoolStore';
import {
  Activity,
  Bot,
  ChevronUp,
  History,
  RefreshCw,
  Search,
  Trash2,
  X,
  Zap,
} from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import clsx from 'clsx';
import { wsClient } from '../../utils/wsClient';
import { setFloatingWidgetExpanded, subscribeFloatingCollapse, subscribeFloatingWidget } from '../../utils/floatingWidgetBus';
import { Tooltip } from '../common';
import { uiText } from '../../i18n/translate';

export const RobotFloatingWidget: React.FC = () => {
  const { 
    isWidgetVisible, 
    widgetOpacity, 
    setWidgetOpacity,
    robotStatus,
    setRobotStatus,
    latestMessage,
    messageHistory,
    addMessageToHistory,
    clearHistory,
    marketMood,
    activeTaskCount
  } = useRobotStore();
  const setWidgetExpanded = useRobotStore((state) => state.setWidgetExpanded);
  const navigate = useNavigate();
  const [isCollapsed, setIsCollapsed] = useState(true);
  const [showHistory, setShowHistory] = useState(false);
  const [quickInput, setQuickInput] = useState('');
  const dragControls = useDragControls();

  useEffect(() => {
    const unsubscribe = wsClient.subscribe((data) => {
      if (data.type === 'system_notification') {
        setIsCollapsed(false);
        setRobotStatus('alert');
        addMessageToHistory({
          content: data.content || '收到新通知',
          type: 'alert'
        });
        
        // 可选：几秒钟后恢复 idle 状态
        setTimeout(() => {
          setRobotStatus('idle');
        }, 10000);
      }
    });
    return unsubscribe;
  }, [setRobotStatus, addMessageToHistory]);

  // 展开态广播给右下角其它浮标（据此让位，避免被本面板遮住）
  useEffect(() => {
    setWidgetExpanded(!isCollapsed);
  }, [isCollapsed, setWidgetExpanded]);
  useEffect(() => () => setWidgetExpanded(false), [setWidgetExpanded]);

  // 移动端入口收进页眉「更多」菜单，这里只响应展开请求
  useEffect(() => subscribeFloatingWidget('robot', () => setIsCollapsed(false)), []);

  // 互斥展开：同一时刻只允许一个右下角浮窗处于展开态，避免互相覆盖
  useEffect(() => {
    setFloatingWidgetExpanded('robot', !isCollapsed);
  }, [isCollapsed]);
  useEffect(() => subscribeFloatingCollapse('robot', () => setIsCollapsed(true)), []);

  // 收起态不再渲染悬浮球，常驻入口已移至左侧导航栏（SidebarQuickActions）。
  if (!isWidgetVisible || isCollapsed) return null;

  return (
    <motion.div
      data-testid="robot-core-widget"
      drag
      dragListener={false}
      dragControls={dragControls}
      dragConstraints={{ left: 0, right: window.innerWidth - 80, top: 0, bottom: window.innerHeight - 80 }}
      initial={{ opacity: 0, scale: 0.8 }}
      animate={{ opacity: widgetOpacity, scale: 1 }}
      className="widget-panel-left widget-panel-left-sm fixed z-floating flex flex-col gap-2 transition-all overflow-y-auto rounded-2xl bg-white dark:bg-slate-900 p-4 shadow-2xl border border-white/20 dark:border-slate-700/50"
      style={{ touchAction: 'auto' }}
    >
          <div
            className="flex items-center justify-between cursor-grab active:cursor-grabbing pb-2 border-b border-white/20 dark:border-white/10"
            onPointerDown={(e) => dragControls.start(e)}
          >
            <div className="flex items-center gap-2">
              <div className="relative">
                <Bot className={clsx("w-6 h-6", 
                  robotStatus === 'alert' ? 'text-red-500 drop-shadow-[0_0_8px_rgba(239,68,68,0.8)]' : 
                  marketMood === 'bull' ? 'text-red-500 drop-shadow-[0_0_5px_rgba(239,68,68,0.5)]' :
                  marketMood === 'bear' ? 'text-green-500 drop-shadow-[0_0_5px_rgba(34,197,94,0.5)]' :
                  'text-blue-500 dark:text-blue-400 drop-shadow-[0_0_5px_rgba(59,130,246,0.5)]')} />
                {robotStatus === 'scanning' && (
                  <span className="absolute top-0 right-0 w-2 h-2 bg-green-400 rounded-full animate-ping" />
                )}
              </div>
              <span className="font-bold text-sm text-slate-800 dark:text-slate-100 drop-shadow-sm flex items-center gap-1">
                {uiText('auto.components.1974')}
                {activeTaskCount > 0 && (
                  <span className="text-microToken bg-blue-100 dark:bg-blue-900/50 text-blue-600 dark:text-blue-300 px-1.5 py-0.5 rounded-full ml-1">
                    {activeTaskCount} {uiText('auto.components.857')}
                  </span>
                )}
              </span>
            </div>
            
            <div 
              className="flex items-center gap-2"
              onPointerDown={(e) => e.stopPropagation()}
              onClick={(e) => e.stopPropagation()}
            >
              <input 
                type="range" 
                min="0.2" max="1" step="0.1" 
                value={widgetOpacity}
                onChange={(e) => setWidgetOpacity(parseFloat(e.target.value))}
                className="w-14 accent-blue-500 opacity-60 hover:opacity-100 transition-opacity"
                aria-label={uiText('auto.components.1345')}
              />
              <Tooltip content={uiText('auto.components.1398')} side="top">
                <button
                  type="button"
                  onClick={() => setIsCollapsed(true)}
                  aria-label={uiText('auto.components.1398')}
                  className="p-0.5 hover:bg-black/5 dark:hover:bg-white/10 rounded"
                >
                  <X className="w-4 h-4 text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-100" />
                </button>
              </Tooltip>
            </div>
          </div>
          
          <div className="text-sm font-medium text-slate-700 dark:text-slate-200 py-1 relative">
            <div className="flex items-start justify-between gap-2">
              <p className="flex items-start gap-2 flex-1">
                {robotStatus === 'scanning' ? <Activity className="w-4 h-4 mt-0.5 animate-spin text-green-500 shrink-0" /> : null}
                <span className="line-clamp-3 leading-tight text-xs">{latestMessage}</span>
              </p>
              <Tooltip content={uiText('auto.components.1975')} side="top">
                <button
                  type="button"
                  onClick={() => setShowHistory(!showHistory)}
                  aria-label={uiText('auto.components.1975')}
                  className="shrink-0 p-1 bg-slate-100 dark:bg-slate-800 rounded-full hover:bg-slate-200 dark:hover:bg-slate-700 transition-colors"
                >
                  {showHistory ? <ChevronUp className="w-3 h-3 text-slate-500" /> : <History className="w-3 h-3 text-slate-500" />}
                </button>
              </Tooltip>
            </div>

            {/* History Drawer */}
            {showHistory && (
              <motion.div 
                initial={{ height: 0, opacity: 0 }}
                animate={{ height: 'auto', opacity: 1 }}
                className="mt-3 max-h-40 overflow-y-auto pr-1 border-t border-slate-200 dark:border-slate-700 pt-2 flex flex-col gap-2 scrollbar-thin scrollbar-thumb-slate-300 dark:scrollbar-thumb-slate-600"
              >
                {messageHistory.length === 0 ? (
                  <div className="text-xs text-slate-400 text-center py-2">{uiText('auto.components.1976')}</div>
                ) : (
                  messageHistory.map(msg => (
                    <div key={msg.id} className="text-xs bg-slate-50 dark:bg-slate-800/50 p-2 rounded border border-slate-100 dark:border-slate-700">
                      <div className="text-slate-400 mb-1 flex justify-between">
                        <span className="text-caption">{msg.time}</span>
                      </div>
                      <div className="text-slate-600 dark:text-slate-300 leading-snug whitespace-pre-wrap">{msg.content}</div>
                    </div>
                  ))
                )}
              </motion.div>
            )}
          </div>

          {/* Quick Actions */}
          <div className="flex gap-1.5 overflow-x-auto pb-1 scrollbar-hide">
             <button 
               onClick={() => { setRobotStatus('scanning'); setTimeout(() => setRobotStatus('idle'), 2000); }}
               className="flex items-center gap-1 px-2 py-1 bg-blue-50 dark:bg-blue-900/30 hover:bg-blue-100 dark:hover:bg-blue-900/50 text-blue-600 dark:text-blue-300 rounded text-xs whitespace-nowrap transition-colors"
             >
               <RefreshCw className="w-3 h-3" /> {uiText('auto.components.1079')}
             </button>
             <button 
               onClick={() => { setRobotStatus('scanning'); setTimeout(() => setRobotStatus('idle'), 2000); }}
               className="flex items-center gap-1 px-2 py-1 bg-indigo-50 dark:bg-indigo-900/30 hover:bg-indigo-100 dark:hover:bg-indigo-900/50 text-indigo-600 dark:text-indigo-300 rounded text-xs whitespace-nowrap transition-colors"
             >
               <Zap className="w-3 h-3" /> {uiText('auto.components.1990')}
             </button>
             <button 
               onClick={clearHistory}
               className="flex items-center gap-1 px-2 py-1 bg-slate-50 dark:bg-slate-800 hover:bg-slate-100 dark:hover:bg-slate-700 text-slate-600 dark:text-slate-300 rounded text-xs whitespace-nowrap transition-colors ml-auto"
             >
               <Trash2 className="w-3 h-3" /> {uiText('auto.components.1991')}
             </button>
          </div>
          
          <button 
            onClick={() => navigate('/robot-dashboard')}
            className="w-full py-1.5 bg-gradient-to-r from-blue-600 to-indigo-600 hover:from-blue-500 hover:to-indigo-500 text-white shadow-md text-xs font-bold rounded-lg transition-all hover:shadow-blue-500/25 hover:-translate-y-0.5"
          >
            {uiText('auto.components.1992')}
          </button>

          {/* Quick Input */}
          <div className="relative mt-1">
            <input 
              type="text" 
              value={quickInput}
              onChange={(e) => setQuickInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && quickInput.trim()) {
                  const code = quickInput.trim();
                  // 走首页既有选股通道（原 /quote 路由不存在，是死链）：
                  // 已在历史报告里则直接打开，否则触发分析，完成后自动定位中控台
                  const pool = useStockPoolStore.getState();
                  pool.setQuery(code);
                  void pool.submitAnalysis({ stockCode: code });
                  pool.markConsoleNav();
                  setQuickInput('');
                  navigate('/');
                }
              }}
              placeholder={uiText('auto.components.1993')}
              className="w-full bg-slate-100 dark:bg-slate-800 border-none rounded-md text-xs px-3 py-1.5 pr-8 focus:ring-1 focus:ring-blue-500 outline-none text-slate-700 dark:text-slate-200 transition-shadow"
            />
            <Search className="w-3 h-3 text-slate-400 absolute right-2.5 top-1/2 -translate-y-1/2 cursor-pointer" />
          </div>
    </motion.div>
  );
};
