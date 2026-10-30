import React, { useState, useEffect } from 'react';
import { motion } from 'framer-motion';
import { useRobotStore } from '../../stores/robotStore';
import { useSpiderSettingsStore } from '../../stores/spiderSettingsStore';
import { useStockPoolStore } from '../../stores/stockPoolStore';
import { useCrawlerStore } from '../../stores/crawlerStore';
import { useMobileDockRightClass } from '../../hooks/useMobileDockRightClass';
import {
  Activity,
  Bot,
  Bug,
  ChevronUp,
  Gauge,
  HeartPulse,
  History,
  RefreshCw,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Target,
  Trash2,
  X,
  Zap,
} from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import clsx from 'clsx';
import { wsClient } from '../../utils/wsClient';
import { subscribeFloatingWidget } from '../../utils/floatingWidgetBus';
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
  const spiderConfig = useSpiderSettingsStore((state) => state.config);
  const updateSpiderConfig = useSpiderSettingsStore((state) => state.updateConfig);
  const resetSpiderConfig = useSpiderSettingsStore((state) => state.resetConfig);
  const setWidgetExpanded = useRobotStore((state) => state.setWidgetExpanded);
  const activeStock = useCrawlerStore((state) => state.activeStock);
  const pageProgressByCode = useCrawlerStore((state) => state.pageProgressByCode);
  // 移动端横排补位：蜘蛛浮标关闭时本浮标顶到最右
  const mobileDockRight = useMobileDockRightClass('robot');
  const activeSnapshot = activeStock ? pageProgressByCode[activeStock] : null;
  const navigate = useNavigate();
  const [isCollapsed, setIsCollapsed] = useState(true);
  const [showHistory, setShowHistory] = useState(false);
  const [showCoreDebug, setShowCoreDebug] = useState(false);
  const [quickInput, setQuickInput] = useState('');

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

  // 展开态广播给右下角其它浮标（蜘蛛按钮据此让位，避免被本面板遮住）
  useEffect(() => {
    setWidgetExpanded(!isCollapsed);
  }, [isCollapsed, setWidgetExpanded]);
  useEffect(() => () => setWidgetExpanded(false), [setWidgetExpanded]);

  // 移动端入口收进页眉「更多」菜单，这里只响应展开请求
  useEffect(() => subscribeFloatingWidget('robot', () => setIsCollapsed(false)), []);

  if (!isWidgetVisible) return null;

  return (
    <motion.div
      data-testid="robot-core-widget"
      drag
      dragConstraints={{ left: 0, right: window.innerWidth - 80, top: 0, bottom: window.innerHeight - 80 }}
      initial={{ opacity: 0, scale: 0.8 }}
      animate={{ opacity: widgetOpacity, scale: 1 }}
      className={clsx(
        "fixed z-[100] flex flex-col gap-2 transition-all",
        isCollapsed && "max-lg:hidden",
        // 移动端（<lg）：右下角浮标改为底部横排（蜘蛛 / 助手 / 权重 / 今日优选 / T+0），
        // 统一贴底 4.5rem。助手固定排第 2 位；蜘蛛关闭时补到最右（right-6），避免横排右侧留空。
        // 桌面端（lg）：保持右侧竖列，助手在 T+0 浮标上方（7.75rem / 展开 8rem）。
        // 展开态高度上限必须「连底部偏移一起」算进 85vh，否则面板顶部会被顶出屏幕；
        // 故 max-height = 85vh - 底部偏移 - safe-area，配 overflow-y-auto 让超高内容可滚动。
        isCollapsed
          ? clsx(
              "bottom-[calc(4.5rem+env(safe-area-inset-bottom))] lg:bottom-[calc(7.75rem+env(safe-area-inset-bottom))] cursor-grab active:cursor-grabbing",
              mobileDockRight,
              "lg:right-6",
            )
          : "right-6 bottom-[calc(6.5rem+env(safe-area-inset-bottom))] lg:bottom-[calc(8rem+env(safe-area-inset-bottom))] w-72 max-h-[calc(85vh-6.5rem-env(safe-area-inset-bottom))] lg:max-h-[calc(85vh-8rem-env(safe-area-inset-bottom))] overflow-y-auto rounded-2xl bg-white dark:bg-slate-900 p-4 shadow-2xl border border-white/20 dark:border-slate-700/50"
      )}
      style={{ touchAction: 'none' }}
    >
      {isCollapsed ? (
        <Tooltip content={uiText('auto.components.1972')} side="top">
          <button
            type="button"
            onClick={() => setIsCollapsed(false)}
            className="group relative flex items-center justify-center w-9 h-9 rounded-full bg-slate-900/80 dark:bg-slate-800/80 backdrop-blur-md shadow-[0_4px_16px_rgba(0,0,0,0.25)] hover:bg-slate-700/80 active:bg-slate-950/90 transition-all duration-150 text-slate-300 hover:text-white border-0 outline-none select-none cursor-pointer"
            aria-label={uiText('auto.components.1973')}
          >
            <span
              className={clsx(
                "absolute top-1.5 right-1.5 w-1.5 h-1.5 rounded-full",
                robotStatus === 'alert' ? 'bg-rose-500 ring-2 ring-rose-500/20' :
                robotStatus === 'scanning' ? 'bg-sky-400' :
                'bg-emerald-400'
              )}
            />
            <Bot className="w-4 h-4 text-indigo-400 group-hover:text-indigo-300 transition-colors shrink-0" />
            {activeTaskCount > 0 && (
              <span className="absolute -top-1 -right-1 px-1 min-w-4 h-4 flex items-center justify-center rounded-full bg-indigo-500 text-white text-[9px] font-bold leading-none shadow-sm">
                {activeTaskCount}
              </span>
            )}
          </button>
        </Tooltip>
      ) : (
        <>
          <div className="flex items-center justify-between cursor-grab active:cursor-grabbing pb-2 border-b border-white/20 dark:border-white/10">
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
                  <span className="text-[9px] bg-blue-100 dark:bg-blue-900/50 text-blue-600 dark:text-blue-300 px-1.5 py-0.5 rounded-full ml-1">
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
                        <span className="text-[10px]">{msg.time}</span>
                      </div>
                      <div className="text-slate-600 dark:text-slate-300 leading-snug whitespace-pre-wrap">{msg.content}</div>
                    </div>
                  ))
                )}
              </motion.div>
            )}
          </div>

          <div className="rounded-lg border border-sky-500/20 bg-sky-500/5 px-2.5 py-2">
            <div className="flex items-center justify-between gap-3">
              <div className="flex min-w-0 items-center gap-1.5">
                <Bug className="h-3.5 w-3.5 shrink-0 text-sky-500" />
                <div className="min-w-0">
                  <div className="text-xs font-semibold text-slate-700 dark:text-slate-200">{uiText('auto.components.1977')}</div>
                  <div className="text-[9px] text-slate-500 dark:text-slate-400">
                    {uiText('auto.components.1978')}
                  </div>
                </div>
              </div>
              <div className="flex shrink-0 items-center gap-1">
                <button
                  type="button"
                  data-testid="robot-core-debug-toggle"
                  aria-expanded={showCoreDebug}
                  onClick={() => setShowCoreDebug((current) => !current)}
                  className="inline-flex h-6 w-6 items-center justify-center rounded border border-sky-500/20 text-sky-600 hover:bg-sky-500/10 dark:text-sky-400"
                  aria-label={uiText('auto.components.1979')}
                >
                  <SlidersHorizontal className="h-3 w-3" />
                </button>
                <span
                  data-testid="crawler-autonomous-status"
                  className="rounded border border-emerald-500/25 bg-emerald-500/10 px-1.5 py-0.5 text-[9px] font-semibold text-emerald-600 dark:text-emerald-400"
                >
                  {uiText('auto.components.1980')}
                </span>
              </div>
            </div>
          </div>

          {showCoreDebug ? (
            <motion.div
              data-testid="robot-core-debug-panel"
              initial={{ height: 0, opacity: 0 }}
              animate={{ height: 'auto', opacity: 1 }}
              className="overflow-hidden rounded-lg border border-border/70 bg-background/70"
              onPointerDown={(event) => event.stopPropagation()}
              onClick={(event) => event.stopPropagation()}
            >
              <div className="flex items-center justify-between border-b border-border/60 px-2.5 py-1.5">
                <span className="text-[10px] font-semibold text-foreground">{uiText('auto.components.1979')}</span>
                <button
                  type="button"
                  onClick={resetSpiderConfig}
                  className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[9px] text-muted-text hover:bg-muted hover:text-foreground"
                  aria-label={uiText('auto.components.1981')}
                >
                  <RotateCcw className="h-2.5 w-2.5" />
                  {uiText('auto.components.531')}
                </button>
              </div>
              <div className="space-y-2 p-2.5">
                <label className="grid grid-cols-[4.5rem_1fr_2.5rem] items-center gap-1.5 text-[9px] text-muted-text">
                  <span className="inline-flex items-center gap-1">
                    <Gauge className="h-3 w-3 text-sky-500" />
                    {uiText('auto.components.1982')}
                  </span>
                  <input
                    type="range"
                    min="16"
                    max="150"
                    step="2"
                    value={spiderConfig.crawlSpeed}
                    aria-label={uiText('auto.components.1983')}
                    onChange={(event) => updateSpiderConfig({ crawlSpeed: Number(event.target.value) })}
                    className="w-full accent-sky-500"
                  />
                  <span className="text-right font-mono text-foreground">{spiderConfig.crawlSpeed.toFixed(0)}</span>
                </label>
                <label className="grid grid-cols-[4.5rem_1fr_2.5rem] items-center gap-1.5 text-[9px] text-muted-text">
                  <span className="inline-flex items-center gap-1">
                    <Target className="h-3 w-3 text-fuchsia-500" />
                    {uiText('auto.components.1984')}
                  </span>
                  <input
                    type="range"
                    min="0.1"
                    max="1"
                    step="0.05"
                    value={spiderConfig.graspSensitivity}
                    aria-label={uiText('auto.components.1985')}
                    onChange={(event) => updateSpiderConfig({ graspSensitivity: Number(event.target.value) })}
                    className="w-full accent-fuchsia-500"
                  />
                  <span className="text-right font-mono text-foreground">
                    {(spiderConfig.graspSensitivity * 100).toFixed(0)}
                  </span>
                </label>
                <label className="grid grid-cols-[4.5rem_1fr_2.5rem] items-center gap-1.5 text-[9px] text-muted-text">
                  <span className="inline-flex items-center gap-1">
                    <HeartPulse className="h-3 w-3 text-rose-500" />
                    {uiText('auto.components.1986')}
                  </span>
                  <input
                    type="range"
                    min="36"
                    max="144"
                    step="2"
                    value={spiderConfig.heartbeatBpm}
                    aria-label={uiText('auto.components.1987')}
                    onChange={(event) => updateSpiderConfig({ heartbeatBpm: Number(event.target.value) })}
                    className="w-full accent-rose-500"
                  />
                  <span className="text-right font-mono text-foreground">{spiderConfig.heartbeatBpm.toFixed(0)}</span>
                </label>
                <div
                  data-testid="robot-core-auto-status"
                  className="flex items-center justify-between border-t border-border/60 pt-1.5 font-mono text-[9px] text-muted-text"
                >
                  <span className="inline-flex items-center gap-1">
                    <Activity className="h-2.5 w-2.5 text-emerald-500" />
                    {uiText('auto.components.1988')} {Math.round((activeSnapshot?.progress ?? 0) * 100)}%
                  </span>
                  <span>{uiText('auto.components.1989')} {activeSnapshot?.itemCount ?? 0} {uiText('auto.components.192')}</span>
                </div>
              </div>
            </motion.div>
          ) : null}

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
        </>
      )}
    </motion.div>
  );
};
