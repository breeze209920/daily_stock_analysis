import React, { useState } from 'react';
import { normalizeStockCode } from '../../utils/stockCode';
import { StockKLineDrawer } from './StockKLineDrawer';

interface KLineViewButtonProps {
  /** 股票代码（支持 SH600519 / 600519 / 600519.SH 等格式） */
  code: string;
  /** 股票名称（可选，用于抽屉标题） */
  name?: string | null;
  /** 按钮自定义样式类 */
  className?: string;
  /** 按钮文案，默认「K线」 */
  label?: string;
}

/**
 * 统一 K 线查看入口：与选股/历史趋势/做T盯盘共用同一套
 * StockKLineDrawer → MultiPeriodKLineChart → klineApi 数据链路，
 * 保证「盯盘 / 提醒提示 / 选股」各处 K 线图口径完全一致。
 */
export const KLineViewButton: React.FC<KLineViewButtonProps> = ({
  code,
  name,
  className,
  label = 'K线',
}) => {
  const [isOpen, setIsOpen] = useState(false);
  const normalized = normalizeStockCode(code || '');

  // 仅 A 股（6 位数字代码）提供 K 线入口；港股/美股/指数等暂不渲染
  if (!/^\d{6}$/.test(normalized)) {
    return null;
  }

  return (
    <>
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          setIsOpen(true);
        }}
        className={
          className ??
          'inline-flex items-center gap-1 rounded-md border border-border/40 px-1.5 py-0.5 text-xs font-medium text-secondary-text transition-colors hover:border-primary/40 hover:text-primary'
        }
        title={`查看 ${name || normalized} K线`}
      >
        {label}
      </button>
      <StockKLineDrawer
        isOpen={isOpen}
        onClose={() => setIsOpen(false)}
        stockCode={normalized}
        stockName={name || null}
      />
    </>
  );
};

export default KLineViewButton;
