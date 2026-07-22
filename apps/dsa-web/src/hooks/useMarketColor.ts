/**
 * 抽象统一的红绿色彩体系。
 * 在A股中，红涨绿跌。此 hook 根据输入的值返回对应的 tailwind CSS class。
 */
export function useMarketColor() {
  const getMarketColor = (value: number | null | undefined, options?: { defaultColor?: string; bold?: boolean }): string => {
    const { defaultColor = 'text-secondary-text', bold = true } = options || {};
    
    if (value === null || value === undefined) {
      return defaultColor;
    }
    
    const boldClass = bold ? ' font-bold' : ' font-medium';
    
    if (value > 0) {
      return `text-red-500${boldClass}`; // 红色代表上涨
    } else if (value < 0) {
      return `text-emerald-500${boldClass}`; // 绿色代表下跌
    }
    
    return defaultColor; // 平盘
  };

  const getMarketSign = (value: number | null | undefined): string => {
    if (value === null || value === undefined) return '';
    return value > 0 ? '+' : '';
  };

  return { getMarketColor, getMarketSign };
}
