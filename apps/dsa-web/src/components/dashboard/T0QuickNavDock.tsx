import React from 'react';
import { ChevronLeft, ChevronRight, Crosshair } from 'lucide-react';
import { Tooltip } from '../common';
import { areStockCodesEquivalent } from '../../utils/stockCode';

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
 * 右下角常驻的 T+0 快速定位浮标。
 * - ⌖ T+0：一键滚回实时监控矩阵，省掉长报告里的手动长滚；
 * - ‹ / ›：按监控矩阵顺序切换上一只 / 下一只股票，看完一只直接换下一只。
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
    /**
     * 位置：与宽屏一致，固定在右侧浮标竖列（right-6）的**最底格**，其余浮标依次向上排：
     *   桌面端 bottom 1.25rem（助手 7.75rem 在其上方，间隔 10px）；
     *   窄屏 bottom 4.5rem（底部 4rem 是 DOCK 导航栏，留 8px；助手 11rem 在其上方，间隔 10px）。
     * 曾有一版窄屏为避开助手而横向偏移到 right-[4.5rem]/right-3，结果脱离竖列、与其它浮标不在一条线上；
     * 现统一 right-6 同列竖排——助手是否可见都不再改变本浮标位置。
     * 排版：竖列（横排约 106px 宽改为一列），三个按钮在上、数量「x 只」在下，宽约 28px、高约 94px。
     */
    <div
      className="fixed right-6 bottom-[calc(4.5rem+env(safe-area-inset-bottom))] z-[95] flex flex-col items-center gap-px rounded-full border border-border/60 bg-background/90 p-0.5 shadow-lg backdrop-blur-md lg:bottom-[calc(1.25rem+env(safe-area-inset-bottom))]"
    >
      <Tooltip content="定位到 T+0 实时监控矩阵" side="left">
        <button
          type="button"
          onClick={onJumpToMatrix}
          aria-label="定位到 T+0 实时监控矩阵"
          className="flex h-6 w-6 items-center justify-center rounded-full text-muted-text transition-colors hover:bg-hover hover:text-foreground"
        >
          <Crosshair className="h-3 w-3" />
        </button>
      </Tooltip>
      <Tooltip content="上一只监控个股" side="left">
        <button
          type="button"
          onClick={() => onSelectStock(prevCode)}
          aria-label="上一只监控个股"
          className={navButtonClass}
        >
          <ChevronLeft className="h-3 w-3" />
        </button>
      </Tooltip>
      <Tooltip content="下一只监控个股" side="left">
        <button
          type="button"
          onClick={() => onSelectStock(nextCode)}
          aria-label="下一只监控个股"
          className={navButtonClass}
        >
          <ChevronRight className="h-3 w-3" />
        </button>
      </Tooltip>
      <span className="w-full py-0.5 text-center font-mono text-[9px] leading-none text-muted-text">{position}</span>
    </div>
  );
};

export default T0QuickNavDock;
