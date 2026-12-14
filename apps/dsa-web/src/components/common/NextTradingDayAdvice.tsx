import React from 'react';
import { ShieldCheck, ShieldAlert, Ban, Info } from 'lucide-react';
import { Tooltip } from './Tooltip';
import { uiText } from '../../i18n/translate';

/** 格式化下一交易日为「M月D日 周X」 */
const WEEKDAY_CN = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
function formatNextTradingDay(dateStr?: string): string {
  if (!dateStr) return '';
  const [y, m, d] = dateStr.split('-').map(Number);
  if (!y || !m || !d) return dateStr;
  return `${m}月${d}日 ${WEEKDAY_CN[new Date(y, m - 1, d).getDay()]}`;
}

export type EntryStatus = 'allowed' | 'forbidden' | 'caution';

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
  /** MA5 五规则入场状态（可入场/谨慎/禁止入场） */
  entryStatus?: EntryStatus | null;
  /** 入场状态原因 */
  entryReason?: string;
}

const ENTRY_META: Record<EntryStatus, { label: string; cls: string; icon: React.ReactNode }> = {
  allowed:   { label: '可入场', cls: 'border-green-500/30 bg-green-500/10 text-green-500', icon: <ShieldCheck className="h-3 w-3" /> },
  caution:   { label: '谨慎',   cls: 'border-amber-500/30 bg-amber-500/10 text-amber-500', icon: <ShieldAlert className="h-3 w-3" /> },
  forbidden: { label: '禁止入场', cls: 'border-red-500/30 bg-red-500/10 text-red-500', icon: <Ban className="h-3 w-3" /> },
};

// 主结果「非交易信号」中性徽标是否渲染。
// 2026-10-07 置 false：收敛为仅在 PredictionPanel 标题栏保留一处全局声明，
// 避免同一面板出现多个重复标签。decisionSignal / decisionReason 数据仍由调用方透传，未删除。
// 采用开关而非删除以保留回滚能力；置 true 即可恢复原徽标。
const SHOW_DECISION_SIGNAL_CHIP = false;

/**
 * 「下一交易日操盘建议 + MA5 参数 + 入场状态」合并模块（单一卡片，不遮挡 K 线图）。
 *
 * 结构（单行强制展示，结果优先，参数为辅）：
 * 标题「下一交易日（M月D日 周X）建议」 + 入场状态徽标 +
 * 依据（含 MA5 参数与宏观，超宽截断） + AI 仅供参考。
 * 注：原「唯一直接动作」徽标已于 2026-10-07 下线（见 SHOW_DECISION_SIGNAL_CHIP）。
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
    entryStatus,
    entryReason,
  }) => {
    const showMacro = Boolean(globalMarketImpact || macroRiskAlignment);
    const macroPct = (globalMarketImpact || 0) + (macroRiskAlignment || 0);
    const entryMeta = entryStatus ? ENTRY_META[entryStatus] : null;

    // 依据 + MA5 参数 + 宏观 拼接为单行文本（超宽截断，不换行不增高）
    const detailText = [
      decisionReason,
      entryReason ? `入场：${entryReason}` : '',
      ma5BiasPct != null ? `偏MA5 ${ma5BiasPct >= 0 ? '+' : ''}${ma5BiasPct.toFixed(1)}%` : '',
      consecutiveBelowMA5 > 0 ? `连续破MA5 ${consecutiveBelowMA5}天` : '',
      showMacro ? `宏观 ${macroPct}%` : '',
    ].filter(Boolean).join(' · ');

    return (
      <div className="mx-3 mt-1.5 rounded-lg border border-primary/20 bg-card/60 px-2.5 py-1 flex items-center gap-1.5 overflow-hidden whitespace-nowrap text-caption sm:text-labelToken leading-tight">
        {/* 标题 */}
        <span className="shrink-0 font-semibold tracking-wide text-muted-text">
          {uiText('auto.components.260')}{nextTradingDate ? `（${formatNextTradingDay(nextTradingDate)}）` : ''}{uiText('auto.components.374')}
        </span>

        {/* 主结果：中性「非交易信号」徽标（已下线：收敛至标题栏一处声明，见 SHOW_DECISION_SIGNAL_CHIP） */}
        {SHOW_DECISION_SIGNAL_CHIP && (
          <span className={`shrink-0 inline-flex items-center gap-1 rounded-full border px-1.5 py-px font-bold ${decisionSignal.color}`}>
            <span className="text-sm leading-none">{decisionSignal.icon}</span>
            <span>{decisionSignal.label}</span>
          </span>
        )}

        {/* 入场状态徽标（MA5 五规则） */}
        {entryMeta ? (
          <Tooltip content={entryReason || ''} className="shrink-0">
            <span
              className={`shrink-0 inline-flex items-center gap-1 rounded-full border px-1.5 py-px font-bold ${entryMeta.cls}`}
            >
              {entryMeta.icon}
              <span>{entryMeta.label}</span>
            </span>
          </Tooltip>
        ) : (
          <span className="shrink-0 inline-flex items-center gap-1 rounded-full border border-gray-500/30 bg-gray-500/10 px-1.5 py-px font-bold text-gray-400">
            <Info className="h-3 w-3" />
            <span>{uiText('auto.components.375')}</span>
          </span>
        )}

        {/* 依据 + MA5 参数 + 宏观（超宽截断，强制单行） */}
        <span className="min-w-0 flex-1 truncate text-muted-text">{detailText}</span>

        {/* 免责 */}
        <span className="shrink-0 opacity-60 text-muted-text">{uiText('auto.components.376')}</span>
      </div>
    );
  },
);
NextTradingDayAdvice.displayName = 'NextTradingDayAdvice';
