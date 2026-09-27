import React from 'react';
import { ChevronLeft, ChevronRight, Crosshair } from 'lucide-react';
import { Tooltip } from '../common';
import { areStockCodesEquivalent } from '../../utils/stockCode';
import { useRobotStore } from '../../stores/robotStore';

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
  // 甲乙智能助手浮标隐藏时，本浮标自动贴回最右侧，避免右侧留下突兀的空档
  const isAgentWidgetVisible = useRobotStore((state) => state.isWidgetVisible);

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
     * 位置：桌面端贴在「甲乙智能助手」浮标正下方（助手 4.5rem，本浮标 1.25rem）；
     * 移动端底部 4rem 是导航栏，无法再往下，改为与助手同一行、紧贴其左侧，同样不重叠；
     * 助手浮标隐藏时，移动端自动贴回最右侧，不留空档。
     * 尺寸：图标化紧凑版（原来带「T+0」文字最宽约 150px，现在约 106px）。
     */
    <div
      className={`fixed bottom-[calc(4.5rem+env(safe-area-inset-bottom))] ${
        isAgentWidgetVisible ? 'right-[4.5rem]' : 'right-3'
      } z-[95] flex items-center gap-px rounded-full border border-border/60 bg-background/90 p-0.5 shadow-lg backdrop-blur-md lg:bottom-[calc(1.25rem+env(safe-area-inset-bottom))] lg:right-6`}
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
      <span className="min-w-[2rem] text-center font-mono text-[9px] text-muted-text">{position}</span>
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
    </div>
  );
};

export default T0QuickNavDock;
