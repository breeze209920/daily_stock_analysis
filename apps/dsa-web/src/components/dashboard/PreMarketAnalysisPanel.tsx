import { getVisibilityToggleAriaLabel } from '../../utils/visibilityToggle';
import React, { useCallback, useEffect, useState } from 'react';
import { motion } from 'motion/react';
import {
  Activity,
  ArrowUpRight,
  BarChart3,
  ChevronDown,
  Gauge,
  Globe2,
  LineChart,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  TrendingDown,
  TrendingUp,
  Zap,
} from 'lucide-react';
import {
  marketReviewApi,
  preMarketApi,
  type MarketReviewAnalysis,
  type PreMarketAnalysis,
  type PreMarketSectorBoard,
} from '../../api/preMarket';
import { formatNumberGrouped } from '../../utils/format';
import {
  trendEvalApi,
  type PredVerifyMetric,
  type TrendEvalSummary,
  type TrendEvalWeightDim,
  type TrendEvalWeightSummary,
  type TrendEvalWeightTerm,
} from '../../api/trendEval';
import { MarketReviewDashboard } from './MarketReviewDashboard';
import { AllGoodZhuangPanel } from './AllGoodZhuangPanel';
import { uiText } from '../../i18n/translate';

interface PreMarketAnalysisPanelProps {
  /** 显隐模式（auto/pinned-open/pinned-closed），与首页智能显隐拼接区联动 */
  visibilityMode?: 'auto' | 'pinned-open' | 'pinned-closed';
  /** 点击显隐模式按钮：智能→锁定隐藏→锁定显示→智能 循环 */
  onToggleVisibility?: () => void;
  onSelectStock?: (code: string, name: string) => void;
}

const POSTURE_META: Record<string, { label: string; className: string; icon: string }> = {
  risk_on: { label: '偏多', className: 'bg-red-500/15 text-red-500 border-red-500/30', icon: '🌍' },
  neutral: { label: '中性', className: 'bg-amber-500/15 text-amber-500 border-amber-500/30', icon: '⚖️' },
  risk_off: { label: '偏空', className: 'bg-green-500/15 text-green-500 border-green-500/30', icon: '🛡️' },
};

const DIRECTION_META: Record<string, { label: string; className: string }> = {
  up: { label: '看涨', className: 'bg-red-500/10 text-red-500 border-red-500/25' },
  down: { label: '看跌', className: 'bg-green-500/10 text-green-500 border-green-500/25' },
  flat: { label: '中性', className: 'bg-gray-500/10 text-gray-500 border-gray-500/25' },
};

const STATUS_META: Record<string, { label: string; className: string }> = {
  ok: { label: '完整', className: 'bg-emerald-500/10 text-emerald-500 border-emerald-500/25' },
  partial: { label: '部分缺失', className: 'bg-amber-500/10 text-amber-500 border-amber-500/25' },
  unavailable: { label: '数据不可用', className: 'bg-red-500/10 text-red-500 border-red-500/25' },
};

const STOCK_DIRECTION_META: Record<string, { label: string; className: string }> = {
  看多: { label: '看多', className: 'bg-red-500/10 text-red-500 border-red-500/25' },
  看空: { label: '看空', className: 'bg-green-500/10 text-green-500 border-green-500/25' },
  震荡: { label: '震荡', className: 'bg-gray-500/10 text-gray-500 border-gray-500/25' },
};

const SECTOR_TABS: { key: 'industry' | 'concept' | 'region'; label: string }[] = [

  { key: 'industry', label: '行业板块' },
  { key: 'concept', label: '概念板块' },
  { key: 'region', label: '地域板块' },
];

const pctColor = (value: number) => (value > 0 ? 'text-red-500' : value < 0 ? 'text-green-500' : 'text-gray-500');
const signed = (value: number) => `${value > 0 ? '+' : ''}${value.toFixed(2)}%`;

/** 「模型可信度」手动触发回放后的等待参数：逐只拉 250 日 K 线，30 只规模约需数分钟 */
const TRUST_RUN_POLL_MS = 10_000;
const TRUST_RUN_MAX_WAIT_MS = 15 * 60 * 1000;

/**
 * 板块行：A 股板块方向研判的「强势领涨 / 承压调整」两组共用。
 *
 * 此前是逐字复制两份（各 47 行、只差综合评级 chip 的配色），改版式时必然漏改一处；
 * 这里收敛成一个组件，配色差异用 gradeTone 参数表达。
 */
const SectorBoardRow: React.FC<{
  board: PreMarketSectorBoard;
  gradeTone: 'amber' | 'slate';
}> = ({ board, gradeTone }) => {
  const gradeToneClass = gradeTone === 'amber'
    ? 'bg-amber-500/10 text-amber-500 border border-amber-500/20'
    : 'bg-slate-500/10 text-muted-text border border-slate-500/20';
  return (
      <div className="px-3 py-2.5 hover:bg-surface/60 transition-colors">
        <div className="flex items-center justify-between gap-2 mb-1.5">
          <div className="flex items-center gap-1.5 min-w-0">
            <span className="text-xs font-bold text-foreground truncate min-w-0">{board.name}</span>
            {board.style_name && (
              <span className="text-microToken px-1.5 py-0.2 rounded-full bg-primary/10 text-primary border border-primary/20 shrink-0 font-medium">
                {board.style_name}
              </span>
            )}
            {board.composite_grade && (
              <span className={`text-microToken px-1.5 py-0.2 rounded-full ${gradeToneClass} shrink-0 font-medium`}>
                {board.composite_grade}
              </span>
            )}
          </div>
          <div className="flex items-center gap-2 shrink-0">
            <span className={`text-xs font-mono font-bold ${pctColor(board.change_pct)}`}>{signed(board.change_pct)}</span>
            <span className={`inline-flex px-1.5 py-0.5 rounded border text-caption font-bold ${DIRECTION_META[board.direction].className}`}>
              {board.direction_label}
            </span>
          </div>
        </div>

        {/* 上涨与下跌综合指标双向能量条 */}
        {(board.bullish_composite_index !== undefined || board.bearish_composite_index !== undefined) && (
          <div className="flex items-center gap-2 my-1.5 text-microToken font-mono text-muted-text bg-background/50 px-2 py-1 rounded border border-border/20">
            <span className="text-red-400 font-semibold shrink-0">{uiText('auto.components.1047')} {board.bullish_composite_index?.toFixed(0) ?? '—'}</span>
            <div className="flex-1 h-1.5 rounded-full bg-muted/40 overflow-hidden flex">
              <div
                className="h-full bg-gradient-to-r from-red-500 to-rose-400 rounded-l"
                style={{ width: `${board.bullish_composite_index ?? 50}%` }}
              />
              <div
                className="h-full bg-gradient-to-r from-emerald-500 to-teal-400 rounded-r"
                style={{ width: `${board.bearish_composite_index ?? 50}%` }}
              />
            </div>
            <span className="text-emerald-400 font-semibold shrink-0">{uiText('auto.components.1048')} {board.bearish_composite_index?.toFixed(0) ?? '—'}</span>
          </div>
        )}

        {/* 动能与驱动明细 */}
        {board.drivers?.length ? (
          <ul className="mt-1 flex flex-col gap-0.5">
            {board.drivers.map((driver) => (
              <li key={driver} className="text-caption text-muted-text leading-snug">· {driver}</li>
            ))}
          </ul>
        ) : null}
      </div>
  );
};

export const PreMarketAnalysisPanel: React.FC<PreMarketAnalysisPanelProps> = ({
  visibilityMode = 'auto',
  onToggleVisibility,
  onSelectStock,
}) => {
  const [analysis, setAnalysis] = useState<PreMarketAnalysis | null>(null);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [activeTab, setActiveTab] = useState<'industry' | 'concept' | 'region'>('industry');
  const [error, setError] = useState<string | null>(null);
  const [showAssessment, setShowAssessment] = useState(false);
  // 大盘复盘、模型可信度、投资策略建议默认展开（这几块是主体，展开才有内容）；
  // 风险提示收在「模型可信度」卡内、默认折叠以免模块过长，点标题即可展开。
  const [showStrategy, setShowStrategy] = useState(true);
  const [showRisks, setShowRisks] = useState(false);
  const [showIndexReview, setShowIndexReview] = useState(true);
  const [showStockReview, setShowStockReview] = useState(true);
  const [showTrustPanel, setShowTrustPanel] = useState(true);
  const [marketReview, setMarketReview] = useState<MarketReviewAnalysis | null>(null);
  const [marketReviewLoading, setMarketReviewLoading] = useState(true);
  const [marketReviewRunning, setMarketReviewRunning] = useState(false);
  const [trustSummary, setTrustSummary] = useState<TrendEvalSummary | null>(null);
  const [trustLoading, setTrustLoading] = useState(true);
  const [trustRunning, setTrustRunning] = useState(false);

  const fetchLatest = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const resp = await preMarketApi.getLatest();
      if (resp.success && resp.data) {
        setAnalysis(resp.data);
        setError(null);
      } else {
        setAnalysis(null);
        setError(resp.message || null);
      }
    } catch {
      setError('加载开盘前分析失败');
    } finally {
      setLoading(false);
    }
  }, []);

  const fetchMarketReview = useCallback(async (silent = false) => {
    if (!silent) setMarketReviewLoading(true);
    try {
      const resp = await marketReviewApi.getLatest();
      if (resp.success && resp.data) {
        setMarketReview(resp.data);
      } else if (!silent) {
        setMarketReview(null);
      }
    } catch {
      // 综合研判未生成时静默处理，不影响主面板
    } finally {
      setMarketReviewLoading(false);
    }
  }, []);

  const fetchTrustSummary = useCallback(async (silent = false) => {
    if (!silent) setTrustLoading(true);
    try {
      const resp = await trendEvalApi.getSummary(4);
      if (resp.success && resp.data) {
        setTrustSummary(resp.data);
      }
    } catch {
      // 可信度面板数据缺失时静默处理，不影响主面板
    } finally {
      setTrustLoading(false);
    }
  }, []);

  const handleRunTrust = useCallback(async () => {
    if (trustRunning) return;
    setTrustRunning(true);
    try {
      // force=true：手动点「生成」就是要重算当日台账，避免被同日去重挡成「没反应」
      const res = await trendEvalApi.run({ force: true });
      // already_running：已有回放在跑，直接等它，不再重复触发
      if (res.status !== 'started' && res.status !== 'already_running') return;
      const deadline = Date.now() + TRUST_RUN_MAX_WAIT_MS;
      while (Date.now() < deadline) {
        await new Promise((resolve) => setTimeout(resolve, TRUST_RUN_POLL_MS));
        try {
          const status = await trendEvalApi.runStatus();
          if (!status.data?.running) break;
        } catch {
          /* 单次查询失败继续等，不中断整轮 */
        }
      }
      await fetchTrustSummary();
    } catch {
      /* 触发失败保持原值，不打断面板其它内容 */
    } finally {
      setTrustRunning(false);
    }
  }, [trustRunning, fetchTrustSummary]);

  useEffect(() => {
    void fetchLatest();
    void fetchMarketReview();
    void fetchTrustSummary();
    // 每 5 分钟静默刷新一次（开盘前窗口内可能刚生成）
    const timer = setInterval(() => {
      void fetchLatest(true);
      void fetchMarketReview(true);
      void fetchTrustSummary(true);
    }, 5 * 60 * 1000);
    return () => clearInterval(timer);
  }, [fetchLatest, fetchMarketReview, fetchTrustSummary]);

  const handleRun = async () => {
    if (running) return;
    setRunning(true);
    try {
      const resp = await preMarketApi.runAnalysis(true);
      if (resp.success && resp.data) {
        setAnalysis(resp.data);
        setError(null);
      }
      void fetchMarketReview(true);
    } catch {
      setError('分析触发失败，请稍后重试');
    } finally {
      setRunning(false);
    }
  };

  const handleRunMarketReview = async () => {
    if (marketReviewRunning) return;
    setMarketReviewRunning(true);
    try {
      const resp = await marketReviewApi.runAnalysis(true);
      if (resp.success && resp.data) {
        setMarketReview(resp.data);
      }
      await fetchMarketReview(true);
    } catch {
      // 综合研判生成失败时静默处理，面板仍可用
    } finally {
      setMarketReviewRunning(false);
    }
  };

  const posture = analysis ? POSTURE_META[analysis.risk_posture] : null;
  const sectorGroup = analysis?.sector_groups?.find((g) => g.key === activeTab);
  const report = analysis?.report;
  const macroItems = report?.market_assessment?.indicators ?? [];
  const allocation = report?.strategy?.allocation;
  const riskItems = report?.risk_disclosure?.items ?? [];
  const indexReview = marketReview?.report?.index_review;
  const stockSection = marketReview?.report?.stock_section;

  return (
    <motion.div
      initial={{ opacity: 0, y: -6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.4, ease: 'easeOut' }}
      className="relative flex flex-col p-3 sm:p-5 mb-4 overflow-hidden border shadow-xl backdrop-blur-xl bg-card/70 border-border/30 rounded-2xl sm:rounded-3xl transition-all duration-300 hover:shadow-2xl hover:border-border/50"
      data-testid="pre-market-panel"
    >
      {/* 标题行 */}
      <div className="flex items-center justify-between gap-2 mb-3">
        <div className="flex items-center gap-2 min-w-0">
          <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-violet-500/15 text-violet-500">
            <Globe2 className="h-4.5 w-4.5" />
          </span>
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <h3 className="text-sm font-bold text-foreground truncate min-w-0">{uiText('auto.components.1049')}</h3>
              {analysis?.record_date ? (
                <span className="text-xs text-muted-text whitespace-nowrap">{analysis.record_date}</span>
              ) : null}
            </div>
            <p className="text-xs text-muted-text truncate">
              {uiText('auto.components.1050')}
            </p>
          </div>
        </div>
        <div className="flex items-center gap-1.5 shrink-0">
          {posture ? (
            <span className={`inline-flex items-center whitespace-nowrap gap-1 px-2 py-1 rounded-full border text-xs font-bold ${posture.className}`}>
              <span>{posture.icon}</span>
              {posture.label}
            </span>
          ) : null}
          <button
            type="button"
            onClick={() => void handleRun()}
            disabled={running}
            aria-label={uiText('auto.components.1051')}
            className="group flex items-center justify-center w-6 h-6 rounded-full bg-elevated border border-border/50 text-muted-text hover:text-violet-500 hover:border-violet-500/40 hover:bg-violet-500/10 transition-all duration-200 active:scale-90 disabled:opacity-50"
          >
            <Zap className={`w-3.5 h-3.5 ${running ? 'animate-pulse' : 'group-hover:scale-110 transition-transform'}`} />
          </button>
          <button
            type="button"
            onClick={() => {
              void fetchLatest(true);
              void fetchMarketReview(true);
            }}
            aria-label={uiText('auto.components.1052')}
            className="group flex items-center justify-center w-6 h-6 rounded-full bg-elevated border border-border/50 text-muted-text hover:text-primary hover:border-primary/40 hover:bg-primary/8 transition-all duration-200 active:scale-90"
          >
            <RefreshCw className="w-3.5 h-3.5 transition-transform duration-500 group-active:rotate-180" />
          </button>
          {onToggleVisibility ? (
            <button
              type="button"
              onClick={onToggleVisibility}
              aria-label={getVisibilityToggleAriaLabel(visibilityMode)}
              className="flex items-center justify-center w-6 h-6 rounded-full bg-elevated border border-border/50 text-muted-text hover:text-primary transition-all active:scale-90"
            >
              {visibilityMode === 'pinned-open' ? (
                <svg className="w-3.5 h-3.5" fill="currentColor" viewBox="0 0 24 24"><path d="M16 9V4h1c.55 0 1-.45 1-1s-.45-1-1-1H7c-.55 0-1 .45-1 1s.45 1 1 1h1v5c0 1.66-1.34 3-3 3v2h5.97v7l1 1 1-1v-7H19v-2c-1.66 0-3-1.34-3-3z" /></svg>
              ) : visibilityMode === 'pinned-closed' ? (
                <svg className="w-3.5 h-3.5" fill="currentColor" viewBox="0 0 24 24"><path d="M12 2C8.13 2 5 5.13 5 9c0 5.25 7 13 7 13s7-7.75 7-13c0-3.87-3.13-7-7-7zm0 9.5c-1.38 0-2.5-1.12-2.5-2.5s1.12-2.5 2.5-2.5 2.5 1.12 2.5 2.5-1.12 2.5-2.5 2.5z" /></svg>
              ) : (
                <Sparkles className="w-3.5 h-3.5" />
              )}
            </button>
          ) : null}
        </div>
      </div>

      {loading && !analysis ? (
        <div className="py-8 text-center text-sm text-muted-text animate-pulse">{uiText('auto.components.1053')}</div>
      ) : analysis ? (
        <div
          data-smart-scroll-region
          className="flex flex-col gap-3 pr-0.5"
        >
          {/* 风险姿态 + 全球综合评分 + A股开盘预期综合看板 */}
          <div className="flex flex-col gap-2 rounded-xl border border-border/50 bg-surface/60 p-3 shadow-sm">
            <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-2.5">
              <div className="flex flex-wrap items-center gap-2">
                <span className={`inline-flex items-center whitespace-nowrap gap-1 px-2.5 py-1 rounded-full border text-xs font-bold shrink-0 ${posture?.className}`}>
                  <span>{posture?.icon}</span>
                  {uiText('auto.components.1054')}{posture?.label}
                </span>
                <span className={`text-base font-mono font-bold ${pctColor(analysis.global_score)}`}>
                  {analysis.global_score > 0 ? '+' : ''}{analysis.global_score.toFixed(2)}
                </span>
                <span className="text-labelToken text-muted-text">{uiText('auto.components.1055')}</span>

                {/* A股大盘开盘预期 */}
                {analysis.open_forecast && (
                  <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-labelToken font-semibold border ${
                    analysis.open_forecast.color_theme === 'bullish'
                      ? 'bg-red-500/10 text-red-500 border-red-500/25'
                      : analysis.open_forecast.color_theme === 'bearish'
                        ? 'bg-green-500/10 text-green-500 border-green-500/25'
                        : 'bg-amber-500/10 text-amber-500 border-amber-500/25'
                  }`}>
                    {analysis.open_forecast.bias_badge}
                    <span className="opacity-80 font-normal">({analysis.open_forecast.key_channel})</span>
                  </span>
                )}
              </div>

              {analysis.open_forecast?.risk_level && (
                <span className="text-caption text-muted-text/80 bg-background/50 px-2 py-0.5 rounded border border-border/40 shrink-0">
                  {uiText('auto.components.1056')}{analysis.open_forecast.risk_level}
                </span>
              )}
            </div>

            <p className="text-xs text-muted-text leading-relaxed border-t border-border/20 pt-2">{analysis.summary}</p>
          </div>

          {/* 风险偏好代理指标（宏观/资金流向观测） */}
          {macroItems.length > 0 ? (
            <div>
              <div className="flex items-center justify-between mb-1.5">
                <div className="flex items-center gap-1.5">
                  <Activity className="w-3.5 h-3.5 text-muted-text" />
                  <span className="text-xs font-semibold text-muted-text">{uiText('auto.components.1057')}</span>
                </div>
                <span className="text-caption text-muted-text">{uiText('auto.components.1058')}</span>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {macroItems.map((item) => (
                  <span key={item.code} className="inline-flex items-center gap-1.5 rounded-lg border border-border/40 bg-surface/40 px-2 py-1 text-labelToken hover:border-border/70 transition-colors">
                    <span className="text-muted-text">{item.label}</span>
                    <span className="font-mono text-foreground font-medium">{item.current}</span>
                    <span className={`font-mono font-semibold ${item.direction === 'up' ? 'text-red-500' : item.direction === 'down' ? 'text-green-500' : 'text-muted-text'}`}>
                      {item.change_pct}
                    </span>
                  </span>
                ))}
              </div>
            </div>
          ) : null}

          {/* 全球主要市场（隔夜表现与外围传导） */}
          <div>
            <div className="flex items-center justify-between mb-2">
              <div className="flex items-center gap-1.5">
                <Globe2 className="w-3.5 h-3.5 text-primary" />
                <span className="text-xs font-bold text-foreground">{uiText('auto.components.1059')}</span>
              </div>
              <span className="text-caption text-muted-text">{uiText('auto.components.1060')}</span>
            </div>
            {/* 列数随可用宽度递进：早先大屏也固定 5 列，中控台内容列宽约 938px 时
                每张卡只剩 ~171px，组名「隔夜美股」与「纳斯达克综合指数」被压到 1~2 个字。 */}
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 2xl:grid-cols-5">
              {(analysis.index_groups || []).map((group) => {
                const status = (analysis.data_status?.groups ?? []).find((g) => g.region === group.region);
                // 权重一律取后端返回的 group.weight（后端口径：美 0.40 / 韩 0.20 / 港 0.15 / 日 0.15 / 欧 0.10）。
                // 这里原本硬编码 35/20/15/15/10/5%，与后端算分实际用的权重不一致，展示与计算对不上。
                const flagMap: Record<string, string> = { us: '🇺🇸', a50_fx: '🇨🇳', kr: '🇰🇷', hk: '🇭🇰', jp: '🇯🇵', eu: '🇪🇺' };
                const flag = flagMap[group.region] ?? '🌐';
                const badge = `权重 ${(group.weight * 100).toFixed(0)}%`;

                return (
                  <div
                    key={group.region}
                    className="flex flex-col justify-between rounded-xl border border-border/40 bg-surface/50 p-2.5 transition-all duration-200 hover:border-border/70 hover:shadow-md hover:bg-surface/80"
                  >
                    <div>
                      <div className="flex items-center justify-between mb-2 pb-1.5 border-b border-border/20">
                        <div className="flex items-center gap-1.5 min-w-0">
                          <span className="text-sm">{flag}</span>
                          <span className="text-xs font-bold text-foreground truncate min-w-0">{group.label}</span>
                          <span className="text-microToken px-1 py-0.2 rounded bg-muted/40 text-muted-text border border-border/40 shrink-0">
                            {badge}
                          </span>
                        </div>
                        <span className={`text-xs font-mono font-bold shrink-0 ${pctColor(group.avg_change_pct)}`}>
                          {signed(group.avg_change_pct)}
                        </span>
                      </div>
                      <div className="flex flex-col gap-1.5">
                        {(group.indices || []).map((item) => (
                          <div
                            key={item.code}
                            className="flex items-center justify-between gap-1 text-labelToken px-1.5 py-1 rounded bg-background/50 border border-border/20"
                          >
                            {/* flex 子项默认 min-width:auto 不收缩，truncate 必须再配 min-w-0 才生效：
                                否则窄卡（lg 五列时每张约 200px）下「纳斯达克综合指数」「恒生科技指数」
                                这类长名会撑破整行，把右侧点位/涨跌幅挤到下一行，各行右端就对不齐了。 */}
                            <span className="text-muted-text truncate min-w-0">{item.name}</span>
                            <div className="flex items-center gap-1.5 shrink-0 font-mono">
                              {item.current !== undefined && item.current !== null && (
                                <span className="text-foreground text-caption">
                                  {typeof item.current === 'number' ? formatNumberGrouped(item.current, { minDigits: 1, digits: 2 }) : item.current}
                                </span>
                              )}
                              <span className={`font-semibold ${pctColor(item.change_pct ?? 0)}`}>
                                {signed(item.change_pct ?? 0)}
                              </span>
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>

                    {status && status.missing.length > 0 ? (
                      <div className="mt-2 pt-1 border-t border-border/20">
                        <span className={`inline-flex items-center gap-0.5 text-microToken rounded px-1 py-0.5 border ${STATUS_META[status.status]?.className ?? ''}`}>
                          {STATUS_META[status.status]?.label ?? uiText('auto.components.1061')}: {status.missing.join('/')}
                        </span>
                      </div>
                    ) : null}
                  </div>
                );
              })}
              {(!analysis.index_groups || analysis.index_groups.length === 0) ? (
                <div className="col-span-full text-xs text-muted-text/70 italic p-3 text-center rounded-xl border border-dashed border-border/40">
                  {uiText('auto.components.1062')}
                </div>
              ) : null}
            </div>
          </div>

          {/* 🔥 全链路 A 股传导通道看板 (Transmission Channels Matrix) */}
          {analysis.transmission_channels && analysis.transmission_channels.length > 0 && (
            <div className="rounded-xl border border-primary/20 bg-primary/5 p-3 space-y-2.5">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-1.5">
                  <Zap className="w-3.5 h-3.5 text-primary" />
                  <span className="text-xs font-bold text-foreground">{uiText('auto.components.1063')}</span>
                </div>
                <span className="text-caption text-primary/80">{uiText('auto.components.1064')}</span>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-2">
                {analysis.transmission_channels.map((channel) => {
                  const isUp = channel.direction === 'up';
                  const isDown = channel.direction === 'down';
                  const badgeColor = isUp
                    ? 'bg-red-500/10 text-red-500 border-red-500/25'
                    : isDown
                      ? 'bg-green-500/10 text-green-500 border-green-500/25'
                      : 'bg-slate-500/10 text-muted-text border-slate-500/25';

                  return (
                    <div
                      key={channel.channel_id}
                      className="flex flex-col justify-between rounded-lg border border-border/40 bg-surface/70 p-2.5 space-y-2 transition-all hover:border-primary/40 hover:bg-surface"
                    >
                      <div>
                        {/* 头部：名称 + 得分 + 强度 */}
                        <div className="flex items-center justify-between mb-1 pb-1 border-b border-border/20">
                          <div className="flex items-center gap-1 font-semibold text-xs text-foreground">
                            <span>{channel.icon}</span>
                            <span>{channel.name}</span>
                          </div>
                          <span className={`text-caption px-1.5 py-0.5 rounded font-bold border ${badgeColor}`}>
                            {channel.intensity} ({channel.score > 0 ? '+' : ''}{channel.score.toFixed(2)})
                          </span>
                        </div>

                        {/* 外围驱动源 */}
                        <div className="text-caption text-muted-text flex flex-wrap gap-1 mb-1.5">
                          <span className="text-secondary-text">{uiText('auto.components.1065')}</span>
                          {channel.external_sources.map((s) => (
                            <span key={s.code} className="inline-flex items-center gap-0.5 px-1 py-0.2 rounded bg-background/50 border border-border/30">
                              {s.name} <span className={pctColor(s.change_pct)}>{signed(s.change_pct)}</span>
                            </span>
                          ))}
                        </div>

                        {/* A 股受影响赛道 */}
                        <div className="flex flex-wrap gap-1 mb-1.5">
                          {channel.ashare_targets.map((t) => (
                            <span key={t} className="text-caption px-1.5 py-0.5 rounded bg-primary/10 text-primary border border-primary/20 font-medium">
                              {t}
                            </span>
                          ))}
                        </div>
                      </div>

                      {/* 传导逻辑 */}
                      <p className="text-caption text-muted-text/90 leading-relaxed border-t border-border/20 pt-1.5">
                        {channel.transmission_logic}
                      </p>
                    </div>
                  );
                })}
              </div>

              {/* 开盘前 30 分钟盯盘指引 */}
              {analysis.open_forecast?.playbook_points && analysis.open_forecast.playbook_points.length > 0 && (
                <div className="pt-1 border-t border-primary/15 text-labelToken text-muted-text space-y-1">
                  <div className="font-semibold text-foreground text-xs flex items-center gap-1">
                    <span>📋</span>
                    <span>{uiText('auto.components.1066')}</span>
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 pt-0.5">
                    {analysis.open_forecast.playbook_points.map((point, idx) => (
                      <div key={idx} className="p-1.5 rounded bg-background/40 border border-border/30 text-caption leading-relaxed">
                        {point}
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          {/* 市场态势分析（折叠） */}
          {report?.market_assessment?.text ? (
            <div className="rounded-xl border border-border/40 bg-background/40 overflow-hidden">
              <button
                type="button"
                onClick={() => setShowAssessment((v) => !v)}
                aria-expanded={showAssessment}
                className="flex w-full items-center justify-between px-3 py-2 text-left"
              >
                <span className="flex items-center gap-1.5 text-xs font-semibold text-muted-text">
                  <TrendingUp className="w-3.5 h-3.5" />
                  {uiText('auto.components.1067')}
                </span>
                <ChevronDown className={`w-3.5 h-3.5 text-muted-text transition-transform ${showAssessment ? 'rotate-180' : ''}`} />
              </button>
              {showAssessment ? (
                <p className="px-3 pb-2.5 text-xs text-muted-text leading-relaxed">{report.market_assessment.text}</p>
              ) : null}
            </div>
          ) : null}

          {/* A股板块方向研判 */}
          <div>
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 mb-1.5">
              <div className="flex items-center gap-1.5">
                <TrendingDown className="w-3.5 h-3.5 text-primary" />
                <span className="text-xs font-bold text-foreground">{uiText('auto.components.1068')}</span>
              </div>
              {/* 多空统计概览胶囊 */}
              {sectorGroup ? (
                <div className="flex items-center gap-2 text-caption text-muted-text">
                  <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-red-500/10 text-red-500 border border-red-500/20 font-medium">
                    {uiText('auto.components.1069')} {sectorGroup.top.filter(b => b.direction === 'up').length}
                  </span>
                  <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-green-500/10 text-green-500 border border-green-500/20 font-medium">
                    {uiText('auto.components.1070')} {sectorGroup.bottom.filter(b => b.direction === 'down').length}
                  </span>
                </div>
              ) : null}
            </div>

            {/* 口径说明：把「外围偏空、板块却看涨」讲清楚。
                后端口径为 板块预期分 = 板块自身涨跌 × 0.6 + 外围综合分 × 0.4，
                外围只占 0.4、是拖累项而非决定项，领涨榜自带的强势动量（+7% 量级）仍会把预期分顶过 +0.3 → 判「看涨」。
                另：外围是隔夜实时行情，A 股休市/盘前时板块只能取最近交易日收盘，两者时点天然不同。 */}
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 mb-2 text-caption text-muted-text">
              <span>{uiText('auto.components.1071')}</span>
              <span className="text-muted-text/50">|</span>
              <span>
                {uiText('auto.components.1072')}
                <span className={`mx-1 font-mono font-semibold ${pctColor(analysis.global_score)}`}>
                  {signed(analysis.global_score)}
                </span>
                {uiText('auto.components.1073')}
                <span className={`mx-1 font-mono font-semibold ${pctColor(analysis.global_score)}`}>
                  {(analysis.global_score * 0.4).toFixed(2)}
                </span>
              </span>
              {analysis.data_status?.collected_at ? (
                <>
                  <span className="text-muted-text/50">|</span>
                  <span>
                    {uiText('auto.components.1074')} {analysis.data_status.collected_at.slice(11, 16)}）
                  </span>
                </>
              ) : null}
            </div>

            <div className="flex gap-1.5 mb-2">
              {SECTOR_TABS.map((tab) => (
                <button
                  key={tab.key}
                  type="button"
                  onClick={() => setActiveTab(tab.key)}
                  className={`px-3 py-1 rounded-full text-xs font-medium border transition-all ${
                    activeTab === tab.key
                      ? 'bg-primary text-primary-foreground border-primary shadow-sm'
                      : 'bg-surface/50 text-muted-text border-border/40 hover:text-foreground hover:border-border/70'
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              {sectorGroup?.top?.length ? (
                <>
                  {/* 领涨方向 */}
                  <div className="rounded-xl border border-border/40 bg-surface/40 overflow-hidden flex flex-col max-h-[380px] shadow-sm">
                    <div className="px-3 py-2 text-labelToken font-bold text-red-500 bg-red-500/8 border-b border-border/30 shrink-0 flex items-center justify-between">
                      <div className="flex items-center gap-1.5">
                        <TrendingUp className="w-3.5 h-3.5" />
                        <span>{uiText('auto.components.1075')}</span>
                      </div>
                      <span className="text-caption text-muted-text font-mono font-normal">{uiText('auto.components.1076')}</span>
                    </div>
                    <div className="overflow-y-auto flex-1 divide-y divide-border/20">
                      {sectorGroup.top.map((board) => (
                        <SectorBoardRow key={board.name} board={board} gradeTone="amber" />
                      ))}
                    </div>
                  </div>

                  {/* 领跌方向 */}
                  <div className="rounded-xl border border-border/40 bg-surface/40 overflow-hidden flex flex-col max-h-[380px] shadow-sm">
                    <div className="px-3 py-2 text-labelToken font-bold text-green-500 bg-green-500/8 border-b border-border/30 shrink-0 flex items-center justify-between">
                      <div className="flex items-center gap-1.5">
                        <TrendingDown className="w-3.5 h-3.5" />
                        <span>{uiText('auto.components.1077')}</span>
                      </div>
                      <span className="text-caption text-muted-text font-mono font-normal">{uiText('auto.components.1076')}</span>
                    </div>
                    <div className="overflow-y-auto flex-1 divide-y divide-border/20">
                      {sectorGroup.bottom.map((board) => (
                        <SectorBoardRow key={board.name} board={board} gradeTone="slate" />
                      ))}
                    </div>
                  </div>
                </>
              ) : (
                <div className="col-span-full text-xs text-muted-text/70 italic p-4 text-center rounded-xl border border-dashed border-border/40">
                  {uiText('auto.components.1078')}
                </div>
              )}
            </div>
          </div>

          {/* 全善庄名单：紧随 A 股板块方向研判 */}
          <AllGoodZhuangPanel marketReview={marketReview} onSelectStock={onSelectStock} />

          {/* 大盘复盘 + 模型可信度（已并入 投资策略建议 / 风险提示 同框）+ 个股分析预测。
              布局：grid + items-start（卡片各自按内容高度，不被同行拉平 → 不会出现大片空白）；
              · ≥1024px 两列：上行「大盘复盘 | 模型可信度」，个股分析预测（最长，股票卡列表）通栏落下；
              · ≥1536px 三列：各占一列。
              不用 CSS 瀑布列（columns）：3 张卡在 2 列下必然是 1 张 vs 2 张分列，两列高度天生悬殊。 */}
          <div
            data-testid="premarket-layout"
            className="grid grid-cols-1 items-start gap-2.5 lg:grid-cols-2 2xl:grid-cols-3"
          >
          {/* 大盘复盘（MarketReviewDashboard：全球联动+情绪仪表盘+指数卡+板块热力表）*/}
          <div className="rounded-xl border border-border/40 bg-background/40 overflow-hidden">
            <div className="flex w-full items-center justify-between px-3 py-2">
              <button
                type="button"
                onClick={() => setShowIndexReview((v) => !v)}
                aria-expanded={showIndexReview}
                className="flex min-w-0 flex-1 items-center text-left"
              >
              <span className="flex items-center gap-1.5 text-xs font-semibold text-muted-text">
                <BarChart3 className="w-3.5 h-3.5" />
                {uiText('auto.components.1079')}
                {indexReview ? (
                  <span className="inline-flex px-1.5 py-0.5 rounded border text-microToken font-bold bg-violet-500/10 text-violet-500 border-violet-500/30">
                    {uiText('auto.components.1080')}
                  </span>
                ) : null}
              </span>
              </button>
              <span className="flex items-center gap-1.5">
                {marketReviewLoading ? <span className="text-caption text-muted-text/60 animate-pulse">{uiText('auto.components.174')}</span> : null}
                <button
                  type="button"
                  onClick={(e) => { e.stopPropagation(); void handleRunMarketReview(); }}
                  disabled={marketReviewRunning}
                  aria-label={uiText('auto.components.1081')}
                  className="flex h-5 items-center gap-1 rounded-full bg-elevated border border-border/50 px-2 text-caption font-medium text-muted-text hover:text-violet-500 hover:border-violet-500/40 transition-all disabled:opacity-50"
                >
                  <Zap className={`w-2.5 h-2.5 ${marketReviewRunning ? 'animate-pulse' : ''}`} />
                  {marketReviewRunning ? uiText('auto.components.1082') : indexReview ? uiText('auto.components.547') : uiText('auto.components.246')}
                </button>
                <ChevronDown className={`w-3.5 h-3.5 text-muted-text transition-transform ${showIndexReview ? 'rotate-180' : ''}`} />
              </span>
            </div>
            {!indexReview ? (
              <div className="border-t border-border/30 px-3 py-2 text-labelToken text-muted-text/70">
                {uiText('auto.components.1083')}
              </div>
            ) : null}
            {/* 大盘研判只在这里渲染一次：MarketReviewDashboard 里那份同名摘要框已删除，
                否则同一段上证/深证/创业板文字会出现两遍。
                指数缺失时不显示带「大盘研判」标签的 banner（避免空数据误导），退化为不带标签的纯文本兜底。 */}
            {indexReview?.summary ? (
              indexReview.indices?.length ? (
                <div className="border-t border-border/30 px-3 py-2 text-labelToken leading-relaxed text-muted-text">
                  <span className="mr-2 font-semibold text-foreground">{uiText('auto.components.1084')}</span>
                  <span>{indexReview.summary}</span>
                </div>
              ) : (
                <div className="border-t border-border/30 px-3 py-2 text-labelToken leading-relaxed text-muted-text">
                  {indexReview.summary}
                </div>
              )
            ) : null}
            {showIndexReview ? (
              <div className="px-3 pb-3">
                <MarketReviewDashboard
                  indexReview={indexReview ?? undefined}
                  indexGroups={analysis?.index_groups}
                  sectorGroups={analysis?.sector_groups}
                  sentiment={marketReview?.report?.market_assessment?.sentiment}
                  sentimentScore={
                    marketReview?.report?.market_assessment?.sentiment?.market_stats
                      ? (() => {
                          const stats = marketReview.report.market_assessment.sentiment.market_stats as Record<string, number>;
                          const up = stats.up_count ?? 0;
                          const down = stats.down_count ?? 0;
                          const total = up + down;
                          return total > 0 ? Math.round((up / total) * 100) : undefined;
                        })()
                      : undefined
                  }
                  collectedAt={marketReview?.collected_at}
                />
              </div>
            ) : null}
          </div>



          {/* 模型可信度（预测命中率 · 分桶校准 · 再校准建议）（折叠） */}
          <div className="rounded-xl border border-border/40 bg-background/40 overflow-hidden">
            {/* 标题行结构与「大盘复盘」卡保持一致：折叠按钮与右侧动作按钮是兄弟节点，
                避免 button 嵌套 button（无效 HTML 且伤可达性）。 */}
            <div className="flex w-full items-center justify-between px-3 py-2">
              <button
                type="button"
                onClick={() => setShowTrustPanel((v) => !v)}
                aria-expanded={showTrustPanel}
                className="flex min-w-0 flex-1 items-center text-left"
              >
                <span className="flex items-center gap-1.5 text-xs font-semibold text-muted-text">
                  <Gauge className="w-3.5 h-3.5" />
                  {uiText('auto.components.1085')}
                </span>
              </button>
              <span className="flex items-center gap-1.5">
                {trustLoading ? <span className="text-caption text-muted-text/60 animate-pulse">{uiText('auto.components.174')}</span> : null}
                <button
                  type="button"
                  onClick={() => void handleRunTrust()}
                  disabled={trustRunning}
                  aria-label={uiText('auto.components.1086')}
                  title={uiText('auto.components.1087')}
                  className="flex h-5 items-center gap-1 rounded-full bg-elevated border border-border/50 px-2 text-caption font-medium text-muted-text hover:text-violet-500 hover:border-violet-500/40 transition-all disabled:opacity-50"
                >
                  <Zap className={`w-2.5 h-2.5 ${trustRunning ? 'animate-pulse' : ''}`} />
                  {trustRunning ? uiText('auto.components.1088') : uiText('auto.components.246')}
                </button>
                <ChevronDown className={`w-3.5 h-3.5 text-muted-text transition-transform ${showTrustPanel ? 'rotate-180' : ''}`} />
              </span>
            </div>
            {showTrustPanel ? (
              <div className="px-3 pb-3 flex flex-col gap-2">
                {/* 本分区现在默认展开，台账 / 预测验证字段缺失时必须退回空态文案：
                    之前折叠着从没暴露，一展开就会整块面板抛
                    TypeError: Cannot read properties of undefined (reading 'verified')。 */}
                {trustSummary?.prediction_verification?.cumulative && trustSummary.trend_eval?.buckets ? (
                  <>
                    {/* 融合预测验证（短期 3 日 · 中期 10 日） */}
                    <div className="rounded-xl border border-border/30 bg-muted/20 p-2.5 flex flex-col gap-1.5">
                      <div className="flex items-center gap-1.5 text-labelToken font-semibold text-foreground">
                        <Activity className="w-3 h-3" /> {uiText('auto.components.1089')}
                      </div>
                      <div className="flex flex-col gap-1 text-caption text-muted-text">
                        <div className="flex flex-wrap gap-x-3 gap-y-0.5">
                          <span>{uiText('auto.components.1090')} <span className="font-mono text-foreground">{trustSummary.prediction_verification.verified}</span></span>
                          <span>{uiText('auto.components.1091')} <span className="font-mono text-foreground">{trustSummary.prediction_verification.pending}</span></span>
                        </div>
                        {(() => {
                          const cum = trustSummary.prediction_verification.cumulative;
                          const short = cum.short_term;
                          const medium = cum.medium_term;
                          return (
                            <div className="flex flex-wrap gap-x-3 gap-y-0.5">
                              <span>
                                {uiText('auto.components.1092')}{' '}
                                <span className={`font-mono ${short.hit_rate != null && short.hit_rate >= 50 ? 'text-red-500' : 'text-foreground'}`}>
                                  {short.hit_rate != null ? `${short.hit_rate}%` : '—'}
                                </span>{' '}
                                <span className="text-muted-text/60">{uiText('auto.components.1093')} {short.samples})</span>
                              </span>
                              <span>
                                {uiText('auto.components.1094')}{' '}
                                <span className={`font-mono ${medium.hit_rate != null && medium.hit_rate >= 50 ? 'text-red-500' : 'text-foreground'}`}>
                                  {medium.hit_rate != null ? `${medium.hit_rate}%` : '—'}
                                </span>{' '}
                                <span className="text-muted-text/60">{uiText('auto.components.1093')} {medium.samples})</span>
                              </span>
                            </div>
                          );
                        })()}
                        {(() => {
                          const byDir = trustSummary.prediction_verification.cumulative.by_direction ?? null;
                          if (!byDir) return null;
                          const rows: Array<[string, PredVerifyMetric | null | undefined, PredVerifyMetric | null | undefined]> = [
                            [uiText('auto.components.1095'), byDir.short_term?.['看多'], byDir.medium_term?.['看多']],
                            [uiText('auto.components.1096'), byDir.short_term?.['看空'], byDir.medium_term?.['看空']],
                            [uiText('auto.components.147'), byDir.short_term?.['震荡'] ?? byDir.short_term?.['看震荡'], byDir.medium_term?.['震荡'] ?? byDir.medium_term?.['看震荡']],
                          ].filter(
                            (row): row is [string, PredVerifyMetric | null | undefined, PredVerifyMetric | null | undefined] =>
                              Boolean(row[1] || row[2])
                          );
                          if (!rows.length) return null;
                          return (
                            <div className="flex flex-wrap gap-x-3 gap-y-0.5 mt-1 text-caption text-muted-text">
                              <span className="text-muted-text/70">{uiText('auto.components.1097')}</span>
                              {rows.map(([dir, s, m]) => {
                                const fmt = (g?: PredVerifyMetric | null) =>
                                  g && typeof g === 'object' && g.hit_rate != null ? `${g.hit_rate}%(${g.samples})` : '—';
                                return (
                                  <span key={String(dir)} className="inline-flex items-center gap-1">
                                    <span className="text-foreground">{String(dir)}</span>
                                    <span className="font-mono">{uiText('auto.components.1098')}{fmt(s)}</span>
                                    <span className="font-mono">{uiText('auto.components.978')}{fmt(m)}</span>
                                  </span>
                                );
                              })}
                            </div>
                          );
                        })()}
                      </div>
                    </div>

                    {/* 趋势信号台账：整体命中率 + 分桶校准 */}
                    <div className="rounded-xl border border-border/30 bg-muted/20 p-2.5 flex flex-col gap-1.5">
                      <div className="flex items-center gap-1.5 text-labelToken font-semibold text-foreground">
                        <BarChart3 className="w-3 h-3" /> {uiText('auto.components.1099')}
                      </div>
                      <div className="text-caption text-muted-text">
                        {uiText('auto.components.1100')}{' '}
                        <span className="font-mono text-foreground">{trustSummary.trend_eval.baseline_1d != null ? `${trustSummary.trend_eval.baseline_1d}%` : '—'}</span>
                        {' '}{uiText('auto.components.1101')}{' '}
                        <span className="font-mono text-foreground">{trustSummary.trend_eval.short_coverage.short_ratio != null ? `${trustSummary.trend_eval.short_coverage.short_ratio}%` : '—'}</span>
                      </div>
                      <div className="overflow-x-auto">
                        <table className="w-full text-caption text-muted-text">
                          <thead>
                            <tr className="text-left">
                              <th className="py-0.5 pr-2 font-medium">{uiText('auto.components.1102')}</th>
                              <th className="py-0.5 pr-2 font-medium">{uiText('auto.components.657')}</th>
                              <th className="py-0.5 font-medium">{uiText('auto.components.1103')}</th>
                            </tr>
                          </thead>
                          <tbody>
                            {trustSummary.trend_eval.buckets.map((b) => (
                              <tr key={b.band} className="border-t border-border/20">
                                <td className="py-0.5 pr-2">{b.label}</td>
                                <td className="py-0.5 pr-2 font-mono">{b.samples}</td>
                                <td className="py-0.5 font-mono">{b.up_rate != null ? `${b.up_rate}%` : '—'}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                      {/* 强共振档监控：80-100 不应低于 60-79 档 / 50% 中性线 */}
                      {(() => {
                        const strong = trustSummary.trend_eval.strong_bucket;
                        const buy = trustSummary.trend_eval.buckets.find((b) => b.band === '60-79');
                        if (!strong || strong.up_rate == null || !buy || buy.up_rate == null) return null;
                        const failed = strong.up_rate < buy.up_rate;
                        const weak = !failed && strong.up_rate < 50;
                        const statusColor = failed ? 'text-red-500' : weak ? 'text-amber-400' : 'text-emerald-400';
                        const statusLabel = failed ? uiText('auto.components.1104') : weak ? uiText('auto.components.1105') : uiText('auto.components.1106');
                        return (
                          <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-caption text-muted-text">
                            <span className="font-semibold text-foreground">{uiText('auto.components.1107')}</span>
                            <span className="font-mono">
                              80-100 {strong.up_rate}% <span className="text-muted-text/60">{uiText('auto.components.1108')} {buy.up_rate}%</span>
                            </span>
                            <span className={`font-bold ${statusColor}`}>· {statusLabel}</span>
                          </div>
                        );
                      })()}
                    </div>

                    {/* 再校准建议 */}
                    <div className="rounded-xl border border-border/30 bg-muted/20 p-2.5 flex flex-col gap-1">
                      <div className="flex items-center gap-1.5 text-labelToken font-semibold text-foreground">
                        <ShieldAlert className="w-3 h-3" /> {uiText('auto.components.1109')}
                      </div>
                      {/* 情绪高潮(climax)降级监控：健康强共振 vs 情绪高潮命中率 */}
                      {(() => {
                        const m = trustSummary.trend_eval.climax_monitor;
                        if (m == null || m.healthy_rate_1d == null || m.climax_rate_1d == null) return null;
                        const healthyWins = m.climax_rate_1d < m.healthy_rate_1d;
                        return (
                          <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-caption text-muted-text">
                            <span className="font-semibold text-foreground">{uiText('auto.components.1110')}</span>
                            <span className="font-mono">
                              {uiText('auto.components.1111')} {m.healthy_rate_1d}%
                              <span className="text-muted-text/60"> {uiText('auto.components.1112')} {m.climax_rate_1d}%</span>
                            </span>
                            {m.climax_share_2plus != null && (
                              <span className="font-mono text-muted-text/60">{uiText('auto.components.1113')} {m.climax_share_2plus}%</span>
                            )}
                            <span className={`font-bold ${healthyWins ? 'text-emerald-400' : 'text-amber-400'}`}>
                              · {healthyWins ? uiText('auto.components.1114') : uiText('auto.components.1115')}
                            </span>
                          </div>
                        );
                      })()}
                      {/* climax 阈值滚动再校准：强共振人群内逐旗标/ret3/%B 分段命中率 */}
                      {(() => {
                        const t = trustSummary.trend_eval.climax_threshold;
                        if (t == null || t.base_rate_1d == null || t.strong_samples <= 0) return null;
                        const flagParts = Object.entries(t.flags)
                          .map(([k, v]) => `${k} ${v.hit_rate_1d}%${v.delta_pp != null ? `(${v.delta_pp >= 0 ? '+' : ''}${v.delta_pp})` : ''}`)
                          .join(' ');
                        const bucketStr = (bs: readonly { bucket: string; hit_rate_1d: number | null }[]) =>
                          bs.map((b) => `${b.bucket} ${b.hit_rate_1d}%`).join(' ');
                        const curRet3 = t.current_ret3_threshold ?? 3.0;
                        const curPctb = t.current_pctb_threshold ?? 0.9;
                        const sugRet3 = t.suggested_ret3_threshold;
                        const sugPctb = t.suggested_pctb_threshold;
                        const diffRet3 = sugRet3 != null && Math.abs(sugRet3 - curRet3) > 1e-9;
                        const diffPctb = sugPctb != null && Math.abs(sugPctb - curPctb) > 1e-9;
                        const envHint = [
                          diffRet3 ? `KLINE_CLIMAX_RET3_THRESHOLD=${sugRet3}` : null,
                          diffPctb ? `KLINE_CLIMAX_PCTB_THRESHOLD=${sugPctb}` : null,
                        ]
                          .filter(Boolean)
                          .join(' · ');
                        return (
                          <div className="flex flex-col gap-0.5 text-caption text-muted-text">
                            <span className="font-semibold text-foreground">{uiText('auto.components.1116')}</span>
                            <span className="font-mono">{uiText('auto.components.1117')} {t.base_rate_1d}{uiText('auto.components.1118')} {t.strong_samples} {uiText('auto.components.657')}</span>
                            <span className="font-mono">
                              {uiText('auto.components.1119')} {curRet3}% · %B {curPctb}
                              {(diffRet3 || diffPctb) && (
                                <span className="text-amber-400">
                                  {' '}{uiText('auto.components.1120')}{' '}
                                  {diffRet3 ? `ret3 ${sugRet3! < curRet3 ? '↓' : '↑'}${sugRet3}%` : ''}
                                  {diffRet3 && diffPctb ? ' · ' : ''}
                                  {diffPctb ? `%B ${sugPctb! < curPctb ? '↓' : '↑'}${sugPctb}` : ''}
                                </span>
                              )}
                            </span>
                            {envHint && <span className="font-mono text-muted-text/70">{uiText('auto.components.1121')} {envHint}</span>}
                            {flagParts.length > 0 && <span className="font-mono">{uiText('auto.components.1122')} {flagParts}</span>}
                            {t.ret3_buckets.length > 0 && (
                              <span className="font-mono">{uiText('auto.components.1123')} {bucketStr(t.ret3_buckets)}</span>
                            )}
                            {t.pctb_buckets.length > 0 && (
                              <span className="font-mono">{uiText('auto.components.1124')} {bucketStr(t.pctb_buckets)}</span>
                            )}
                          </div>
                        );
                      })()}
                      {/* 滚动窗口权重微调（§5.9）：短期 1 日 / 中期 5 日维度提案 */}
                      {(() => {
                        const w = trustSummary.trend_eval.weight_calibration;
                        if (w == null || w.short_term == null || w.medium_term == null) return null;
                        const dimLabels: Record<string, string> = {
                          trend: '趋势',
                          pattern: '形态',
                          divergence: '背离',
                          weekly: '周线',
                          macd2d: 'MACD',
                          candle_bias: '形态偏置',
                        };
                        const termBlock = (term: TrendEvalWeightTerm, name: string) => {
                          const summary = term._summary as TrendEvalWeightSummary | undefined;
                          const parts = Object.entries(term)
                            .filter(([k, v]) => k !== '_summary' && (v as TrendEvalWeightDim).proposed_delta !== 0)
                            .map(([k, v]) => {
                              const d = (v as TrendEvalWeightDim).proposed_delta;
                              return `${dimLabels[k] ?? k}${d >= 0 ? '+' : ''}${d}`;
                            });
                          return (
                            <span className="font-mono">
                              {name}:{' '}
                              {parts.length > 0 ? (
                                <span className="text-amber-400">
                                  {parts.join(' · ')}
                                  {summary && summary.proposed_total !== 0
                                    ? `（合计 ${summary.proposed_total >= 0 ? '+' : ''}${summary.proposed_total}）`
                                    : ''}
                                </span>
                              ) : (
                                uiText('auto.components.1125')
                              )}
                            </span>
                          );
                        };
                        return (
                          <div className="flex flex-col gap-0.5 text-caption text-muted-text">
                            <span className="font-semibold text-foreground">
                              {uiText('auto.components.1126')} {w.window_days} {uiText('auto.components.1127')} {w.baseline_1d}%）
                            </span>
                            {termBlock(w.short_term, uiText('auto.components.1128'))}
                            {termBlock(w.medium_term, uiText('auto.components.1129'))}
                          </div>
                        );
                      })()}
                      <ul className="flex flex-col gap-0.5">
                        {trustSummary.trend_eval.advice.map((a) => (
                          <li key={a} className="text-caption text-muted-text/90 leading-snug">· {a}</li>
                        ))}
                      </ul>
                    </div>
                  </>
                ) : (
                  <p className="text-caption text-muted-text/70">
                    {uiText('auto.components.1130')}
                  </p>
                )}
              </div>
            ) : null}
          {/* 投资策略建议（已并入「模型可信度」卡内同框：只加分隔线，不再套一层卡片，避免卡里套卡） */}
          {report?.strategy ? (
            <div className="border-t border-border/30">
              <button
                type="button"
                onClick={() => setShowStrategy((v) => !v)}
                aria-expanded={showStrategy}
                className="flex w-full items-center justify-between px-3 py-2 text-left"
              >
                <span className="flex items-center gap-1.5 text-xs font-semibold text-muted-text">
                  <Zap className="w-3.5 h-3.5" />
                  {uiText('auto.components.1131')}
                </span>
                <ChevronDown className={`w-3.5 h-3.5 text-muted-text transition-transform ${showStrategy ? 'rotate-180' : ''}`} />
              </button>
              {showStrategy ? (
                <div className="px-3 pb-2.5 flex flex-col gap-2">
                  {allocation ? (
                    <div>
                      <div className="flex items-center gap-1.5 mb-1 text-labelToken text-muted-text">
                        <span>{uiText('auto.components.1132')}</span>
                        <span className="font-mono">{uiText('auto.components.1133')} {allocation.core}%</span>
                        <span className="font-mono">{uiText('auto.components.1134')} {allocation.satellite}%</span>
                        <span className="font-mono">{uiText('auto.components.1135')} {allocation.theme}%</span>
                      </div>
                      <div className="flex h-2 overflow-hidden rounded-full bg-muted/30">
                        <div className="bg-violet-500/70" style={{ width: `${allocation.core}%` }} />
                        <div className="bg-blue-500/70" style={{ width: `${allocation.satellite}%` }} />
                        <div className="bg-amber-500/70" style={{ width: `${allocation.theme}%` }} />
                      </div>
                    </div>
                  ) : null}
                  <p className="text-xs text-muted-text leading-relaxed">{report.strategy.text}</p>
                  <div className="flex flex-col gap-1.5">
                    {report.strategy.profiles.map((profile) => (
                      <div key={profile.name} className="rounded-lg border border-border/30 bg-muted/20 px-2 py-1.5">
                        <span className="text-labelToken font-semibold text-foreground">{profile.name}：</span>
                        <span className="text-labelToken text-muted-text">{profile.text}</span>
                      </div>
                    ))}
                  </div>
                </div>
              ) : null}
            </div>
          ) : null}

          {/* 风险提示（已并入「模型可信度」卡内同框：只加分隔线，不再套一层卡片，避免卡里套卡） */}
          {report?.risk_disclosure ? (
            <div className="border-t border-border/30">
              <button
                type="button"
                onClick={() => setShowRisks((v) => !v)}
                aria-expanded={showRisks}
                className="flex w-full items-center justify-between px-3 py-2 text-left"
              >
                <span className="flex items-center gap-1.5 text-xs font-semibold text-muted-text">
                  <ShieldAlert className="w-3.5 h-3.5" />
                  {uiText('auto.components.1136')}
                </span>
                <ChevronDown className={`w-3.5 h-3.5 text-muted-text transition-transform ${showRisks ? 'rotate-180' : ''}`} />
              </button>
              {showRisks ? (
                <div className="px-3 pb-2.5 flex flex-col gap-2">
                  <p className="text-xs text-muted-text leading-relaxed">{report.risk_disclosure.text}</p>
                  <div className="flex flex-col gap-1.5">
                    {riskItems.map((item) => (
                      <div key={item.name} className="rounded-lg border border-border/30 bg-muted/20 px-2 py-1.5">
                        <div className="text-labelToken font-semibold text-foreground">{item.name}</div>
                        <div className="text-labelToken text-muted-text leading-snug">
                          {uiText('auto.components.1137')}{item.monitor}{uiText('auto.components.1138')}{item.plan}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              ) : null}
            </div>
          ) : null}
          </div>

          {/* 个股分析预测（短期 1-3 日 · 中期 1-2 周）（折叠）
              这张卡最长（一列股票卡），≥1024px 时通栏占满两列宽度；≥1536px 回到单列。 */}
          {stockSection ? (
            <div className="rounded-xl border border-border/40 bg-background/40 overflow-hidden lg:col-span-2 2xl:col-span-1">
              <button
                type="button"
                onClick={() => setShowStockReview((v) => !v)}
                aria-expanded={showStockReview}
                className="flex w-full items-center justify-between px-3 py-2 text-left"
              >
                <span className="flex items-center gap-1.5 text-xs font-semibold text-muted-text">
                  <LineChart className="w-3.5 h-3.5" />
                  {uiText('auto.components.1139')}
                  {stockSection.degraded ? (
                    <span className="inline-flex px-1.5 py-0.5 rounded border border-amber-500/30 bg-amber-500/10 text-microToken font-bold text-amber-500">
                      {uiText('auto.components.1140')}
                    </span>
                  ) : null}
                </span>
                <span className="flex items-center gap-1.5">
                  {marketReviewLoading ? <span className="text-caption text-muted-text/60 animate-pulse">{uiText('auto.components.174')}</span> : null}
                  <ChevronDown className={`w-3.5 h-3.5 text-muted-text transition-transform ${showStockReview ? 'rotate-180' : ''}`} />
                </span>
              </button>
              {showStockReview ? (
                <div className="px-3 pb-3 flex flex-col gap-2">
                  <p className="text-xs text-muted-text leading-relaxed">{stockSection.summary}</p>
                  <div className="flex flex-col gap-2">
                    {stockSection.stocks.map((stock) => {
                      const short = STOCK_DIRECTION_META[stock.short_term.direction] ?? STOCK_DIRECTION_META['震荡'];
                      const medium = STOCK_DIRECTION_META[stock.medium_term.direction] ?? STOCK_DIRECTION_META['震荡'];
                      return (
                        <div
                          key={stock.code}
                          role="button"
                          tabIndex={0}
                          aria-label={`${stock.name} ${stock.code} 点击进入中控台`}
                          onClick={() => onSelectStock?.(stock.code, stock.name)}
                          onKeyDown={(event) => {
                            if (event.key === 'Enter' || event.key === ' ') {
                              event.preventDefault();
                              onSelectStock?.(stock.code, stock.name);
                            }
                          }}
                          className="group cursor-pointer rounded-xl border border-border/30 bg-muted/20 p-2.5 flex flex-col gap-1.5 transition-colors hover:border-primary/40 hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <div className="flex items-center gap-1.5 min-w-0">
                              <span className="text-xs font-semibold text-foreground truncate min-w-0">{stock.name}</span>
                              <span className="text-caption text-muted-text font-mono">{stock.code}</span>
                            </div>
                            <div className="flex items-center gap-1 shrink-0">
                              <span className={`inline-flex px-1.5 py-0.5 rounded border text-caption font-bold ${short.className}`} aria-label={`短期评分 ${stock.short_term.score}`}>{uiText('auto.components.1098')} {short.label}</span>
                              <span className={`inline-flex px-1.5 py-0.5 rounded border text-caption font-bold ${medium.className}`} aria-label={`中期评分 ${stock.medium_term.score}`}>{uiText('auto.components.978')} {medium.label}</span>
                              <ArrowUpRight className="h-3.5 w-3.5 shrink-0 text-muted-text transition-colors group-hover:text-primary" />
                            </div>
                          </div>
                          <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-caption text-muted-text">
                            <span>{uiText('auto.components.25')} <span className="font-mono text-foreground">{stock.close > 0 ? stock.close.toFixed(2) : '—'}</span></span>
                            <span>{uiText('auto.components.1141')} <span className="font-mono">{stock.tech_score}</span></span>
                            <span className="text-green-500">{uiText('auto.components.631')} {(stock.support_levels || []).join('/') || '—'}</span>
                            <span className="text-red-500">{uiText('auto.components.632')} {(stock.resistance_levels || []).join('/') || '—'}</span>
                            <span className="text-amber-500">{uiText('auto.components.832')} {stock.stop_loss ?? '—'}</span>
                          </div>
                          <div className="flex flex-wrap gap-1">
                            {stock.news_count > 0 ? (
                              <span className="text-caption rounded px-1 py-0.5 bg-blue-500/10 text-blue-500 border border-blue-500/25">{uiText('auto.components.1142')} {stock.news_count} {uiText('auto.components.1143')} {stock.news_impact > 0 ? '+' : ''}{stock.news_impact}</span>
                            ) : null}
                            {stock.value_rating_label ? (
                              <span className="text-caption rounded px-1 py-0.5 bg-violet-500/10 text-violet-500 border border-violet-500/25">{uiText('auto.components.557')} {stock.value_rating_label}</span>
                            ) : null}
                          </div>
                          {stock.risk_factors && stock.risk_factors.length > 0 ? (
                            <ul className="flex flex-col gap-0.5">
                              {stock.risk_factors.map((rf) => (
                                <li key={rf} className="text-caption text-red-500/80 leading-snug">· {rf}</li>
                              ))}
                            </ul>
                          ) : null}
                          {stock.explanation ? <p className="text-caption text-muted-text/80 leading-snug">{stock.explanation}</p> : null}
                        </div>
                      );
                    })}
                  </div>
                </div>
              ) : null}
            </div>
          ) : (
            <div className="rounded-xl border border-dashed border-border/40 bg-background/40 px-3 py-2.5 flex items-center justify-between gap-2">
              <span className="text-labelToken text-muted-text">{uiText('auto.components.1144')}</span>
              <button
                type="button"
                onClick={() => void handleRunMarketReview()}
                disabled={marketReviewRunning}
                className="flex h-6 items-center gap-1 rounded-full bg-elevated border border-border/50 px-2.5 text-caption font-medium text-muted-text hover:text-violet-500 hover:border-violet-500/40 transition-all disabled:opacity-50"
              >
                <Zap className={`w-3 h-3 ${marketReviewRunning ? 'animate-pulse' : ''}`} />
                {marketReviewRunning ? uiText('auto.components.1082') : uiText('auto.components.1145')}
              </button>
            </div>
          )}

          </div>

          {/* 数据来源标注 */}
          {report?.source ? (
            <p className="text-caption text-muted-text/60 leading-snug">{report.source}</p>
          ) : null}
        </div>
      ) : (
        <div className="py-8 flex flex-col items-center gap-3 text-center">
          <div className="text-sm text-muted-text">{error || uiText('auto.components.1146')}</div>
          <button
            type="button"
            onClick={() => void handleRun()}
            disabled={running}
            className="btn-primary flex h-9 items-center gap-1.5 px-4 text-xs"
          >
            <Zap className="h-3.5 w-3.5" />
            {running ? uiText('auto.components.1147') : uiText('auto.components.1148')}
          </button>
        </div>
      )}
    </motion.div>
  );
};
