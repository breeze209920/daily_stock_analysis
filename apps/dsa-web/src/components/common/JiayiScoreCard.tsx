import React from 'react';
import {
  JIAYI_DIMENSION_LABELS,
  JIAYI_DIMENSION_ORDER,
  type FourPrices,
  type JiayiFundamentals,
  type JiayiFusedPrediction,
  type JiayiPrediction,
  type JiayiRating,
  type JiayiScoreItem,
} from '../../api/jiayiScore';
import { cn } from '../../utils/cn';
import { formatDateTimeIntl } from '../../utils/format';
import { Info } from 'lucide-react';
import { Tooltip } from './Tooltip';
import { uiText } from '../../i18n/translate';

export interface JiayiScoreCardProps {
  /** 综合评分条目；为空时渲染「暂无综合评分」空态 */
  item?: JiayiScoreItem | null;
  /** 紧凑形态：仅一行「综合分 + 评级」，供表格单元格复用 */
  compact?: boolean;
  /** 快照数据时间（composite_meta.generated_at），用于展示新鲜度 */
  generatedAt?: string | null;
  /**
   * Kronos 模型（面板口径）四价：本卡四价来自本地确定性引擎（未入选评分池的全量兜底）时，
   * 渲染一张「四价口径对照」表——Kronos 面板为基准行、本地引擎为对照行，
   * 两套独立模型并列，收盘后可逐列与实际核对。
   * 本卡四价本身已是「Kronos 面板」口径时不渲染，避免同一套数字出现两遍。
   */
  kronosPrediction?: JiayiPrediction | null;
  /** 市场情绪、操作建议、趋势预测、核心洞察与长线方向概览。 */
  overviewSlot?: React.ReactNode;
  /** 实时预测摘要与动态研判。 */
  predictionSlot?: React.ReactNode;
  /** 与综合评分同属一张卡片的策略点位、量化信号等附加内容。 */
  auxiliarySlot?: React.ReactNode;
  className?: string;
}

/** A/B/C/D 评级配色：A=红（强）→ D=绿（偏弱），沿用 A 股红涨绿跌惯例 */
const RATING_TONE: Record<JiayiRating, string> = {
  A: 'border-danger/40 bg-danger/12 text-danger',
  B: 'border-amber-500/40 bg-amber-500/12 text-amber-500',
  C: 'border-sky-500/40 bg-sky-500/12 text-sky-500',
  D: 'border-success/40 bg-success/12 text-success',
};

const sourceLabel = (source?: JiayiPrediction['source']): string => (
  source === 'panel' ? 'Kronos 面板' : source === 'engine' ? '本地引擎' : '未知口径'
);

/**
 * 两行四价是否完全相同（同源）。公共池评分快照里的四价常是详情页早先生成的那份，
 * source 缺失时会显示成「未知口径兜底」，被误当作第二套独立模型渲染出两行相同数字。
 * 完全相同则对照无信息量，退化为单行，去掉「两套独立模型」的自相矛盾说明。
 */
export const fourPricesEqual = (a?: FourPrices | null, b?: FourPrices | null): boolean => {
  if (!a || !b) return false;
  const near = (x: number | null | undefined, y: number | null | undefined) => (
    x == null && y == null
      ? true
      : typeof x === 'number' && typeof y === 'number' && Number.isFinite(x) && Number.isFinite(y)
        ? Math.abs(x - y) < 0.005
        : false
  );
  return near(a.open, b.open) && near(a.high, b.high) && near(a.low, b.low) && near(a.close, b.close);
};

const fmtPrice = (value?: number | null): string => (
  typeof value === 'number' && Number.isFinite(value) ? value.toFixed(2) : '--'
);

/** 数值格式化：无效值统一显示 --（ROE/PE/PB/股息率/市值共用） */
const fmtNum = (value?: number | null): string => (
  typeof value === 'number' && Number.isFinite(value) ? value.toFixed(2) : '--'
);

/** ROE 报告期简写：2025-12-31 → 2025 年报（后端只下发年报口径） */
const roePeriodLabel = (reportDate?: string | null): string => {
  const text = (reportDate ?? '').trim();
  if (!text) return '年报';
  const year = text.slice(0, 4);
  return /^\d{4}$/.test(year) ? `${year} 年报` : text;
};

/** 数据来源可读化：把后端技术标识映射为中文来源名，便于悬停提示直接阅读 */
const SOURCE_LABELS: Record<string, string> = {
  tencent_quote: '腾讯行情',
  eastmoney_roe: '东财年报',
  mongo: '本地行情库',
  quote: '实时行情',
  proxy: '代理口径',
};

/** `tencent_quote+eastmoney_roe` → `腾讯行情 + 东财年报`；未知标识原样保留 */
const sourceText = (source?: string | null): string => {
  const raw = (source ?? '').trim();
  if (!raw) return '未知来源';
  return raw
    .split('+')
    .map((token) => SOURCE_LABELS[token.trim()] ?? token.trim())
    .join(' + ');
};

/** 按 token 过滤来源：PE/PB/股息率来自行情源，ROE 来自财报源，避免提示里张冠李戴 */
const sourceTextFor = (source: string | null | undefined, allow: string[]): string => {
  const raw = (source ?? '').trim();
  if (!raw) return '未知来源';
  const picked = raw
    .split('+')
    .map((token) => token.trim())
    .filter((token) => allow.includes(token));
  if (!picked.length) return sourceText(raw);
  return picked.map((token) => SOURCE_LABELS[token] ?? token).join(' + ');
};

/** 行情类指标（PE/PB/股息率）Tooltip：具体数值 + 口径 + 行情日期 + 数据来源 */
const quoteMetricTooltip = (
  label: string,
  valueText: string,
  caliber: string,
  fund: JiayiFundamentals,
): string => {
  const parts = [`${label}：${valueText}`, `口径：${caliber}`];
  if (fund.quoteDate) parts.push(`行情日期 ${fund.quoteDate}`);
  parts.push(`数据来源：${sourceTextFor(fund.source, ['tencent_quote', 'quote'])}`);
  return parts.join('；');
};

/** 结构化基本面 Tooltip：逐项列出指标 + 报告期 + 数据来源，保证评分输入可追溯 */
const fundamentalsTooltip = (fund: JiayiFundamentals): string => {
  const parts: string[] = [];
  if (fund.roe != null) parts.push(`ROE ${fmtNum(fund.roe)}%（${roePeriodLabel(fund.roeReportDate)}，加权）`);
  if (fund.roeReportDate) parts.push(`报告期 ${fund.roeReportDate}`);
  if (fund.pe != null) parts.push(`动态PE ${fmtNum(fund.pe)}`);
  if (fund.pb != null) parts.push(`PB ${fmtNum(fund.pb)}`);
  if (fund.dividendYield != null) parts.push(`股息率 ${fmtNum(fund.dividendYield)}%`);
  if (fund.marketCapYi != null) parts.push(`总市值 ${fmtNum(fund.marketCapYi)} 亿`);
  if (fund.quoteDate) parts.push(`行情日期 ${fund.quoteDate}`);
  if (fund.source) parts.push(`数据来源：${sourceText(fund.source)}`);
  return parts.join('；') || '暂无基本面明细';
};

/** 上行空间 = 预测最高 / 昨收 − 1（百分数）；缺少任一有效值时返回 null */
const upsidePct = (high?: number | null, prevClose?: number | null): number | null => (
  typeof high === 'number' && Number.isFinite(high) && typeof prevClose === 'number' && prevClose > 0
    ? (high / prevClose - 1) * 100
    : null
);

const fmtGeneratedAt = (value?: string | null): string =>
  formatDateTimeIntl(value, {
    locale: 'zh-CN',
    fields: {
      timeZone: 'Asia/Shanghai',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    },
    empty: '',
  });

/** 预测四价一行（开/高/低/收 + 口径）；无预测时显示缺失。 */
export const JiayiPredictionLine: React.FC<{
  prediction?: JiayiPrediction | null;
  compact?: boolean;
  /** 展示「上行空间 = 预测最高 / 昨收 − 1」（预测最高为融合口径、已按涨跌停裁剪） */
  showUpside?: boolean;
  /**
   * 打板行专用：只给「最高/最低」这组**幅度参考**，开/收移入悬停。
   * 打板场景判断的是「封板与否」这一离散事件（由涨停概率与连板晋级率给出），
   * 连续价格口径的「预测收盘」并排摆着容易被当成封板结论。
   */
  boardMode?: boolean;
  className?: string;
}> = ({ prediction, compact = false, showUpside = false, boardMode = false, className = '' }) => {
  if (!prediction) {
    return <span className={cn('text-caption text-muted-text', className)}>{uiText('auto.components.214')}</span>;
  }
  const cells: Array<[string, number | null]> = boardMode
    ? [['高', prediction.high], ['低', prediction.low]]
    : [
        ['开', prediction.open],
        ['高', prediction.high],
        ['低', prediction.low],
        ['收', prediction.close],
      ];
  const upside = upsidePct(prediction.high, prediction.prevClose);
  // 四价一组；上行空间 + 数据源一组。compact 时拆成两行，避免单行过宽把表格撑爆。
  const priceGroup = cells.map(([label, value]) => (
    <span key={label} className="whitespace-nowrap text-muted-text">
      {label}
      <b className="ml-0.5 font-bold text-foreground">{fmtPrice(value)}</b>
    </span>
  ));
  const metaGroup = (
    <>
      {boardMode ? (
        <Tooltip
          content={`幅度参考：开盘 ${fmtPrice(prediction.open)} · 收盘 ${fmtPrice(prediction.close)}（连续价格口径，不作封板依据）。${prediction.note}`}
        >
          <span className="whitespace-nowrap rounded border border-border/50 bg-background/60 px-1 py-px text-microToken font-medium text-muted-text">
            {uiText('auto.components.215')}
          </span>
        </Tooltip>
      ) : null}
      {showUpside && upside != null ? (
        <Tooltip
          content={`上行空间 = 预测最高 ${fmtPrice(prediction.high)} / 昨收 ${fmtPrice(prediction.prevClose)} − 1；四价为融合口径（Kronos 基准 + 多维市场/新闻修正），已按该股板块涨跌停裁剪到 [跌停, 涨停]，故不会出现物理上不可能的价位。模型对次日幅度信息量有限，不构成精度承诺。`}
        >
          <span className="whitespace-nowrap rounded border border-danger/40 bg-danger/10 px-1 py-px text-microToken font-medium text-danger">
            {uiText('auto.components.216')} {upside >= 0 ? '+' : ''}{upside.toFixed(2)}%
            <span className="ml-1 font-normal text-muted-text">{uiText('auto.components.217')}</span>
          </span>
        </Tooltip>
      ) : null}
      <span className="whitespace-nowrap rounded border border-border/50 bg-background/60 px-1 py-px text-microToken font-medium text-muted-text">
        {sourceLabel(prediction.source)}
      </span>
    </>
  );

  if (compact) {
    return (
      <span className={cn('inline-flex flex-col items-center gap-y-0.5 font-mono tabular-nums text-microToken', className)}>
        <span className="flex flex-wrap items-center justify-center gap-x-1.5">{priceGroup}</span>
        <span className="flex flex-wrap items-center justify-center gap-x-1">
          {metaGroup}
        </span>
      </span>
    );
  }

  return (
    <span
      className={cn(
        'inline-flex flex-wrap items-center gap-x-1.5 gap-y-0.5 font-mono tabular-nums text-labelToken',
        className,
      )}
    >
      {priceGroup}
      {metaGroup}
    </span>
  );
};

/** 对照表的四个价位列（顺序即展示顺序）。 */
const FOUR_PRICE_COLUMNS = ['开', '高', '低', '收'] as const;

/** 两套引擎口径的说明（悬停可见）：说清「本地引擎」与「Kronos 面板」不是同一套模型。 */
const FOUR_PRICE_CALIBER_TOOLTIP = [
  'Kronos 面板：Kronos 大模型的当日面板口径（按候选池批量生成，详情页按需实时推理），对照表里作为基准行。',
  '本地引擎：全市场确定性引擎口径，未入选评分池的个股用它给出四价兜底（锚定最近一个交易日的收盘价）。',
  '两套是互相独立的模型：同一交易日的开/高/低/收不会相同，收盘后可逐列与实际核对。',
].join('\n');

/**
 * 两套引擎的四价对照表：Kronos 面板为基准行，本卡自身的兜底口径为对照行。
 *
 * 未入选评分池的个股只有「全量四价」本地引擎档，此前是两条看不出关系的裸数字；
 * 并成一张表后，一眼能看出用的是哪套模型，收盘后也能按开/高/低/收逐列与实际核对。
 */
export const JiayiFourPriceCompare: React.FC<{
  /** 基准行：Kronos 面板（Kronos 大模型）口径四价 */
  kronos: FourPrices;
  /** 对照行：本卡自身口径的四价；缺省时只渲染基准行 */
  own?: FourPrices | null;
  /** 对照行标签；own 无 source 时用它（如融合自带的引擎侧） */
  ownLabel?: string;
  /** 相互辅助行：面板 ↔ 引擎融合四价（方案 D）；缺省时不渲染该行 */
  fused?: JiayiFusedPrediction | null;
  className?: string;
}> = ({ kronos, own, ownLabel, fused, className = '' }) => {
  const rows: Array<{ key: string; label: string; pricing: FourPrices; base: boolean; tag: string }> = [
    { key: 'kronos', label: 'Kronos 面板', pricing: kronos, base: true, tag: '基准' },
  ];
  if (own) {
    rows.push({
      key: 'own',
      label: ownLabel ?? (own.source ? sourceLabel(own.source) : '本地引擎'),
      pricing: own,
      base: false,
      tag: '兜底',
    });
  }
  if (fused) {
    rows.push({ key: 'fused', label: '相互辅助结果', pricing: fused, base: false, tag: '融合' });
  }
  return (
    <div
      data-testid="jiayi-kronos-compare"
      className={cn('mt-1 overflow-hidden rounded-md border border-border/40', className)}
    >
      <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 border-b border-border/40 bg-background/50 px-2 py-1 text-caption text-muted-text">
        <span className="font-medium text-foreground/80">{uiText('auto.components.218')}</span>
        <Tooltip content={FOUR_PRICE_CALIBER_TOOLTIP} className="min-w-0">
          <span className="inline-flex items-center gap-1">
            <Info className="h-3 w-3 shrink-0" />
            {uiText('auto.components.219')}
          </span>
        </Tooltip>
      </div>
      <table className="w-full border-collapse text-labelToken tabular-nums">
        <thead>
          <tr className="text-caption text-muted-text">
            <th scope="col" className="px-2 py-1 text-left font-medium">{uiText('auto.components.220')}</th>
            {FOUR_PRICE_COLUMNS.map((label) => (
              <th key={label} scope="col" className="px-2 py-1 text-right font-medium">{label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr
              key={row.key}
              data-testid={`jiayi-compare-row-${row.key}`}
              className={cn(
                'border-t border-border/30',
                row.base && 'bg-violet-500/[0.06]',
                row.key === 'fused' && 'bg-emerald-500/[0.06]',
              )}
            >
              <th scope="row" className="whitespace-nowrap px-2 py-1 text-left font-medium">
                <span
                  className={cn(
                    row.base ? 'text-violet-500' : row.key === 'fused' ? 'text-emerald-600' : 'text-muted-text',
                  )}
                >
                  {row.label}
                </span>
                <span
                  className={cn(
                    'ml-1 rounded border px-1 py-px text-microToken font-bold',
                    row.base
                      ? 'border-violet-500/30 bg-violet-500/10 text-violet-500'
                      : row.key === 'fused'
                        ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-600'
                        : 'border-border/50 bg-background/60 text-muted-text',
                  )}
                >
                  {row.tag}
                </span>
              </th>
              {[row.pricing.open, row.pricing.high, row.pricing.low, row.pricing.close].map(
                (value, index) => (
                  <td
                    key={FOUR_PRICE_COLUMNS[index]}
                    className="px-2 py-1 text-right font-mono font-semibold text-foreground"
                  >
                    {fmtPrice(value)}
                  </td>
                ),
              )}
            </tr>
          ))}
        </tbody>
      </table>
      {fused ? (
        <div
          data-testid="jiayi-compare-fused-note"
          className="border-t border-border/30 bg-background/40 px-2 py-1 text-caption text-muted-text"
        >
          {fused.consistency === 'aligned'
            ? `两档同向 · 按面板 ${Math.round(fused.panelWeight * 100)}% 加权平均`
            : `两档背离 ${fmtNum(fused.divergencePct)}% · 以面板为基准向引擎回拉 ${Math.round(
                fused.pullLambda * 100,
              )}%`}
          {fused.clipped ? ' ' + uiText('auto.components.221') : ''}
        </div>
      ) : null}
    </div>
  );
};

/**
 * ROE 单元格：供列表页「ROE」独立列复用（与详情页基本面块同源）。
 * 无值显示 --；悬停可追溯报告期与数据来源，保证评分输入可追溯。
 */
export const JiayiRoeCell: React.FC<{
  fundamentals?: JiayiFundamentals | null;
  className?: string;
}> = ({ fundamentals, className = '' }) => {
  const roe = fundamentals?.roe;
  if (!fundamentals || typeof roe !== 'number' || !Number.isFinite(roe)) {
    // 缺失态也给悬停提示，避免用户以为该列没有说明
    return (
      <Tooltip
        content={uiText('auto.components.222')}
        className={cn('justify-end', className)}
      >
        <span className="font-mono text-muted-text">--</span>
      </Tooltip>
    );
  }
  return (
    <Tooltip content={fundamentalsTooltip(fundamentals)} className={cn('justify-end', className)}>
      <span className={cn('font-mono font-semibold tabular-nums', roe < 0 ? 'text-amber-500' : 'text-foreground')}>
        {fmtNum(roe)}%
      </span>
    </Tooltip>
  );
};

export const JiayiScoreCard: React.FC<JiayiScoreCardProps> = ({
  item,
  compact = false,
  generatedAt,
  kronosPrediction,
  overviewSlot,
  predictionSlot,
  auxiliarySlot,
  className = '',
}) => {
  const overviewContent = overviewSlot ? (
    <div
      data-testid="jiayi-score-overview"
      className="mb-2 border-b border-border/40 pb-2"
    >
      {overviewSlot}
    </div>
  ) : null;
  const predictionContent = predictionSlot ? (
    <div
      data-testid="jiayi-score-prediction"
      className="mt-2 border-t border-border/40 pt-2"
    >
      {predictionSlot}
    </div>
  ) : null;
  const auxiliaryContent = auxiliarySlot ? (
    <div
      data-testid="jiayi-score-auxiliary"
      className="mt-2 border-t border-border/40 pt-2"
    >
      {auxiliarySlot}
    </div>
  ) : null;

  if (!item) {
    if (compact) {
      return <span className={cn('text-caption text-muted-text', className)}>{uiText('auto.components.223')}</span>;
    }
    return (
      <div
        data-testid="jiayi-score-card-empty"
        className={cn(
          'flex flex-col rounded-lg border border-dashed border-border/45 bg-background/30 px-2.5 py-2.5',
          className,
        )}
      >
        {overviewContent}
        <div className="flex items-center justify-center py-1 text-labelToken text-muted-text">{uiText('auto.components.223')}</div>
        {predictionContent}
        {auxiliaryContent}
      </div>
    );
  }

  const ratingTone = item.rating ? RATING_TONE[item.rating] : RATING_TONE.D;
  const missing = item.missingDimensions ?? [];
  const fundamentals = item.fundamentals ?? null;
  const predictionNote = item.prediction?.note?.trim() ?? '';
  const supplemental = item.scoreMode === 'full_four_price_supplement';
  const supplementTooltip = [
    '全量四价补评：',
    '使用现有确定性引擎四价与量化快照计算，未调用 Kronos。',
    item.scoreBasis?.quantSnapshotCovered === false
      ? '量化快照未覆盖该标的，综合分仅使用可用维度。'
      : '技术面、资金面与可推导的基本面代理均来自同一份量化快照。',
  ].join('');
  const rawClose = item.prediction?.rawClose ?? null;
  const shownClose = item.prediction?.close ?? null;
  // 原始收盘与展示收盘存在差异时，用「展示 / 原始」对照如实呈现（原始为未收缩输出）
  const rawCloseDiffers = rawClose != null && shownClose != null && Math.abs(rawClose - shownClose) >= 0.005;
  // 本卡四价不是 Kronos 面板口径（即本地引擎兜底）时，并排给出 Kronos 四价供对照。
  // 若条目自带「面板 ↔ 引擎相互辅助」融合（含两侧原始四价），则无条件渲染三行对照表。
  const fusedInfo = item.fusedPrediction ?? null;
  // 同源兜底（两行四价完全相同）时对照无意义：退化为单行，避免「两套独立模型」与相同数字自相矛盾。
  const sameSourceFourPrices = !fusedInfo
    && fourPricesEqual(kronosPrediction, item.prediction);
  const showKronosCompare =
    !sameSourceFourPrices
    && (fusedInfo != null || (kronosPrediction != null && item.prediction?.source !== 'panel'));

  if (compact) {
    return (
      <div className={cn('flex flex-col gap-0.5', className)}>
        <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
          <span className="font-mono text-smToken font-extrabold tabular-nums text-foreground">
            {item.compositeScore == null ? '--' : item.compositeScore.toFixed(1)}
          </span>
          <span className={cn('rounded border px-1 py-px text-microToken font-bold', ratingTone)}>
            {item.rating ?? '--'}
          </span>
          {item.ratingLabel ? (
            <span className="text-microToken text-muted-text">{item.ratingLabel}</span>
          ) : null}
          {supplemental ? (
            <Tooltip content={supplementTooltip} className="shrink-0">
              <span
                data-testid="jiayi-score-supplement"
                className="rounded border border-sky-500/35 bg-sky-500/10 px-1 py-px text-microToken font-semibold text-sky-500"
              >
                {uiText('auto.components.224')}
              </span>
            </Tooltip>
          ) : null}
          {predictionNote ? (
            <Tooltip content={predictionNote} className="shrink-0">
              <span className="rounded border border-border/50 bg-background/60 px-1 py-px text-microToken font-medium text-muted-text">
                {uiText('auto.components.220')}
              </span>
            </Tooltip>
          ) : null}
        </div>
      </div>
    );
  }

  const generatedText = fmtGeneratedAt(generatedAt);

  return (
    <div
      data-testid="jiayi-score-card"
      className={cn('rounded-lg border border-border/45 bg-background/35 px-2.5 py-2.5 shadow-sm', className)}
    >
      {overviewContent}
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="rounded-md border border-border/50 bg-background/60 px-1.5 py-0.5 text-caption font-bold text-muted-text">
          {item.compositeScore == null ? uiText('auto.components.225') : uiText('auto.components.226')}
        </span>
        {item.rating ? (
          <span className={cn('rounded-md border px-2 py-0.5 text-caption font-bold', ratingTone)}>
            {item.rating} · {item.ratingLabel || '—'}
          </span>
        ) : null}
        {supplemental ? (
          <Tooltip content={supplementTooltip}>
            <span
              data-testid="jiayi-score-supplement"
              className="rounded-md border border-sky-500/35 bg-sky-500/10 px-1.5 py-0.5 text-caption font-semibold text-sky-500"
            >
              {uiText('auto.components.227')}
            </span>
          </Tooltip>
        ) : null}
        {generatedText ? (
          <span className="text-caption text-muted-text">
            {uiText('auto.components.21')} <span className="font-mono font-semibold text-foreground/90">{generatedText}</span>
          </span>
        ) : null}
      </div>

      {item.compositeScore != null ? (
        <div className="mt-1.5 flex items-end gap-2">
          <span className="font-mono text-2xl font-extrabold leading-none tabular-nums text-foreground">
            {item.compositeScore.toFixed(1)}
          </span>
          <span className="pb-0.5 text-caption text-muted-text">{uiText('auto.components.228')}</span>
        </div>
      ) : (
        <div className="mt-1.5 flex flex-wrap items-center gap-1.5 rounded border border-border/35 bg-background/40 px-2 py-1 text-caption text-muted-text">
          <span className="rounded border border-sky-500/30 bg-sky-500/10 px-1.5 py-0.5 font-semibold text-sky-500">
            {uiText('auto.components.229')}
          </span>
          <span>{uiText('auto.components.230')}</span>
        </div>
      )}

      <div className="mt-1.5">
        {showKronosCompare ? (
          // 两套口径都在：并成一张对照表（Kronos 面板为基准行），别再摆两条裸数字。
          fusedInfo ? (
            // 融合自带两侧原始四价，直接用它渲染三行，不依赖外部传入的 Kronos 对照
            <JiayiFourPriceCompare
              kronos={fusedInfo.panel as FourPrices}
              own={fusedInfo.engine as FourPrices}
              ownLabel="本地引擎"
              fused={fusedInfo}
            />
          ) : (
            <JiayiFourPriceCompare kronos={kronosPrediction as JiayiPrediction} own={item.prediction} />
          )
        ) : (
          <JiayiPredictionLine prediction={item.prediction} />
        )}
        {predictionNote ? (
          <div className="mt-1 flex items-start gap-1 text-caption leading-snug text-muted-text">
            <span className="shrink-0 rounded border border-border/50 bg-background/60 px-1 py-px font-medium">
              {uiText('auto.components.220')}
            </span>
            <span>{predictionNote}</span>
          </div>
        ) : null}
        {rawCloseDiffers ? (
          <div className="mt-1 text-caption leading-snug text-muted-text">
            {uiText('auto.components.231')}{fmtPrice(shownClose)} / {fmtPrice(rawClose)}
            {uiText('auto.components.232')}
          </div>
        ) : null}
      </div>

      {fundamentals ? (
        <div className="mt-2 rounded-md border border-border/40 bg-background/40 px-2 py-1.5">
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-caption text-secondary-text">
            <span className="font-semibold text-muted-text">{uiText('auto.components.233')}</span>
            {fundamentals.roe != null ? (
              // 与列表页 ROE 列同源：悬停展示具体数值 + 报告期 + 数据来源 + 其它基本面指标
              <Tooltip content={fundamentalsTooltip(fundamentals)}>
                <span className="whitespace-nowrap">
                  ROE
                  <b
                    className={cn(
                      'ml-1 font-mono font-bold',
                      fundamentals.roe < 0 ? 'text-amber-500' : 'text-foreground',
                    )}
                  >
                    {fmtNum(fundamentals.roe)}%
                  </b>
                  <span className="ml-0.5 text-muted-text">({roePeriodLabel(fundamentals.roeReportDate)})</span>
                </span>
              </Tooltip>
            ) : null}
            {fundamentals.pe != null ? (
              // 与 ROE 同款悬停口径：具体数值 + 口径说明 + 数据来源
              <Tooltip
                content={quoteMetricTooltip(
                  uiText('auto.components.2479'),
                  fmtNum(fundamentals.pe),
                  uiText('auto.components.2480'),
                  fundamentals,
                )}
              >
                <span className="whitespace-nowrap">
                  {uiText('auto.components.234')}<b className="ml-1 font-mono font-bold text-foreground">{fmtNum(fundamentals.pe)}</b>
                </span>
              </Tooltip>
            ) : null}
            {fundamentals.pb != null ? (
              <Tooltip
                content={quoteMetricTooltip(
                  uiText('auto.components.2481'),
                  fmtNum(fundamentals.pb),
                  uiText('auto.components.2482'),
                  fundamentals,
                )}
              >
                <span className="whitespace-nowrap">
                  PB<b className="ml-1 font-mono font-bold text-foreground">{fmtNum(fundamentals.pb)}</b>
                </span>
              </Tooltip>
            ) : null}
            {fundamentals.dividendYield != null ? (
              <Tooltip
                content={quoteMetricTooltip(
                  uiText('auto.components.235'),
                  `${fmtNum(fundamentals.dividendYield)}%`,
                  uiText('auto.components.2483'),
                  fundamentals,
                )}
              >
                <span className="whitespace-nowrap">
                  {uiText('auto.components.235')}<b className="ml-1 font-mono font-bold text-foreground">{fmtNum(fundamentals.dividendYield)}%</b>
                </span>
              </Tooltip>
            ) : null}
            {fundamentals.marketCapYi != null ? (
              <span className="whitespace-nowrap">
                {uiText('auto.components.236')}<b className="ml-1 font-mono font-bold text-foreground">{fmtNum(fundamentals.marketCapYi)}</b>
                <span className="ml-0.5 text-muted-text">{uiText('auto.components.237')}</span>
              </span>
            ) : null}
            {fundamentals.source ? (
              <span className="whitespace-nowrap text-muted-text">{uiText('auto.components.238')}{sourceText(fundamentals.source)}</span>
            ) : null}
          </div>
        </div>
      ) : null}

      {item.compositeScore != null ? (
        <>
          <div className="mt-2 grid grid-cols-2 gap-1.5 sm:grid-cols-4">
            {JIAYI_DIMENSION_ORDER.map((key) => {
              const dimension = item.dimensions?.[key];
              const label = dimension?.label || JIAYI_DIMENSION_LABELS[key];
              const reasons = dimension?.reasons ?? [];
              const tooltipContent = reasons.length ? reasons.join('；') : uiText('auto.components.239');
              return (
                <div
                  key={key}
                  className="min-w-0 rounded-md border border-border/40 bg-background/40 px-2 py-1.5"
                >
                  <div className="flex items-center justify-between gap-1 text-caption text-muted-text">
                    <span>{label}</span>
                    <span className="font-mono">{uiText('auto.components.240')} {((dimension?.weight ?? 0) * 100).toFixed(0)}%</span>
                  </div>
                  <Tooltip content={tooltipContent} className="mt-0.5 w-full justify-start">
                    <span
                      className={cn(
                        'font-mono text-sm font-bold tabular-nums',
                        dimension?.score == null ? 'text-muted-text' : 'text-foreground',
                      )}
                    >
                      {dimension?.score == null ? '--' : dimension.score.toFixed(1)}
                    </span>
                  </Tooltip>
                  {dimension?.proxy ? (
                    <div className="text-microToken text-sky-500">{uiText('auto.components.241')}</div>
                  ) : null}
                </div>
              );
            })}
          </div>

          {missing.length > 0 ? (
            <div className="mt-1.5 text-caption leading-snug text-amber-500">
              {uiText('auto.components.242')}{missing.map((key) => JIAYI_DIMENSION_LABELS[key] ?? key).join('、')}
              {uiText('auto.components.243')}
            </div>
          ) : null}
        </>
      ) : null}
      {predictionContent}
      {auxiliaryContent}
    </div>
  );
};

export default JiayiScoreCard;
