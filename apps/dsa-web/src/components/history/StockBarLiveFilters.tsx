import React from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import type { StockBarItem as StockBarItemType } from '../../types/analysis';
import { uiText } from '../../i18n/translate';

interface LiveWatchSummary {
  buyWindows: number;
  t0Signals: number;
  stopWarnings: number;
  buyItems: StockBarItemType[];
  t0Items: StockBarItemType[];
  stopItems: StockBarItemType[];
}

interface StockBarLiveFiltersProps {
  activeSignal: 'buy' | 't0' | 'stop' | null;
  setActiveSignal: React.Dispatch<React.SetStateAction<'buy' | 't0' | 'stop' | null>>;
  liveWatchSummary: LiveWatchSummary;
  renderBarItem: (item: StockBarItemType) => React.ReactNode;
  /**
   * 由父级容器统一提供边框/底色时置 true：只渲染内容，不再自带卡片外壳。
   * 个股栏把「实时盯盘」与「股票类别」合并成同一张筛选卡，避免了两个相邻浮块。
   */
  bare?: boolean;
}

export const StockBarLiveFilters: React.FC<StockBarLiveFiltersProps> = ({
  activeSignal,
  setActiveSignal,
  liveWatchSummary,
  renderBarItem,
  bare = false,
}) => {
  return (
    <div className={bare ? 'flex flex-col gap-2' : 'flex flex-col gap-2 rounded-lg border border-primary/15 bg-primary/[0.04] p-2'}>
      <div className="flex flex-wrap items-center gap-3 text-caption leading-none">
        <span
          className="flex items-center gap-1 font-bold text-primary/90"
          data-tooltip="按下一交易日预测 OHLC 判定买入时机 / 做T机会 / 触及止损；无可用预测四价的个股回落到实时行情"
        >
          <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse" />
          {uiText('auto.components.671')}
        </span>
        
        <button 
          type="button"
          onClick={() => setActiveSignal(prev => prev === 'buy' ? null : 'buy')}
          className={`flex items-center gap-1 px-2 py-1.5 rounded-md transition-all cursor-pointer ${activeSignal === 'buy' ? 'bg-danger/15 text-danger font-bold ring-1 ring-danger/30 shadow-sm' : 'text-muted-text hover:bg-hover hover:text-foreground'}`}
        >
          {uiText('auto.components.1538')}
          <span className={`font-mono font-bold ${liveWatchSummary.buyWindows > 0 ? (activeSignal === 'buy' ? 'text-danger' : 'text-danger') : ''}`}>{liveWatchSummary.buyWindows}</span>
        </button>

        <button 
          type="button"
          onClick={() => setActiveSignal(prev => prev === 't0' ? null : 't0')}
          className={`flex items-center gap-1 px-2 py-1.5 rounded-md transition-all cursor-pointer ${activeSignal === 't0' ? 'bg-amber-400/15 text-amber-500 font-bold ring-1 ring-amber-400/30 shadow-sm' : 'text-muted-text hover:bg-hover hover:text-foreground'}`}
        >
          {uiText('auto.components.1539')}
          <span className={`font-mono font-bold ${liveWatchSummary.t0Signals > 0 ? (activeSignal === 't0' ? 'text-amber-500' : 'text-amber-400') : ''}`}>{liveWatchSummary.t0Signals}</span>
        </button>

        <button 
          type="button"
          onClick={() => setActiveSignal(prev => prev === 'stop' ? null : 'stop')}
          className={`flex items-center gap-1 px-2 py-1.5 rounded-md transition-all cursor-pointer ${activeSignal === 'stop' ? 'bg-success/15 text-success font-bold ring-1 ring-success/30 shadow-sm' : 'text-muted-text hover:bg-hover hover:text-foreground'}`}
        >
          {uiText('auto.components.1540')}
          <span className={`font-mono font-bold ${liveWatchSummary.stopWarnings > 0 ? (activeSignal === 'stop' ? 'text-success' : 'text-success') : ''}`}>{liveWatchSummary.stopWarnings}</span>
        </button>
      </div>

      {/* 展开的卡片列表 */}
      <AnimatePresence>
        {activeSignal && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: 'auto', opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            className="overflow-hidden"
          >
            <div className="mt-2 space-y-2 border-t border-primary/10 pt-3 pb-1">
              {activeSignal === 'buy' && liveWatchSummary.buyItems.length > 0 ? liveWatchSummary.buyItems.map(renderBarItem) : null}
              {activeSignal === 't0' && liveWatchSummary.t0Items.length > 0 ? liveWatchSummary.t0Items.map(renderBarItem) : null}
              {activeSignal === 'stop' && liveWatchSummary.stopItems.length > 0 ? liveWatchSummary.stopItems.map(renderBarItem) : null}
              
              {(activeSignal === 'buy' && liveWatchSummary.buyItems.length === 0) || 
               (activeSignal === 't0' && liveWatchSummary.t0Items.length === 0) || 
               (activeSignal === 'stop' && liveWatchSummary.stopItems.length === 0) ? (
                <div className="text-center text-caption text-muted-text py-2 bg-background/40 rounded-lg">{uiText('auto.components.1541')}</div>
              ) : null}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
};
