import type React from 'react';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Clipboard, FileText, Workflow } from 'lucide-react';
import { historyApi } from '../../api/history';
import { formatLocalDateTime } from '../../utils/format';
import { formatUiText, UI_TEXT } from '../../i18n/uiText';
import type {
  AnalysisReport,
  MarketReviewPayload,
  MarketReviewPayloadSection,
  ReportLanguage,
} from '../../types/analysis';
import { markdownToPlainText } from '../../utils/markdown';
import { getReportText, normalizeReportLanguage } from '../../utils/reportLanguage';
import { Card } from '../common';
import { Tooltip } from '../common/Tooltip';
import { ReportMarkdownBody } from './ReportMarkdownBody';
import { useMarketColor } from '../../hooks';
import { uiText } from '../../i18n/translate';

interface MarketReviewReportViewProps {
  report?: AnalysisReport;
  recordId?: number;
  content?: string;
  payload?: MarketReviewPayload | null;
  reportLanguage?: ReportLanguage;
  className?: string;
  onOpenRunFlow?: (recordId: number) => void;
}

type CopyType = 'markdown' | 'text';
type LoadedMarkdown = {
  recordId: number;
  content: string;
};
type LoadError = {
  recordId: number;
  message: string;
};
type MarketReviewSection = {
  id: string;
  title: string;
  content: string;
};
type StructuredMarketData = {
  id: string;
  title?: string;
  breadth?: MarketReviewPayload['breadth'];
  indices: NonNullable<MarketReviewPayload['indices']>;
  sectors?: MarketReviewPayload['sectors'];
  concepts?: MarketReviewPayload['concepts'];
};

const isMarketReviewPayload = (value: unknown): value is MarketReviewPayload =>
  Boolean(value && typeof value === 'object');

const TOP_HEADING_PATTERN = /^\s*#\s+(.+?)\s*(?:\n+|$)/;
const SECTION_HEADING_PATTERN = /^(#{2,3})\s+(.+?)\s*$/gm;

/**
 * 结构化卡已覆盖的章节标题关键词（包含匹配，不再要求精确相等，兼容「三、板块主线」、
 * 「主要指数表现」「Sector Rotation」这类带前后缀的标题）。
 * 刻意不收「概览 / Overview」：那是复盘开头的定性总述，与结构化数据不重复。
 */
const BREADTH_SECTION_TITLE_PATTERN = /盘面总览|盘面数据|盘面速览|市场总览|市场总结|市场宽度|涨跌家数|涨跌停|market breadth|market summary|market snapshot|advancers|decliners/i;
const INDICES_SECTION_TITLE_PATTERN = /指数结构|指数点评|指数概览|主要指数|指数表现|大盘指数|index structure|index commentary|index overview|major indices|index performance/i;
const RANKINGS_SECTION_TITLE_PATTERN = /板块主线|板块表现|板块轮动|行业板块|概念板块|热点解读|题材板块|sector highlights|sector performance|sector rotation|industry themes|concept themes/i;

/** Markdown 表格分隔行（`| --- | --- |`），用来区分“数据表章节”和纯定性正文 */
const MARKDOWN_TABLE_PATTERN = /\|\s*:?-{3,}:?\s*\|/;
const BREADTH_TABLE_MARKERS = [/上涨家数/, /下跌家数/, /涨停/, /跌停/, /成交额/, /advancers/i, /decliners/i, /limit up/i, /limit down/i, /turnover/i];

const normalizeMatchText = (value: string): string => value.replace(/\s+/g, '').toLowerCase();

const countMarkerHits = (text: string, markers: RegExp[]): number =>
  markers.reduce((hits, marker) => hits + (marker.test(text) ? 1 : 0), 0);

/** 章节正文里命中的结构化名称数量（指数 / 板块 / 概念名称），命中 2 个即视为重复 */
const countStructuredNameHits = (normalizedContent: string, names: Set<string>): number => {
  let hits = 0;
  for (const name of names) {
    if (normalizedContent.includes(name)) {
      hits += 1;
      if (hits >= 2) break;
    }
  }
  return hits;
};

const collectStructuredNames = (values: Array<string | undefined>): Set<string> =>
  new Set(
    values
      .filter((value): value is string => typeof value === 'string' && value.trim().length > 1)
      .map(normalizeMatchText),
  );

const normalizeHeading = (value: string): string =>
  value.trim().replace(/\s+/g, ' ').toLowerCase();

const stripTopHeading = (markdown: string, title?: string): string => {
  const match = markdown.match(TOP_HEADING_PATTERN);
  if (!match) {
    return markdown.trim();
  }

  const heading = normalizeHeading(match[1]);
  const reportTitle = normalizeHeading(title || '');
  const genericTitles = new Set([
    'market review',
    '大盘复盘',
    '大盘复盘详情',
    'a股市场复盘',
    'a 股市场复盘',
  ]);

  if (heading === reportTitle || genericTitles.has(heading)) {
    return markdown.slice(match[0].length).trim();
  }

  return markdown.trim();
};

const splitMarketReviewSections = (markdown: string): MarketReviewSection[] => {
  const matches = Array.from(markdown.matchAll(SECTION_HEADING_PATTERN));
  if (matches.length === 0) {
    return [{
      id: 'full-review',
      title: '复盘正文',
      content: markdown,
    }];
  }

  const intro = markdown.slice(0, matches[0].index).trim();
  const sections: MarketReviewSection[] = intro
    ? [{
        id: 'overview',
        title: '复盘概览',
        content: intro,
      }]
    : [];

  matches.forEach((match, index) => {
    const start = (match.index ?? 0) + match[0].length;
    const end = index + 1 < matches.length ? matches[index + 1].index ?? markdown.length : markdown.length;
    const title = match[2].trim();
    const content = markdown.slice(start, end).trim();
    if (!content) {
      return;
    }
    sections.push({
      id: `${index}-${normalizeHeading(title).replace(/[^a-z0-9\u4e00-\u9fa5]+/g, '-').replace(/^-|-$/g, '') || 'section'}`,
      title,
      content,
    });
  });

  return sections;
};

const getPayloadSections = (payload?: MarketReviewPayload | null): MarketReviewSection[] => {
  if (!payload) {
    return [];
  }

  if (payload.markets) {
    return Object.entries(payload.markets).flatMap(([region, marketPayload]) => {
      const marketTitle = marketPayload.title || region.toUpperCase();
      return getPayloadSections(marketPayload).map((section) => ({
        ...section,
        id: `${region}-${section.id}`,
        title: `${marketTitle} / ${section.title}`,
      }));
    });
  }

  const payloadTitle = normalizeHeading(payload.title || '');
  return (payload.sections || [])
    .filter((section: MarketReviewPayloadSection) => section.markdown?.trim())
    .filter((section: MarketReviewPayloadSection) => normalizeHeading(section.title || '') !== payloadTitle)
    .map((section, index) => ({
      id: `${section.key || index}-${normalizeHeading(section.title).replace(/[^a-z0-9\u4e00-\u9fa5]+/g, '-') || 'section'}`,
      title: section.title || 'Review',
      content: section.markdown,
    }));
};

const hasRankingRows = (rankings?: MarketReviewPayload['sectors']): boolean =>
  Boolean(rankings?.top?.length || rankings?.bottom?.length);

const hasStructuredMarketData = (payload?: MarketReviewPayload | null): boolean =>
  Boolean(payload?.breadth || payload?.indices?.length || hasRankingRows(payload?.sectors) || hasRankingRows(payload?.concepts));

const getStructuredMarketData = (payload?: MarketReviewPayload | null): StructuredMarketData[] => {
  if (!payload) {
    return [];
  }

  if (payload.markets) {
    return Object.entries(payload.markets)
      .filter(([, marketPayload]) => hasStructuredMarketData(marketPayload))
      .map(([region, marketPayload]) => ({
        id: region,
        title: marketPayload.title || region.toUpperCase(),
        breadth: marketPayload.breadth,
        indices: marketPayload.indices || [],
        sectors: marketPayload.sectors,
        concepts: marketPayload.concepts,
      }));
  }

  if (!hasStructuredMarketData(payload)) {
    return [];
  }

  return [{
    id: payload.region || 'market',
    title: payload.title,
    breadth: payload.breadth,
    indices: payload.indices || [],
    sectors: payload.sectors,
    concepts: payload.concepts,
  }];
};

const coerceFiniteNumber = (value: unknown): number | null => {
  if (typeof value === 'number') {
    return Number.isFinite(value) ? value : null;
  }

  if (typeof value === 'string' && value.trim()) {
    const normalizedValue = value.trim().replace(/,/g, '');
    const numericText = normalizedValue.endsWith('%')
      ? normalizedValue.slice(0, -1).trim()
      : normalizedValue;
    const parsed = Number(numericText);
    return Number.isFinite(parsed) ? parsed : null;
  }

  return null;
};

const formatMarketNumber = (value: unknown, options?: { zeroAsMissing?: boolean }): string => {
  const numericValue = coerceFiniteNumber(value);
  if (numericValue === null || (options?.zeroAsMissing && numericValue === 0)) {
    return '-';
  }
  return numericValue.toFixed(2);
};

const formatMarketCount = (value: unknown): string => {
  const numericValue = coerceFiniteNumber(value);
  return numericValue === null ? '-' : numericValue.toFixed(0);
};

const formatMarketAmount = (value: unknown, unit?: string): string => {
  const formattedValue = formatMarketNumber(value);
  if (formattedValue === '-') {
    return '-';
  }
  return unit ? `${formattedValue} ${unit}` : formattedValue;
};

const formatMarketPercent = (value: unknown): string => {
  const formattedValue = formatMarketNumber(value);
  return formattedValue === '-' ? '-' : `${formattedValue}%`;
};

const formatMarketHighLow = (high: unknown, low: unknown): string => {
  const highText = formatMarketNumber(high, { zeroAsMissing: true });
  const lowText = formatMarketNumber(low, { zeroAsMissing: true });
  return highText === '-' && lowText === '-' ? '-' : `${highText} / ${lowText}`;
};

const MARKET_REVIEW_TEXT: Record<ReportLanguage, {
  reviewSummary: string;
  noReviewSummary: string;
  noSentimentScore: string;
  rotationAndFunds: string;
  noRotationView: string;
  riskAndWatch: string;
  noRiskWatch: string;
  structuredMarketData: string;
  noBreadthData: string;
  advancers: string;
  decliners: string;
  limitUpDown: string;
  turnover: string;
  index: string;
  last: string;
  change: string;
  highLow: string;
  industryBoards: string;
  conceptBoards: string;
  leading: string;
  lagging: string;
}> = {
  zh: {
    reviewSummary: '复盘摘要',
    noReviewSummary: '暂无摘要',
    noSentimentScore: '暂无评分',
    rotationAndFunds: '轮动与资金',
    noRotationView: '暂无轮动观点',
    riskAndWatch: '风险与观察',
    noRiskWatch: '暂无观察重点',
    structuredMarketData: '结构化大盘数据',
    noBreadthData: '暂无数据',
    advancers: '上涨家数',
    decliners: '下跌家数',
    limitUpDown: '涨停/跌停',
    turnover: '成交额',
    index: '指数',
    last: '最新',
    change: '涨跌幅',
    highLow: '高/低',
    industryBoards: '行业板块',
    conceptBoards: '概念板块',
    leading: '领涨',
    lagging: '领跌',
  },
  en: {
    reviewSummary: 'Review Summary',
    noReviewSummary: 'No review summary yet',
    noSentimentScore: 'No score yet',
    rotationAndFunds: 'Rotation & Funds',
    noRotationView: 'No rotation view yet',
    riskAndWatch: 'Risks & Watchlist',
    noRiskWatch: 'No key observations yet',
    structuredMarketData: 'Structured Market Data',
    noBreadthData: 'No data',
    advancers: 'Advancers',
    decliners: 'Decliners',
    limitUpDown: 'Limit Up/Down',
    turnover: 'Turnover',
    index: 'Index',
    last: 'Last',
    change: 'Change',
    highLow: 'High/Low',
    industryBoards: 'Industry Sectors',
    conceptBoards: 'Concept Themes',
    leading: 'Leading',
    lagging: 'Lagging',
  },
  ko: {
    reviewSummary: '리뷰 요약',
    noReviewSummary: '요약 없음',
    noSentimentScore: '점수 없음',
    rotationAndFunds: '순환과 자금',
    noRotationView: '순환 관점 없음',
    riskAndWatch: '리스크와 관찰',
    noRiskWatch: '관찰 포인트 없음',
    structuredMarketData: '구조화 시장 데이터',
    noBreadthData: '데이터 없음',
    advancers: '상승 종목 수',
    decliners: '하락 종목 수',
    limitUpDown: '상한가/하한가',
    turnover: '거래대금',
    index: '지수',
    last: '현재',
    change: '등락률',
    highLow: '고가/저가',
    industryBoards: '업종 섹터',
    conceptBoards: '테마 섹터',
    leading: '강세',
    lagging: '약세',
  },
};

const formatRankingChange = (value: unknown): string => {
  const numeric = typeof value === 'number' ? value : Number(String(value ?? '').replace(/%$/, ''));
  if (!Number.isFinite(numeric)) {
    return '-';
  }
  const sign = numeric > 0 ? '+' : '';
  return `${sign}${numeric.toFixed(2)}%`;
};

const ACTION_BUTTON_CLASS =
  'home-surface-button flex h-8 w-8 items-center justify-center rounded-md text-secondary-text transition-colors hover:text-foreground disabled:opacity-50';

const CheckIcon: React.FC = () => (
  <svg className="h-4 w-4 text-success" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
  </svg>
);

type RankingRows = NonNullable<MarketReviewPayload['sectors']>['top'];
type MarketColorGetter = ReturnType<typeof useMarketColor>['getMarketColor'];

const RankingList: React.FC<{
  title: string;
  sideLabel: string;
  rows?: RankingRows;
  getMarketColor: MarketColorGetter;
}> = ({ title, sideLabel, rows, getMarketColor }) => {
  if (!rows?.length) {
    return null;
  }

  return (
    <div>
      <div className="mb-1 flex items-center justify-between gap-2 text-xs text-secondary-text">
        <span className="font-semibold">{title}</span>
        <span>{sideLabel}</span>
      </div>
      <ul className="space-y-0">
        {rows.slice(0, 5).map((item, index) => (
          <li key={`${item.name}-${index}`} className="flex items-center justify-between gap-3 text-smToken leading-4">
            <span className="min-w-0 truncate text-foreground">{item.name}</span>
            <span className={`shrink-0 font-mono ${getMarketColor(coerceFiniteNumber(item.changePct))}`}>
              {formatRankingChange(item.changePct)}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
};

const BoardGroup: React.FC<{
  title: string;
  rankings?: MarketReviewPayload['sectors'];
  leadingLabel: string;
  laggingLabel: string;
  getMarketColor: MarketColorGetter;
}> = ({ title, rankings, leadingLabel, laggingLabel, getMarketColor }) => {
  if (!hasRankingRows(rankings)) {
    return null;
  }

  return (
    <div className="space-y-2">
      <RankingList title={title} sideLabel={leadingLabel} rows={rankings?.top} getMarketColor={getMarketColor} />
      <RankingList title={title} sideLabel={laggingLabel} rows={rankings?.bottom} getMarketColor={getMarketColor} />
    </div>
  );
};


export const MarketReviewReportView: React.FC<MarketReviewReportViewProps> = ({
  report,
  recordId,
  content: providedContent,
  payload: providedPayload,
  reportLanguage = 'zh',
  className = '',
  onOpenRunFlow,
}) => {
  const normalizedReportLanguage = normalizeReportLanguage(reportLanguage);
  const text = getReportText(normalizedReportLanguage);
  const runFlowText = UI_TEXT[normalizedReportLanguage === 'ko' ? 'en' : normalizedReportLanguage];
  const marketReviewText = MARKET_REVIEW_TEXT[normalizedReportLanguage];
  const [loadedMarkdown, setLoadedMarkdown] = useState<LoadedMarkdown | null>(null);
  const [loadError, setLoadError] = useState<LoadError | null>(null);
  const [copiedType, setCopiedType] = useState<CopyType | null>(null);
  const summary = report?.summary;
  const meta = report?.meta;
  const contextPayload = report?.details?.contextSnapshot?.marketReviewPayload;
  const marketReviewPayload = providedPayload ?? (isMarketReviewPayload(contextPayload) ? contextPayload : null);
  const loadedContent = loadedMarkdown && loadedMarkdown.recordId === recordId ? loadedMarkdown.content : '';
  const content = providedContent ?? marketReviewPayload?.markdownReport ?? loadedContent;
  const error = loadError && loadError.recordId === recordId ? loadError.message : null;
  const hasStructuredContent = Boolean(marketReviewPayload?.sections?.length || marketReviewPayload?.markets);
  const isLoading = Boolean(recordId && !providedContent && !hasStructuredContent && loadedMarkdown?.recordId !== recordId && !error);
  const displayTitle = marketReviewPayload?.rootTitle || marketReviewPayload?.title || meta?.stockName || 'Market Review';
  const reviewSessionLabel = marketReviewPayload?.reviewSessionLabel
    || (marketReviewPayload?.reviewSession === 'post_close' ? '收盘后复盘' : '开盘前研判');
  const reviewCollectedAt = marketReviewPayload?.collectedAt;
  const structuredContent = useMemo(
    () => stripTopHeading(content, displayTitle),
    [content, displayTitle],
  );
  const sections = useMemo(() => {
    if (hasStructuredContent) {
      const payloadSections = getPayloadSections(marketReviewPayload);
      if (payloadSections.length > 0) {
        return payloadSections;
      }
    }
    const markdownContent = structuredContent || content || '';
    return splitMarketReviewSections(stripTopHeading(markdownContent, displayTitle));
  }, [hasStructuredContent, structuredContent, displayTitle, marketReviewPayload, content]);

  const structuredMarketData = useMemo(
    () => getStructuredMarketData(marketReviewPayload),
    [marketReviewPayload],
  );
  const showStructuredMarketTitles = Boolean(marketReviewPayload?.markets);

  // 结构化卡与原文是同一批数据的两种排版：单市场复盘里，「盘面总览 / 指数结构 / 板块主线」
  // 已被结构化卡完整覆盖，再渲染一遍只是把同一张表画两遍。先按标题词表剔除，
  // 标题不在词表内时再用表格内容（盘面指标 / 指数与板块名称）兜底识别；
  // 其余章节（资金情绪 / 消息催化 / 策略 / 风险）始终常显，不再折叠，读屏可一次读完。
  // 多市场 payload 的标题带市场前缀、覆盖度可能不一致，暂不在此剔除。
  const visibleSections = useMemo(() => {
    const reviewPayload = marketReviewPayload;
    if (!reviewPayload || reviewPayload.markets) {
      return sections;
    }
    const hasBreadth = Boolean(reviewPayload.breadth);
    const indexNames = collectStructuredNames((reviewPayload.indices || []).map((item) => item.name));
    const rankingNames = collectStructuredNames([
      ...(reviewPayload.sectors?.top || []).map((item) => item.name),
      ...(reviewPayload.sectors?.bottom || []).map((item) => item.name),
      ...(reviewPayload.concepts?.top || []).map((item) => item.name),
      ...(reviewPayload.concepts?.bottom || []).map((item) => item.name),
    ]);
    if (!hasBreadth && indexNames.size === 0 && rankingNames.size === 0) {
      return sections;
    }
    return sections.filter(({ title, content: sectionContent }) => {
      const normalizedTitle = normalizeHeading(title);
      if (hasBreadth && BREADTH_SECTION_TITLE_PATTERN.test(normalizedTitle)) return false;
      if (indexNames.size > 0 && INDICES_SECTION_TITLE_PATTERN.test(normalizedTitle)) return false;
      if (rankingNames.size > 0 && RANKINGS_SECTION_TITLE_PATTERN.test(normalizedTitle)) return false;

      // 标题不在词表里时退化为内容判断：只要是个数据表，且表里的盘面指标 / 指数名称 /
      // 板块名称已经在结构化卡里出现过，就认定是同一份数据的重复排版。
      if (!MARKDOWN_TABLE_PATTERN.test(sectionContent)) return true;
      if (hasBreadth && countMarkerHits(sectionContent, BREADTH_TABLE_MARKERS) >= 2) return false;
      const normalizedContent = normalizeMatchText(sectionContent);
      if (countStructuredNameHits(normalizedContent, indexNames) >= 2) return false;
      if (countStructuredNameHits(normalizedContent, rankingNames) >= 2) return false;
      return true;
    });
  }, [marketReviewPayload, sections]);

  const { getMarketColor } = useMarketColor();
  const canOpenRunFlow = recordId !== undefined && onOpenRunFlow;

  useEffect(() => {
    if (!recordId || providedContent || hasStructuredContent) {
      return undefined;
    }

    let isMounted = true;

    historyApi.getMarkdown(recordId)
      .then((markdownContent) => {
        if (isMounted) {
          setLoadedMarkdown({ recordId, content: markdownContent });
          setLoadError(null);
        }
      })
      .catch((err: unknown) => {
        if (isMounted) {
          setLoadError({
            recordId,
            message: err instanceof Error ? err.message : text.loadReportFailed,
          });
        }
      });

    return () => {
      isMounted = false;
    };
  }, [hasStructuredContent, providedContent, recordId, text.loadReportFailed]);

  const handleCopy = useCallback(async (type: CopyType) => {
    if (!content) {
      return;
    }
    try {
      const value = type === 'markdown' ? content : markdownToPlainText(content);
      await navigator.clipboard.writeText(value);
      setCopiedType(type);
      window.setTimeout(() => setCopiedType(null), 2000);
    } catch (err) {
      console.error('Copy failed:', err);
    }
  }, [content]);

  /** 摘要字段可能带 markdown 标题/引用块，直接渲染会露出 `#`、`>` 并撑高卡片 */
  const toSummaryText = useCallback((value?: string) => {
    let plain = markdownToPlainText(value || '')
      .replace(/\s*#{1,6}\s*/g, ' ')
      .replace(/\s+/g, ' ')
      .trim();
    // 模型常写成「标题 > 摘要」，取引用块后的最后一段作为摘要正文
    const quoted = plain.split(/\s>\s/).pop()?.trim();
    if (quoted) {
      plain = quoted;
    }
    const title = displayTitle.replace(/\s+/g, ' ').trim();
    if (plain.startsWith(title)) {
      const rest = plain.slice(title.length);
      // 只有标题后面紧跟分隔符时才认为是「标题回显」，避免把「大盘复盘摘要」误截成「摘要」
      if (/^[\s:：>-]/.test(rest)) {
        plain = rest.replace(/^[\s:：>-]+/, '').trim();
      }
    }
    return plain && plain !== title ? plain : '';
  }, [displayTitle]);

  const insightCards = useMemo(() => [
    {
      label: marketReviewText.reviewSummary,
      value: toSummaryText(summary?.analysisSummary) || marketReviewText.noReviewSummary,
    },
    {
      label: text.marketSentiment,
      value: summary?.sentimentScore !== undefined
        ? `${summary.sentimentScore} / 100`
        : marketReviewText.noSentimentScore,
    },
    {
      label: marketReviewText.rotationAndFunds,
      value: toSummaryText(summary?.operationAdvice) || marketReviewText.noRotationView,
    },
    {
      label: marketReviewText.riskAndWatch,
      value: toSummaryText(summary?.trendPrediction) || marketReviewText.noRiskWatch,
    },
  ], [marketReviewText, summary, text.marketSentiment, toSummaryText]);

  const sectionBlocks = visibleSections.map(({ id, title, content: sectionContent }) => (
    <section key={id} className="mb-3 break-inside-avoid space-y-1 text-left last:mb-0">
      <h3 className="text-sm font-semibold text-foreground">{title}</h3>
      <ReportMarkdownBody content={sectionContent} className="market-review-markdown" />
    </section>
  ));

  return (
    <div className={`space-y-2 pb-2 ${className}`}>
      <Card variant="bordered" padding="sm" className="text-left">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
          <div className="min-w-0">
            <h2 className="text-lg font-bold leading-tight text-foreground sm:text-xl">
              {displayTitle}
            </h2>
            {meta?.stockCode || meta?.createdAt || marketReviewPayload?.reviewSession ? (
              <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted-text">
                {marketReviewPayload?.reviewSession ? (
                  <Tooltip
                    content={reviewCollectedAt ? `采集时间: ${formatLocalDateTime(reviewCollectedAt)}` : ''}
                  >
                    <span
                      data-testid="market-review-session-badge"
                      className={`inline-flex items-center rounded px-1.5 py-0.5 font-semibold ${
                        marketReviewPayload.reviewSession === 'post_close'
                          ? 'bg-success/10 text-success'
                          : 'bg-secondary/10 text-secondary-text'
                      }`}
                    >
                      {reviewSessionLabel}
                    </span>
                  </Tooltip>
                ) : null}
                {meta?.stockCode ? <span className="font-mono">{meta.stockCode}</span> : null}
                {meta?.createdAt ? <span>{formatLocalDateTime(meta.createdAt)}</span> : null}
              </div>
            ) : null}
          </div>

          <div className="flex shrink-0 items-center gap-1.5">
            {canOpenRunFlow ? (
              <Tooltip content={runFlowText['runFlow.open']}>
                <span className="inline-flex">
                  <button
                    type="button"
                    onClick={() => onOpenRunFlow(recordId)}
                    className={ACTION_BUTTON_CLASS}
                    aria-label={formatUiText(runFlowText['runFlow.openHistoryAria'], { recordId })}
                  >
                    <Workflow className="h-4 w-4" aria-hidden="true" />
                  </button>
                </span>
              </Tooltip>
            ) : null}
            <Tooltip content={text.copyMarkdownSource}>
              <span className="inline-flex">
                <button
                  type="button"
                  onClick={() => void handleCopy('markdown')}
                  disabled={isLoading || !content || copiedType !== null}
                  className={ACTION_BUTTON_CLASS}
                  aria-label={text.copyMarkdownSource}
                >
                  {copiedType === 'markdown' ? <CheckIcon /> : <Clipboard className="h-4 w-4" aria-hidden="true" />}
                </button>
              </span>
            </Tooltip>
            <Tooltip content={text.copyPlainText}>
              <span className="inline-flex">
                <button
                  type="button"
                  onClick={() => void handleCopy('text')}
                  disabled={isLoading || !content || copiedType !== null}
                  className={ACTION_BUTTON_CLASS}
                  aria-label={text.copyPlainText}
                >
                  {copiedType === 'text' ? <CheckIcon /> : <FileText className="h-4 w-4" aria-hidden="true" />}
                </button>
              </span>
            </Tooltip>
          </div>
        </div>
      </Card>

      {summary ? (
        <div className="grid grid-cols-1 gap-2 md:grid-cols-2 xl:grid-cols-4">
          {insightCards.map(({ label, value }) => (
            <Card key={label} variant="bordered" padding="sm" className="text-left">
              <p className="label-uppercase">{label}</p>
              <p className="mt-0.5 line-clamp-2 text-smToken leading-5 text-foreground">{value}</p>
            </Card>
          ))}
        </div>
      ) : null}

      {structuredMarketData.length > 0 ? (
        <Card variant="bordered" padding="sm" className="text-left">
          <h3 className="text-sm font-semibold text-foreground">{marketReviewText.structuredMarketData}</h3>
          <div className="mt-2 space-y-2">
            {structuredMarketData.map((marketData) => {
              const boardTypes = [
                {
                  key: 'sectors' as const,
                  title: marketReviewText.industryBoards,
                  rankings: marketData.sectors,
                },
                {
                  key: 'concepts' as const,
                  title: marketReviewText.conceptBoards,
                  rankings: marketData.concepts,
                },
              ].filter(({ rankings }) => hasRankingRows(rankings));

              return (
                <div key={marketData.id} className="space-y-2">
                  {showStructuredMarketTitles ? (
                    <h4 className="text-xs font-semibold uppercase tracking-wider text-secondary-text">{marketData.title}</h4>
                  ) : null}
                  <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
                    <div className="space-y-2">
                      {marketData.breadth ? (
                        <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
                          <div>
                            <p className="label-uppercase">{marketReviewText.advancers}</p>
                            <p className={`mt-0.5 text-sm font-semibold ${getMarketColor(1, { defaultColor: 'text-foreground' })}`}>
                              {formatMarketCount(marketData.breadth.upCount)}
                            </p>
                          </div>
                          <div>
                            <p className="label-uppercase">{marketReviewText.decliners}</p>
                            <p className={`mt-0.5 text-sm font-semibold ${getMarketColor(-1, { defaultColor: 'text-foreground' })}`}>
                              {formatMarketCount(marketData.breadth.downCount)}
                            </p>
                          </div>
                          <div>
                            <p className="label-uppercase">{marketReviewText.limitUpDown}</p>
                            <p className="mt-0.5 text-sm font-semibold">
                              <span className={getMarketColor(1)}>{formatMarketCount(marketData.breadth.limitUpCount)}</span>
                              <span className="mx-1 text-muted-text">/</span>
                              <span className={getMarketColor(-1)}>{formatMarketCount(marketData.breadth.limitDownCount)}</span>
                            </p>
                          </div>
                          <div>
                            <p className="label-uppercase">{marketReviewText.turnover}</p>
                            <p className="mt-0.5 text-sm font-semibold text-foreground">
                              {formatMarketAmount(marketData.breadth.totalAmount, marketData.breadth.turnoverUnit)}
                            </p>
                          </div>
                        </div>
                      ) : (
                        <p className="text-sm text-secondary-text">{marketReviewText.noBreadthData}</p>
                      )}
                      {marketData.indices.length > 0 ? (
                        <div className="overflow-x-auto">
                          <table className="min-w-full text-smToken leading-4">
                            <thead className="text-left text-xs text-muted-text">
                              <tr>
                                <th className="py-0.5 pr-3 font-normal">{marketReviewText.index}</th>
                                <th className="py-0.5 pr-3 font-normal">{marketReviewText.last}</th>
                                <th className="py-0.5 pr-3 font-normal">{marketReviewText.change}</th>
                                <th className="py-0.5 pr-3 font-normal">{marketReviewText.highLow}</th>
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-subtle">
                              {marketData.indices.map((index) => (
                                <tr key={index.code || index.name}>
                                  <td className="py-0.5 pr-3 font-medium text-foreground">{index.name}</td>
                                  <td className="py-0.5 pr-3 text-secondary-text">{formatMarketNumber(index.current)}</td>
                                  <td className={`py-0.5 pr-3 ${getMarketColor(coerceFiniteNumber(index.changePct))}`}>
                                    {formatMarketPercent(index.changePct)}
                                  </td>
                                  <td className="py-0.5 pr-3 text-secondary-text">{formatMarketHighLow(index.high, index.low)}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      ) : null}
                    </div>
                    {boardTypes.length > 0 ? (
                      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                        {boardTypes.map(({ key, title, rankings }) => (
                          <BoardGroup
                            key={key}
                            title={title}
                            rankings={rankings}
                            leadingLabel={marketReviewText.leading}
                            laggingLabel={marketReviewText.lagging}
                            getMarketColor={getMarketColor}
                          />
                        ))}
                      </div>
                    ) : null}
                  </div>
                </div>
              );
            })}
          </div>
        </Card>
      ) : null}

      {isLoading ? (
        <Card variant="bordered" padding="sm" className="text-left">
          <div className="flex flex-col items-center justify-center py-12">
            <div className="home-spinner h-8 w-8 animate-spin border-2" />
            <p className="mt-3 text-sm text-secondary-text">{text.loadingReport}</p>
          </div>
        </Card>
      ) : error ? (
        <Card variant="bordered" padding="sm" className="text-left">
          <p className="py-8 text-center text-sm text-danger">{error}</p>
        </Card>
      ) : visibleSections.length > 0 ? (
        <div data-testid="market-review-report" className="columns-1 gap-x-4 xl:columns-2">
          {sectionBlocks}
        </div>
      ) : sections.length > 0 ? null : (
        <div data-testid="market-review-report-fallback">
          <Card variant="bordered" padding="sm" className="text-left">
            <ReportMarkdownBody content={content || uiText('auto.components.2578')} className="market-review-markdown" />
          </Card>
        </div>
      )}
    </div>
  );
};
