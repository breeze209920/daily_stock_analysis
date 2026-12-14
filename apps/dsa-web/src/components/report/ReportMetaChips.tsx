import React, { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Sparkles } from 'lucide-react';
import type { ReportMeta } from '../../types/analysis';
import { formatDateTime } from '../../utils/format';
import { getMarketPhaseSummaryLabel, getPartialBarLabel } from '../../utils/marketPhase';
import { normalizeReportLanguage } from '../../utils/reportLanguage';
import { MULTI_DIMENSION_ASK_FLAG } from '../../utils/askStockPrompt';
import { resolveStockCategoryTag } from '../../utils/stockCategoryHelper';
import { stockCategoryApi } from '../../api/stockCategory';
import { callAuctionApi } from '../../api/callAuction';
import type { CallAuctionEvaluation } from '../../types/callAuction';
import type { StockCategoryItem, StockCategoryTag as StockCategoryTagType } from '../../types/stockCategory';
import { Badge } from '../common';
import { StockCategoryTag } from '../category/StockCategoryTag';
import { CallAuctionBadge } from '../auction/CallAuctionBadge';
import { uiText } from '../../i18n/translate';

interface ReportMetaChipsProps {
  /** 当前报告的元信息（沿用 ReportOverview 的同一份数据，不新增请求口径） */
  meta?: ReportMeta | null;
  className?: string;
  /** 报告页已展示实时行情时传 null，页眉用报告创建时间兜底 */
  timestampLabel?: string | null;
}

/**
 * 报告元信息 chip 组：市场阶段 / 分类 / 竞价 / 日线未完成 / 多维度问股 / 时间。
 *
 * 2026-10-18 从 `ReportOverview` 的标题区上提到中控台页眉「正在浏览」四按钮之后：
 * 这些是「看哪只票」的上下文，与页面级动作同层更顺手；报告卡片里只保留名称/代码/价格。
 * 分类与竞价仍走与「历史趋势」抽屉相同的接口，不新增数据源。
 * 「+ 入监控」不在这里重复：它只保留在预测面板标题栏，避免页眉与卡片两处重叠。
 */
export const ReportMetaChips: React.FC<ReportMetaChipsProps> = ({ meta, className = '', timestampLabel }) => {
  const navigate = useNavigate();

  const stockCode = (meta?.stockCode || '').trim();
  const stockName = (meta?.stockName || '').trim();
  const reportType = String(meta?.reportType || '');
  const isMarketReview = reportType === 'market_review' || stockCode === 'MARKET';
  const reportLanguage = normalizeReportLanguage(meta?.reportLanguage);

  const marketPhaseLabel = meta?.marketPhaseSummary
    ? getMarketPhaseSummaryLabel(meta.marketPhaseSummary, reportLanguage)
    : '';
  const partialBarLabel = meta?.marketPhaseSummary?.isPartialBar === true
    ? getPartialBarLabel(reportLanguage)
    : null;

  const [categoryTag, setCategoryTag] = useState<StockCategoryTagType | null>(null);
  const [categoryOptions, setCategoryOptions] = useState<StockCategoryItem[]>([]);
  const [auctionEval, setAuctionEval] = useState<CallAuctionEvaluation | null>(null);

  useEffect(() => {
    if (isMarketReview || !stockCode) {
      setCategoryTag(null);
      setAuctionEval(null);
      return;
    }
    let cancelled = false;
    stockCategoryApi.getCategories(true)
      .then((cats) => {
        if (!cancelled && Array.isArray(cats)) setCategoryOptions(cats);
      })
      .catch(() => {});
    stockCategoryApi.getBatchTags([stockCode])
      .then((tags) => {
        if (!cancelled && tags?.[stockCode]) setCategoryTag(tags[stockCode]);
      })
      .catch(() => {});
    callAuctionApi.getEvaluation(stockCode)
      .then((res) => {
        if (!cancelled && res) setAuctionEval(res);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [isMarketReview, stockCode]);

  const reportIndustry = (meta as unknown as Record<string, unknown>)?.industry;
  const resolvedCategoryTag = useMemo(
    () =>
      resolveStockCategoryTag({
        stockCode,
        stockName,
        industry: typeof reportIndustry === 'string' ? reportIndustry : undefined,
        categoryTag,
        categories: categoryOptions,
      }),
    [stockCode, stockName, reportIndustry, categoryTag, categoryOptions],
  );

  const createdAtLabel = timestampLabel ?? (meta?.createdAt ? formatDateTime(meta.createdAt) : null);

  const handleMultiDimensionAsk = () => {
    if (!stockCode) return;
    const params = new URLSearchParams({ stock: stockCode, auto: MULTI_DIMENSION_ASK_FLAG });
    if (stockName) params.set('name', stockName);
    navigate(`/chat?${params.toString()}`);
  };

  if (!stockCode && !stockName) return null;

  return (
    <div className={`flex flex-wrap items-center gap-1.5 ${className}`} data-testid="report-meta-chips">
      {marketPhaseLabel ? (
        <Badge variant="info" className="shrink-0 gap-1 text-caption shadow-none" aria-label={marketPhaseLabel}>
          {marketPhaseLabel}
        </Badge>
      ) : null}
      {!isMarketReview && resolvedCategoryTag ? (
        <StockCategoryTag
          tag={resolvedCategoryTag}
          stockCode={stockCode}
          stockName={stockName}
          editable={false}
          size="xs"
          className="shrink-0"
        />
      ) : null}
      {!isMarketReview && auctionEval ? (
        <CallAuctionBadge
          evaluation={auctionEval}
          stockCode={stockCode}
          size="xs"
          className="shrink-0"
        />
      ) : null}
      {partialBarLabel ? (
        <Badge variant="warning" className="shrink-0 text-caption shadow-none" aria-label={partialBarLabel}>
          {partialBarLabel}
        </Badge>
      ) : null}
      {!isMarketReview ? (
        <button
          onClick={handleMultiDimensionAsk}
          className="shrink-0 inline-flex items-center gap-1 rounded-md border border-primary/40 bg-primary/10 px-2 py-0.5 text-caption font-medium text-primary transition-colors hover:bg-primary/20"
          aria-label={uiText('auto.components.1932')}
        >
          <Sparkles className="h-3 w-3" />
          {uiText('auto.components.1932')}
        </button>
      ) : null}
      {createdAtLabel ? (
        <span className="shrink-0 text-caption text-muted-text">{createdAtLabel}</span>
      ) : null}
    </div>
  );
};

export default ReportMetaChips;
