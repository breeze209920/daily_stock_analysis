import React from 'react';

/** 格式化下一交易日为「M月D日 周X」 */
const WEEKDAY_CN = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
function formatNextTradingDay(dateStr?: string): string {
  if (!dateStr) return '';
  const [y, m, d] = dateStr.split('-').map(Number);
  if (!y || !m || !d) return dateStr;
  return `${m}月${d}日 ${WEEKDAY_CN[new Date(y, m - 1, d).getDay()]}`;
}

export interface NextTradingDayAdviceProps {
  /** 直接交易动作（逢低买入/逢高抛出/观望）及其样式 */
  decisionSignal: { label: string; color: string; icon: string };
  /** 动作依据（胜率/资金/风险一句话） */
  decisionReason: string;
  /** 下一交易日 YYYY-MM-DD */
  nextTradingDate?: string;
  /** MA5 参数：当前价偏离 MA5 百分比（中性数据，不构成结论） */
  ma5BiasPct?: number | null;
  /** MA5 参数：连续跌破 MA5 天数 */
  consecutiveBelowMA5?: number;
  globalMarketImpact?: number;
  macroRiskAlignment?: number;
}

/**
 * 「下一交易日操盘建议 + MA5 参数」合并模块（单一卡片，不遮挡 K 线图）。
 *
 * 结构（单行强制展示，结果优先，参数为辅）：
 * 标题「下一交易日（M月D日 周X）建议」 + 唯一直接动作（逢低买入/逢高抛出/观望） +
 * 依据（含 MA5 参数与宏观，超宽截断） + AI 仅供参考。
 *
 * MA5 参数仅作为中性数据展示，不输出「可以入场/谨慎观望/禁止入场」等状态结论，
 * 避免与主结果冲突误导。
 */
export const NextTradingDayAdvice: React.FC<NextTradingDayAdviceProps> = React.memo(
  ({
    decisionSignal,
    decisionReason,
    nextTradingDate,
    ma5BiasPct,
    consecutiveBelowMA5 = 0,
    globalMarketImpact,
    macroRiskAlignment,
  }) => {
    const showMacro = Boolean(globalMarketImpact || macroRiskAlignment);
    const macroPct = (globalMarketImpact || 0) + (macroRiskAlignment || 0);

    // 依据 + MA5 参数 + 宏观 拼接为单行文本（超宽截断，不换行不增高）
    const detailText = [
      decisionReason,
      ma5BiasPct != null ? `偏MA5 ${ma5BiasPct >= 0 ? '+' : ''}${ma5BiasPct.toFixed(1)}%` : '',
      consecutiveBelowMA5 > 0 ? `连续破MA5 ${consecutiveBelowMA5}天` : '',
      showMacro ? `宏观 ${macroPct}%` : '',
    ].filter(Boolean).join(' · ');

    return (
      <div className="mx-3 mt-1.5 rounded-lg border border-primary/20 bg-card/60 px-2.5 py-1 flex items-center gap-1.5 overflow-hidden whitespace-nowrap text-[10px] sm:text-[11px] leading-tight">
        {/* 标题 */}
        <span className="shrink-0 font-semibold tracking-wide text-muted-text">
          下一交易日{nextTradingDate ? `（${formatNextTradingDay(nextTradingDate)}）` : ''}建议
        </span>

        {/* 主结果：唯一直接动作（低吸/高抛/观望） */}
        <span className={`shrink-0 inline-flex items-center gap-1 rounded-full border px-1.5 py-px font-bold ${decisionSignal.color}`}>
          <span className="text-sm leading-none">{decisionSignal.icon}</span>
          <span>{decisionSignal.label}</span>
        </span>

        {/* 依据 + MA5 参数 + 宏观（超宽截断，强制单行） */}
        <span className="min-w-0 flex-1 truncate text-muted-text">{detailText}</span>

        {/* 免责 */}
        <span className="shrink-0 opacity-60 text-muted-text">AI 仅供参考</span>
      </div>
    );
  },
);
NextTradingDayAdvice.displayName = 'NextTradingDayAdvice';
