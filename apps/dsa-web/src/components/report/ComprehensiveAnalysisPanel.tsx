import React from 'react';
import {
  Activity,
  Building2,
  Factory,
  Gauge,
  Globe2,
  ShieldAlert,
  TrendingDown,
  TrendingUp,
} from 'lucide-react';
import type {
  ComprehensiveAnalysisData,
  ComprehensiveAnalysisDimension,
  ReportLanguage,
} from '../../types/analysis';
import { normalizeReportLanguage } from '../../utils/reportLanguage';
import { Badge, Card, StatusDot } from '../common';
import { DashboardPanelHeader } from '../dashboard';

interface ComprehensiveAnalysisPanelProps {
  analysis?: ComprehensiveAnalysisData | null;
  language?: ReportLanguage;
}

const TEXT = {
  zh: {
    eyebrow: '统一决策合同',
    title: '多维综合研判',
    score: '综合评分',
    confidence: '置信度',
    coverage: '数据覆盖',
    baseline: '系统操作基准',
    position: '建议仓位',
    entry: '介入条件',
    exit: '退出条件',
    veto: '硬性风险',
    limitations: '数据限制',
    directions: { bullish: '偏多', bearish: '偏空', neutral: '中性', unknown: '未知' },
    statuses: {
      available: '完整',
      partial: '部分',
      stale: '过期',
      unavailable: '缺失',
    },
  },
  en: {
    eyebrow: 'UNIFIED DECISION CONTRACT',
    title: 'Cross-Dimension Assessment',
    score: 'Overall',
    confidence: 'Confidence',
    coverage: 'Coverage',
    baseline: 'Action baseline',
    position: 'Position',
    entry: 'Entry',
    exit: 'Exit',
    veto: 'Hard risks',
    limitations: 'Data limitations',
    directions: { bullish: 'Bullish', bearish: 'Bearish', neutral: 'Neutral', unknown: 'Unknown' },
    statuses: {
      available: 'Complete',
      partial: 'Partial',
      stale: 'Stale',
      unavailable: 'Missing',
    },
  },
  ko: {
    eyebrow: '통합 의사결정 계약',
    title: '다차원 종합 평가',
    score: '종합 점수',
    confidence: '신뢰도',
    coverage: '데이터 커버리지',
    baseline: '행동 기준',
    position: '권장 비중',
    entry: '진입 조건',
    exit: '이탈 조건',
    veto: '경성 위험',
    limitations: '데이터 제한',
    directions: { bullish: '강세', bearish: '약세', neutral: '중립', unknown: '미상' },
    statuses: {
      available: '완전',
      partial: '부분',
      stale: '만료',
      unavailable: '누락',
    },
  },
} as const;

const DIMENSION_LABELS: Record<ReportLanguage, Record<string, string>> = {
  zh: {
    technical: '技术趋势',
    domestic_market: '国内盘面',
    pre_market: '开盘前预警',
    global_transmission: '外围传导',
    industry: '行业板块',
    institutional_capital: '机构资金',
  },
  en: {
    technical: 'Technical',
    domestic_market: 'Domestic market',
    pre_market: 'Pre-market',
    global_transmission: 'Global transmission',
    industry: 'Industry',
    institutional_capital: 'Institutional flow',
  },
  ko: {
    technical: '기술 추세',
    domestic_market: '국내 시장',
    pre_market: '장전 경고',
    global_transmission: '해외 전이',
    industry: '업종',
    institutional_capital: '기관 자금',
  },
};

const DIMENSION_ICONS: Record<string, React.ComponentType<{ className?: string }>> = {
  technical: Activity,
  domestic_market: Gauge,
  pre_market: ShieldAlert,
  global_transmission: Globe2,
  industry: Factory,
  institutional_capital: Building2,
};

const directionClass = (direction: string): string => {
  if (direction === 'bullish') return 'text-danger';
  if (direction === 'bearish') return 'text-success';
  return 'text-muted-text';
};

const scoreTone = (score?: number | null): 'success' | 'warning' | 'danger' | 'default' => {
  if (score == null) return 'default';
  if (score >= 60) return 'success';
  if (score <= 40) return 'danger';
  return 'warning';
};

const actionTone = (action: string): 'success' | 'warning' | 'danger' | 'info' => {
  if (action === 'buy' || action === 'add') return 'success';
  if (action === 'avoid' || action === 'alert' || action === 'sell') return 'danger';
  if (action === 'watch' || action === 'reduce') return 'warning';
  return 'info';
};

const DimensionRow: React.FC<{
  dimension: ComprehensiveAnalysisDimension;
  label: string;
  directionLabel: string;
  statusLabel: string;
}> = ({ dimension, label, directionLabel, statusLabel }) => {
  const Icon = DIMENSION_ICONS[dimension.key] || Gauge;
  const score = dimension.score;
  const tone = scoreTone(score);
  const dotTone = tone === 'default' ? 'neutral' : tone;
  return (
    <div className="flex flex-col gap-1 border-b border-border/35 py-1.5 last:border-b-0 sm:flex-row sm:items-center">
      <div className="flex min-w-0 flex-1 items-center gap-2.5">
        <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-lg bg-muted/35 text-muted-text">
          <Icon className="h-3.5 w-3.5" aria-hidden="true" />
        </span>
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-xs font-semibold text-foreground">{label}</span>
            <Badge variant={tone} className="gap-1 shadow-none px-1.5 py-0 text-caption">
              <StatusDot tone={dotTone} className="h-1.5 w-1.5" />
              {statusLabel}
            </Badge>
          </div>
          <p className="mt-0.5 line-clamp-2 text-caption leading-4 text-muted-text">
            {dimension.summary}
          </p>
        </div>
      </div>
      <div className="flex shrink-0 items-center gap-3 pl-9 sm:pl-0">
        {/* 缺失维度（无分值）时不再叠加「未知」方向：状态徽标已标注「缺失」，
            方向「未知」只是同一空值的第二种说法，收敛掉以降噪。 */}
        {score != null ? (
          <span className={`text-caption font-semibold ${directionClass(dimension.direction)}`}>
            {directionLabel}
          </span>
        ) : null}
        {score != null ? (
          <span className={`font-mono text-sm font-bold ${directionClass(dimension.direction)}`}>
            {score.toFixed(1)}
          </span>
        ) : (
          <span className="font-mono text-sm text-muted-text">--</span>
        )}
      </div>
    </div>
  );
};

export const ComprehensiveAnalysisPanel: React.FC<ComprehensiveAnalysisPanelProps> = ({
  analysis,
  language = 'zh',
}) => {
  if (!analysis?.overall) return null;
  const reportLanguage = normalizeReportLanguage(language);
  const text = TEXT[reportLanguage];
  const labels = DIMENSION_LABELS[reportLanguage];
  const overall = analysis.overall;
  const recommendation = analysis.recommendation;
  const dimensions = Object.values(analysis.dimensions || {}).filter(Boolean);
  const score = overall.score;
  const tone = scoreTone(score);
  const dotTone = tone === 'default' ? 'neutral' : tone;
  const scoreDirection = overall.direction;
  const riskWarnings = [
    ...(recommendation.hardVetoes || []),
    ...(analysis.dataAlignment?.warnings || []),
  ].filter((item, index, values) => Boolean(item) && values.indexOf(item) === index);

  return (
    <Card variant="bordered" padding="none" className="home-panel-card">
      <details open data-testid="comprehensive-analysis-panel" className="group">
        <summary className="flex cursor-pointer list-none flex-col gap-3 px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0">
            <DashboardPanelHeader eyebrow={text.eyebrow} title={text.title} />
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant={actionTone(recommendation.action)} className="shadow-none">
              {recommendation.label}
            </Badge>
            <Badge variant={tone} className="gap-1.5 shadow-none">
              <StatusDot tone={dotTone} className="h-1.5 w-1.5" />
              {text.score} {score != null ? score.toFixed(1) : '--'}
            </Badge>
            <span className="text-caption text-muted-text">
              {text.coverage} {Math.round((overall.coverage || 0) * 100)}%
            </span>
          </div>
        </summary>

        <div className="home-divider border-t px-4 pb-3 pt-2.5">
          <div className="grid gap-2.5 xl:grid-cols-[minmax(0,1.15fr)_minmax(280px,0.85fr)]">
            <div>
              {dimensions.map((dimension) => (
                <DimensionRow
                  key={dimension.key}
                  dimension={dimension}
                  label={labels[dimension.key] || dimension.label}
                  directionLabel={text.directions[dimension.direction] || dimension.direction}
                  statusLabel={text.statuses[dimension.status] || dimension.status}
                />
              ))}
            </div>

            <div className="border-l-0 border-border/35 pl-0 xl:border-l xl:pl-4">
              <div className="flex items-center gap-2">
                {scoreDirection === 'bullish' ? (
                  <TrendingUp className="h-4 w-4 text-danger" aria-hidden="true" />
                ) : scoreDirection === 'bearish' ? (
                  <TrendingDown className="h-4 w-4 text-success" aria-hidden="true" />
                ) : (
                  <Gauge className="h-4 w-4 text-warning" aria-hidden="true" />
                )}
                <span className="text-xs font-semibold text-foreground">
                  {text.baseline}: {recommendation.label}
                </span>
              </div>
              <p className="mt-1.5 text-caption leading-[1.35rem] text-foreground/85">
                {recommendation.thesis}
              </p>
              <dl className="mt-2.5 space-y-1.5 text-caption">
                <div className="flex gap-2">
                  <dt className="w-16 shrink-0 text-muted-text">{text.position}</dt>
                  <dd className="text-foreground">{recommendation.position}</dd>
                </div>
                <div className="flex gap-2">
                  <dt className="w-16 shrink-0 text-muted-text">{text.entry}</dt>
                  <dd className="text-foreground/85">{recommendation.entryStrategy}</dd>
                </div>
                <div className="flex gap-2">
                  <dt className="w-16 shrink-0 text-muted-text">{text.exit}</dt>
                  <dd className="text-foreground/85">{recommendation.exitStrategy}</dd>
                </div>
                <div className="flex gap-2">
                  <dt className="w-16 shrink-0 text-muted-text">{text.confidence}</dt>
                  <dd className="text-foreground">
                    {recommendation.confidenceLabel || recommendation.confidence}
                  </dd>
                </div>
              </dl>

              {riskWarnings.length > 0 ? (
                <div className="mt-2.5 border-t border-border/35 pt-2.5">
                  <div className="flex items-center gap-1.5 text-caption font-semibold text-warning">
                    <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />
                    {recommendation.hardVetoes?.length ? text.veto : text.limitations}
                  </div>
                  <ul className="mt-1.5 space-y-1 text-caption leading-4 text-muted-text">
                    {riskWarnings.slice(0, 4).map((warning) => (
                      <li key={warning} className="flex gap-1.5">
                        <span aria-hidden="true">·</span>
                        <span>{warning}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
            </div>
          </div>
        </div>
      </details>
    </Card>
  );
};
