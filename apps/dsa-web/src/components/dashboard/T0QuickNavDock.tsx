import React from 'react';
import { ChevronLeft, ChevronRight, Crosshair } from 'lucide-react';
import { Tooltip } from '../common';
import { areStockCodesEquivalent } from '../../utils/stockCode';
import { uiText } from '../../i18n/translate';

interface T0QuickNavDockProps {
  /** T+0 实时监控矩阵里的股票代码（按监控顺序） */
  codes: string[];
  /** 中控台当前正在看的股票代码 */
  currentCode?: string;
  /** 切换上一只 / 下一只监控个股（复用首页现有选股通道） */
  onSelectStock: (code: string) => void;
  /** 滚动定位到 T+0 实时监控矩阵 */
  onJumpToMatrix: () => void;
}

const navButtonClass =
  'flex h-6 w-6 items-center justify-center rounded-full text-muted-text transition-colors hover:bg-hover hover:text-foreground';

/**
 * T+0 快速定位浮标。
 * - 移动端（<lg）：只留「⌖ 定位到 T+0 实时监控矩阵」一枚圆钮，固定贴屏幕右下角（底栏上方 4.5rem）。
 *   上一只 / 下一只 / 数量不再出现在移动端——底部浮标行已整体收进页眉「更多」，
 *   这里再堆三个控件只会压住内容；
 * - 桌面端（lg）：保持右侧竖列最底格（bottom 1.25rem），⌖ / ‹ / › / 「x/N」全部保留。
 */
export const T0QuickNavDock: React.FC<T0QuickNavDockProps> = ({
  codes,
  currentCode,
  onSelectStock,
  onJumpToMatrix,
}) => {
  if (codes.length === 0) {
    return null;
  }

  const index = currentCode
    ? codes.findIndex((code) => areStockCodesEquivalent(code, currentCode))
    : -1;
  const prevCode = index === -1 ? codes[codes.length - 1] : codes[(index - 1 + codes.length) % codes.length];
  const nextCode = index === -1 ? codes[0] : codes[(index + 1) % codes.length];
  const position = index === -1 ? `${codes.length} 只` : `${index + 1}/${codes.length}`;

  return (
    <div className="fixed right-6 bottom-[calc(4.5rem+env(safe-area-inset-bottom))] z-[95] flex flex-col items-center gap-px rounded-full border border-border/60 bg-background/90 p-0.5 shadow-lg backdrop-blur-md lg:right-6 lg:bottom-[calc(1.25rem+env(safe-area-inset-bottom))]">
      <Tooltip content={uiText('auto.components.1157')} side="left">
        <button
          type="button"
          onClick={onJumpToMatrix}
          aria-label={uiText('auto.components.1157')}
          className="flex h-11 w-11 items-center justify-center rounded-full text-muted-text transition-colors hover:bg-hover hover:text-foreground lg:h-6 lg:w-6"
        >
          <Crosshair className="h-4 w-4 lg:h-3 lg:w-3" />
        </button>
      </Tooltip>
      {/* 切股与数量只在桌面竖列出现；移动端入口由页眉「更多」承担 */}
      <div className="hidden flex-col items-center gap-px lg:flex">
        <Tooltip content={uiText('auto.components.1158')} side="left">
          <button
            type="button"
            onClick={() => onSelectStock(prevCode)}
            aria-label={uiText('auto.components.1158')}
            className={navButtonClass}
          >
            <ChevronLeft className="h-3 w-3" />
          </button>
        </Tooltip>
        <Tooltip content={uiText('auto.components.1159')} side="left">
          <button
            type="button"
            onClick={() => onSelectStock(nextCode)}
            aria-label={uiText('auto.components.1159')}
            className={navButtonClass}
          >
            <ChevronRight className="h-3 w-3" />
          </button>
        </Tooltip>
        <span className="w-full py-0.5 text-center font-mono text-[9px] leading-none text-muted-text">
          {position}
        </span>
      </div>
    </div>
  );
};

export default T0QuickNavDock;
