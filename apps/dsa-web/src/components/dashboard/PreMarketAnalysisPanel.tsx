import React, { useCallback, useEffect, useState } from 'react';
import { motion } from 'motion/react';
import {
  Activity,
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
import { marketReviewApi, preMarketApi, type MarketReviewAnalysis, type PreMarketAnalysis } from '../../api/preMarket';
import {
  trendEvalApi,
  type TrendEvalSummary,
  type TrendEvalWeightDim,
  type TrendEvalWeightSummary,
  type TrendEvalWeightTerm,
} from '../../api/trendEval';
import { summarizeIndexReview } from '../../utils/marketIndexAnalysis';

interface PreMarketAnalysisPanelProps {
  /** 显隐模式（auto/pinned-open/pinned-closed），与首页智能显隐拼接区联动 */
  visibilityMode?: 'auto' | 'pinned-open' | 'pinned-closed';
  /** 点击显隐模式按钮：智能→锁定隐藏→锁定显示→智能 循环 */
  onToggleVisibility?: () => void;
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

/** MACD 状态：后端输出英文机器枚举，此处映射中文展示；兼容历史中文枚举值 */
const MACD_STATUS_META: Record<string, { label: string; className: string }> = {
  golden_cross_zero: { label: '零轴上金叉', className: 'bg-red-500/10 text-red-500 border-red-500/25' },
  golden_cross: { label: '金叉', className: 'bg-red-500/10 text-red-500 border-red-500/25' },
  bullish: { label: '多头', className: 'bg-red-500/10 text-red-500 border-red-500/25' },
  crossing_up: { label: '上穿零轴', className: 'bg-amber-500/10 text-amber-500 border-amber-500/25' },
  crossing_down: { label: '下穿零轴', className: 'bg-amber-500/10 text-amber-500 border-amber-500/25' },
  bearish: { label: '空头', className: 'bg-green-500/10 text-green-500 border-green-500/25' },
  death_cross: { label: '死叉', className: 'bg-green-500/10 text-green-500 border-green-500/25' },
  neutral: { label: '中性', className: 'bg-gray-500/10 text-gray-500 border-gray-500/25' },
};

const scoreColor = (score: number) => (score >= 60 ? 'bg-red-500/70' : score <= 40 ? 'bg-green-500/70' : 'bg-amber-500/70');

const SECTOR_TABS: { key: 'industry' | 'concept' | 'region'; label: string }[] = [
  { key: 'industry', label: '行业板块' },
  { key: 'concept', label: '概念板块' },
  { key: 'region', label: '地域板块' },
];

const pctColor = (value: number) => (value > 0 ? 'text-red-500' : value < 0 ? 'text-green-500' : 'text-gray-500');
const signed = (value: number) => `${value > 0 ? '+' : ''}${value.toFixed(2)}%`;

export const PreMarketAnalysisPanel: React.FC<PreMarketAnalysisPanelProps> = ({
  visibilityMode = 'auto',
  onToggleVisibility,
}) => {
  const [analysis, setAnalysis] = useState<PreMarketAnalysis | null>(null);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [activeTab, setActiveTab] = useState<'industry' | 'concept' | 'region'>('industry');
  const [error, setError] = useState<string | null>(null);
  const [showAssessment, setShowAssessment] = useState(false);
  const [showStrategy, setShowStrategy] = useState(false);
  const [showRisks, setShowRisks] = useState(false);
  const [showIndexReview, setShowIndexReview] = useState(false);
  const [showStockReview, setShowStockReview] = useState(false);
  const [showTrustPanel, setShowTrustPanel] = useState(false);
  const [marketReview, setMarketReview] = useState<MarketReviewAnalysis | null>(null);
  const [marketReviewLoading, setMarketReviewLoading] = useState(true);
  const [marketReviewRunning, setMarketReviewRunning] = useState(false);
  const [trustSummary, setTrustSummary] = useState<TrendEvalSummary | null>(null);
  const [trustLoading, setTrustLoading] = useState(true);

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
              <h3 className="text-sm font-bold text-foreground truncate">开盘前市场研判</h3>
              {analysis?.record_date ? (
                <span className="text-xs text-muted-text whitespace-nowrap">{analysis.record_date}</span>
              ) : null}
            </div>
            <p className="text-xs text-muted-text truncate">
              隔夜美股 · 韩国股市 · 全球指数 → A股板块方向研判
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
            aria-label="立即执行开盘前分析（基于最新隔夜外围数据重新研判）"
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
            aria-label="刷新开盘前市场研判"
            className="group flex items-center justify-center w-6 h-6 rounded-full bg-elevated border border-border/50 text-muted-text hover:text-primary hover:border-primary/40 hover:bg-primary/8 transition-all duration-200 active:scale-90"
          >
            <RefreshCw className="w-3.5 h-3.5 transition-transform duration-500 group-active:rotate-180" />
          </button>
          {onToggleVisibility ? (
            <button
              type="button"
              onClick={onToggleVisibility}
              aria-label={
                visibilityMode === 'auto'
                  ? '随页面滚动浏览（点击改为收起并固定）'
                  : visibilityMode === 'pinned-closed'
                    ? '已收起：滚动到页面顶部自动展开（点击改为固定显示）'
                    : '已固定显示（点击恢复智能跟随）'
              }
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
        <div className="py-8 text-center text-sm text-muted-text animate-pulse">正在加载开盘前市场研判...</div>
      ) : analysis ? (
        <div
          data-smart-scroll-region
          className="flex flex-col gap-3 md:max-h-[34vh] md:overflow-y-auto pr-0.5"
        >
          {/* 风险姿态 + 全球综合评分 */}
          <div className="flex flex-col sm:flex-row items-start sm:items-center gap-2 rounded-xl border border-border/40 bg-background/40 p-3">
            <div className="flex items-center gap-2">
              <span className={`inline-flex items-center whitespace-nowrap gap-1 px-2.5 py-1 rounded-full border text-sm font-bold shrink-0 ${posture?.className}`}>
                <span>{posture?.icon}</span>
                整体姿态：{posture?.label}
              </span>
              <span className={`text-lg font-bold ${pctColor(analysis.global_score)}`}>
                {analysis.global_score > 0 ? '+' : ''}{analysis.global_score.toFixed(2)}
              </span>
              <span className="text-xs text-muted-text">全球综合评分</span>
            </div>
            <p className="text-xs text-muted-text sm:ml-auto leading-relaxed">{analysis.summary}</p>
          </div>

          {/* 风险偏好代理指标（宏观/资金流向观测） */}
          {macroItems.length > 0 ? (
            <div>
              <div className="flex items-center gap-1.5 mb-2">
                <Activity className="w-3.5 h-3.5 text-muted-text" />
                <span className="text-xs font-semibold text-muted-text">风险偏好指标（宏观 / 资金流向观测）</span>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {macroItems.map((item) => (
                  <span key={item.code} className="inline-flex items-center gap-1.5 rounded-lg border border-border/40 bg-background/40 px-2 py-1 text-[11px]">
                    <span className="text-muted-text">{item.label}</span>
                    <span className="font-mono text-foreground">{item.current}</span>
                    <span className={`font-mono ${item.direction === 'up' ? 'text-red-500' : item.direction === 'down' ? 'text-green-500' : 'text-muted-text'}`}>
                      {item.change_pct}
                    </span>
                  </span>
                ))}
              </div>
            </div>
          ) : null}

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
                  市场整体态势分析
                </span>
                <ChevronDown className={`w-3.5 h-3.5 text-muted-text transition-transform ${showAssessment ? 'rotate-180' : ''}`} />
              </button>
              {showAssessment ? (
                <p className="px-3 pb-2.5 text-xs text-muted-text leading-relaxed">{report.market_assessment.text}</p>
              ) : null}
            </div>
          ) : null}

          {/* 全球主要市场 */}
          <div>
            <div className="flex items-center gap-1.5 mb-2">
              <TrendingUp className="w-3.5 h-3.5 text-muted-text" />
              <span className="text-xs font-semibold text-muted-text">全球主要市场（隔夜表现）</span>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2">
              {(analysis.index_groups || []).map((group) => {
                const status = (analysis.data_status?.groups ?? []).find((g) => g.region === group.region);
                return (
                  <div key={group.region} className="rounded-xl border border-border/40 bg-background/40 p-2.5">
                    <div className="flex items-center justify-between mb-1 gap-1">
                      <span className="text-xs text-muted-text truncate">{group.label}</span>
                      <span className={`text-sm font-bold ${pctColor(group.avg_change_pct)}`}>
                        {signed(group.avg_change_pct)}
                      </span>
                    </div>
                    <div className="flex flex-wrap gap-1">
                      {(group.indices || []).slice(0, 3).map((item) => (
                        <span key={item.code} className="inline-flex items-center gap-0.5 text-[10px] rounded px-1 py-0.5 bg-muted/30 text-muted-text">
                          {item.name}
                          <span className={`font-medium ${pctColor(item.change_pct ?? 0)}`}>{signed(item.change_pct ?? 0)}</span>
                        </span>
                      ))}
                      {status && status.missing.length > 0 ? (
                        <span className={`inline-flex items-center gap-0.5 text-[10px] rounded px-1 py-0.5 border ${STATUS_META[status.status]?.className ?? ''}`}>
                          {STATUS_META[status.status]?.label ?? '缺失'}: {status.missing.join('/')}
                        </span>
                      ) : null}
                    </div>
                  </div>
                );
              })}
              {(!analysis.index_groups || analysis.index_groups.length === 0) ? (
                <div className="col-span-full text-xs text-muted-text/70 italic">暂无指数数据（数据源不可用，已按缺失处理并给出替代分析）</div>
              ) : null}
            </div>
          </div>

          {/* A股板块方向研判 */}
          <div>
            <div className="flex items-center justify-between mb-2">
              <div className="flex items-center gap-1.5">
                <TrendingDown className="w-3.5 h-3.5 text-muted-text" />
                <span className="text-xs font-semibold text-muted-text">A股板块方向研判（预期分 = 自身涨跌×0.6 + 全球评分×0.4）</span>
              </div>
            </div>
            <div className="flex gap-1.5 mb-2">
              {SECTOR_TABS.map((tab) => (
                <button
                  key={tab.key}
                  type="button"
                  onClick={() => setActiveTab(tab.key)}
                  className={`px-2.5 py-1 rounded-full text-xs font-medium border transition-colors ${
                    activeTab === tab.key
                      ? 'bg-violet-500/15 text-violet-500 border-violet-500/30'
                      : 'bg-transparent text-muted-text border-border/50 hover:text-foreground hover:border-border'
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              {sectorGroup?.top?.length ? (
                <>
                  <div className="rounded-xl border border-border/40 bg-background/40 overflow-hidden">
                    <div className="px-2.5 py-1.5 text-[11px] font-semibold text-red-500/80 bg-red-500/5 border-b border-border/40">领涨方向</div>
                    {sectorGroup.top.map((board) => (
                      <div key={board.name} className="px-2.5 py-1.5 border-b border-border/20 last:border-b-0">
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-xs truncate">{board.name}</span>
                          <span className="flex items-center gap-1.5 shrink-0">
                            <span className={`text-xs font-mono ${pctColor(board.change_pct)}`}>{signed(board.change_pct)}</span>
                            <span className={`inline-flex px-1.5 py-0.5 rounded border text-[10px] font-bold ${DIRECTION_META[board.direction].className}`}>
                              {board.direction_label}
                            </span>
                          </span>
                        </div>
                        {board.drivers?.length ? (
                          <ul className="mt-1 flex flex-col gap-0.5">
                            {board.drivers.map((driver) => (
                              <li key={driver} className="text-[10px] text-muted-text/80 leading-snug">· {driver}</li>
                            ))}
                          </ul>
                        ) : null}
                      </div>
                    ))}
                  </div>
                  <div className="rounded-xl border border-border/40 bg-background/40 overflow-hidden">
                    <div className="px-2.5 py-1.5 text-[11px] font-semibold text-green-500/80 bg-green-500/5 border-b border-border/40">领跌方向</div>
                    {sectorGroup.bottom.map((board) => (
                      <div key={board.name} className="px-2.5 py-1.5 border-b border-border/20 last:border-b-0">
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-xs truncate">{board.name}</span>
                          <span className="flex items-center gap-1.5 shrink-0">
                            <span className={`text-xs font-mono ${pctColor(board.change_pct)}`}>{signed(board.change_pct)}</span>
                            <span className={`inline-flex px-1.5 py-0.5 rounded border text-[10px] font-bold ${DIRECTION_META[board.direction].className}`}>
                              {board.direction_label}
                            </span>
                          </span>
                        </div>
                        {board.drivers?.length ? (
                          <ul className="mt-1 flex flex-col gap-0.5">
                            {board.drivers.map((driver) => (
                              <li key={driver} className="text-[10px] text-muted-text/80 leading-snug">· {driver}</li>
                            ))}
                          </ul>
                        ) : null}
                      </div>
                    ))}
                  </div>
                </>
              ) : (
                <div className="col-span-full text-xs text-muted-text/70 italic">暂无板块数据</div>
              )}
            </div>
          </div>

          {/* 大盘复盘（三大指数技术面 + 板块轮动）（折叠） */}
          {indexReview ? (
            <div className="rounded-xl border border-border/40 bg-background/40 overflow-hidden">
              <button
                type="button"
                onClick={() => setShowIndexReview((v) => !v)}
                aria-expanded={showIndexReview}
                className="flex w-full items-center justify-between px-3 py-2 text-left"
              >
                <span className="flex items-center gap-1.5 text-xs font-semibold text-muted-text">
                  <BarChart3 className="w-3.5 h-3.5" />
                  大盘复盘（三大指数技术面）
                </span>
                <span className="flex items-center gap-1.5">
                  {marketReviewLoading ? <span className="text-[10px] text-muted-text/60 animate-pulse">加载中...</span> : null}
                  <ChevronDown className={`w-3.5 h-3.5 text-muted-text transition-transform ${showIndexReview ? 'rotate-180' : ''}`} />
                </span>
              </button>
              {showIndexReview ? (
                <div className="px-3 pb-3 flex flex-col gap-2.5">
                  {indexReview.indices.length > 0 && (() => {
                    const summary = summarizeIndexReview(indexReview.indices, indexReview.sector_rotation);
                    return (
                      <div className="rounded-xl border border-border/40 bg-muted/20 p-2.5 flex flex-col gap-1.5">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-xs font-bold text-foreground">大盘研判</span>
                          <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full border text-[10px] font-bold ${summary.colorClass}`}>
                            {summary.label}（温度 {summary.avgScore}）
                          </span>
                          <span className="text-[10px] text-muted-text">多 {summary.bullishCount} · 空 {summary.bearishCount} · 平 {summary.neutralCount}</span>
                        </div>
                        <p className="text-[11px] text-muted-text leading-relaxed">{summary.conclusion}</p>
                        <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-[10px] text-muted-text/80">
                          <span>量能：{summary.volumeTrend}</span>
                          <span>板块轮动详见下方「板块轮动」明细</span>
                        </div>
                        <p className="text-[11px] leading-relaxed bg-background/40 rounded-lg px-2 py-1.5 border border-border/30">
                          <span className="font-semibold text-violet-500">操作剧本：</span>{summary.playbook}
                        </p>
                      </div>
                    );
                  })()}
                  <p className="text-xs text-muted-text leading-relaxed">{indexReview.summary}</p>
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                    {indexReview.indices.map((idx) => (
                      <div key={idx.code} className="rounded-xl border border-border/30 bg-muted/20 p-2.5 flex flex-col gap-1.5">
                        <div className="flex items-center justify-between gap-1">
                          <span className="text-xs font-semibold text-foreground truncate">{idx.name}</span>
                          <span className={`text-xs font-bold ${pctColor(idx.change_pct)}`}>{signed(idx.change_pct)}</span>
                        </div>
                        <div className="flex items-center justify-between gap-1">
                          <span className="text-sm font-mono font-bold text-foreground">{idx.close.toFixed(2)}</span>
                          <span className="inline-flex px-1.5 py-0.5 rounded border text-[10px] font-bold bg-violet-500/10 text-violet-500 border-violet-500/30 whitespace-nowrap">{idx.trend_label}</span>
                        </div>
                        <div className="flex flex-wrap gap-1">
                          <span className="text-[10px] rounded px-1 py-0.5 bg-muted/40 text-muted-text">MA5 {idx.ma5.toFixed(0)}</span>
                          <span className="text-[10px] rounded px-1 py-0.5 bg-muted/40 text-muted-text">MA10 {idx.ma10.toFixed(0)}</span>
                          <span className="text-[10px] rounded px-1 py-0.5 bg-muted/40 text-muted-text">MA20 {idx.ma20.toFixed(0)}</span>
                          {idx.ma60 ? <span className="text-[10px] rounded px-1 py-0.5 bg-muted/40 text-muted-text">MA60 {idx.ma60.toFixed(0)}</span> : null}
                        </div>
                        <div className="flex flex-wrap gap-1">
                          <span className="text-[10px] rounded px-1 py-0.5 bg-green-500/10 text-green-500 border border-green-500/25">支撑 {(idx.support_levels || []).join('/') || '—'}</span>
                          <span className="text-[10px] rounded px-1 py-0.5 bg-red-500/10 text-red-500 border border-red-500/25">压力 {(idx.resistance_levels || []).join('/') || '—'}</span>
                        </div>
                        <div className="flex flex-col gap-0.5 text-[10px] text-muted-text">
                          <div className="flex items-center justify-between gap-1">
                            <span className="shrink-0 flex items-center gap-1">
                              MACD
                              {idx.macd_status ? (
                                <span className={`inline-flex px-1 py-px rounded border text-[9px] font-bold ${
                                  MACD_STATUS_META[idx.macd_status]?.className ?? 'bg-muted/40 text-muted-text border-border/30'
                                }`}>
                                  {MACD_STATUS_META[idx.macd_status]?.label ?? idx.macd_status}
                                </span>
                              ) : null}
                            </span>
                            <span className="font-mono truncate">DIF {idx.macd_dif} / DEA {idx.macd_dea} / 柱 {idx.macd_bar}</span>
                          </div>
                          <div className="flex items-center justify-between gap-1">
                            <span className="shrink-0">RSI</span>
                            <span className="font-mono truncate">6日 {idx.rsi_6 ?? '—'} / 12日 {idx.rsi_12 ?? '—'} / 24日 {idx.rsi_24 ?? '—'}</span>
                          </div>
                          <div className="flex items-center justify-between gap-1">
                            <span className="shrink-0">量能</span>
                            <span className="truncate">{idx.volume_trend || '—'}{idx.volume_ratio_5d ? `（5日量比 ${Number(idx.volume_ratio_5d).toFixed(2)}）` : ''}</span>
                          </div>
                          {idx.macd_signal || idx.rsi_signal ? (
                            <div className="flex items-center justify-between gap-1">
                              <span className="shrink-0">信号</span>
                              <span className="truncate text-muted-text/80">{[idx.macd_signal, idx.rsi_signal].filter(Boolean).join('；')}</span>
                            </div>
                          ) : null}
                        </div>
                        <div className="mt-auto">
                          <div className="flex items-center justify-between text-[10px] text-muted-text mb-0.5">
                            <span>技术评分</span>
                            <span className={`font-bold ${pctColor(idx.signal_score - 50)}`}>{idx.signal_score}</span>
                          </div>
                          <div className="h-1.5 rounded-full bg-muted/30 overflow-hidden">
                            <div className={`h-full rounded-full ${scoreColor(idx.signal_score)}`} style={{ width: `${Math.max(2, Math.min(100, idx.signal_score))}%` }} />
                          </div>
                          {idx.kline ? (
                            <p className="mt-1 text-[10px] text-muted-text/80">近{idx.kline.days}日：{idx.kline.up_days}涨 {idx.kline.down_days}跌，区间 {idx.kline.range_low.toFixed(0)}-{idx.kline.range_high.toFixed(0)}</p>
                          ) : null}
                        </div>
                      </div>
                    ))}
                  </div>
                  {Object.keys(indexReview.sector_rotation || {}).length > 0 ? (
                    <div className="flex flex-col gap-1.5">
                      {Object.entries(indexReview.sector_rotation).map(([key, rot]) => (
                        <div key={key} className="rounded-lg border border-border/30 bg-muted/20 px-2 py-1.5">
                          <span className="text-[11px] font-semibold text-muted-text">{rot.label}</span>
                          <div className="flex flex-wrap gap-x-3 gap-y-0.5 mt-1 text-[10px]">
                            <span className="text-red-500/90">领涨：{rot.top.map((t) => t.name).join('、') || '—'}</span>
                            <span className="text-green-500/90">领跌：{rot.bottom.map((t) => t.name).join('、') || '—'}</span>
                          </div>
                        </div>
                      ))}
                    </div>
                  ) : null}
                </div>
              ) : null}
            </div>
          ) : (
            <div className="rounded-xl border border-dashed border-border/40 bg-background/40 px-3 py-2.5 flex items-center justify-between gap-2">
              <span className="text-[11px] text-muted-text">大盘复盘（三大指数技术面）尚未生成</span>
              <button
                type="button"
                onClick={() => void handleRunMarketReview()}
                disabled={marketReviewRunning}
                className="flex h-6 items-center gap-1 rounded-full bg-elevated border border-border/50 px-2.5 text-[10px] font-medium text-muted-text hover:text-violet-500 hover:border-violet-500/40 transition-all disabled:opacity-50"
              >
                <Zap className={`w-3 h-3 ${marketReviewRunning ? 'animate-pulse' : ''}`} />
                {marketReviewRunning ? '生成中...' : '立即生成'}
              </button>
            </div>
          )}

          {/* 个股分析预测（短期 1-3 日 · 中期 1-2 周）（折叠） */}
          {stockSection ? (
            <div className="rounded-xl border border-border/40 bg-background/40 overflow-hidden">
              <button
                type="button"
                onClick={() => setShowStockReview((v) => !v)}
                aria-expanded={showStockReview}
                className="flex w-full items-center justify-between px-3 py-2 text-left"
              >
                <span className="flex items-center gap-1.5 text-xs font-semibold text-muted-text">
                  <LineChart className="w-3.5 h-3.5" />
                  个股分析预测（短期1-3日 · 中期1-2周）
                  {stockSection.degraded ? (
                    <span className="inline-flex px-1.5 py-0.5 rounded border border-amber-500/30 bg-amber-500/10 text-[9px] font-bold text-amber-500">
                      技术面降级
                    </span>
                  ) : null}
                </span>
                <span className="flex items-center gap-1.5">
                  {marketReviewLoading ? <span className="text-[10px] text-muted-text/60 animate-pulse">加载中...</span> : null}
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
                        <div key={stock.code} className="rounded-xl border border-border/30 bg-muted/20 p-2.5 flex flex-col gap-1.5">
                          <div className="flex items-center justify-between gap-2">
                            <div className="flex items-center gap-1.5 min-w-0">
                              <span className="text-xs font-semibold text-foreground truncate">{stock.name}</span>
                              <span className="text-[10px] text-muted-text font-mono">{stock.code}</span>
                            </div>
                            <div className="flex items-center gap-1 shrink-0">
                              <span className={`inline-flex px-1.5 py-0.5 rounded border text-[10px] font-bold ${short.className}`} aria-label={`短期评分 ${stock.short_term.score}`}>短 {short.label}</span>
                              <span className={`inline-flex px-1.5 py-0.5 rounded border text-[10px] font-bold ${medium.className}`} aria-label={`中期评分 ${stock.medium_term.score}`}>中 {medium.label}</span>
                            </div>
                          </div>
                          <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-[10px] text-muted-text">
                            <span>现价 <span className="font-mono text-foreground">{stock.close > 0 ? stock.close.toFixed(2) : '—'}</span></span>
                            <span>技术分 <span className="font-mono">{stock.tech_score}</span></span>
                            <span className="text-green-500">支撑 {(stock.support_levels || []).join('/') || '—'}</span>
                            <span className="text-red-500">压力 {(stock.resistance_levels || []).join('/') || '—'}</span>
                            <span className="text-amber-500">止损 {stock.stop_loss ?? '—'}</span>
                          </div>
                          <div className="flex flex-wrap gap-1">
                            {stock.news_count > 0 ? (
                              <span className="text-[10px] rounded px-1 py-0.5 bg-blue-500/10 text-blue-500 border border-blue-500/25">资讯 {stock.news_count} 条 · 影响 {stock.news_impact > 0 ? '+' : ''}{stock.news_impact}</span>
                            ) : null}
                            {stock.value_rating_label ? (
                              <span className="text-[10px] rounded px-1 py-0.5 bg-violet-500/10 text-violet-500 border border-violet-500/25">价值 {stock.value_rating_label}</span>
                            ) : null}
                          </div>
                          {stock.risk_factors && stock.risk_factors.length > 0 ? (
                            <ul className="flex flex-col gap-0.5">
                              {stock.risk_factors.map((rf) => (
                                <li key={rf} className="text-[10px] text-red-500/80 leading-snug">· {rf}</li>
                              ))}
                            </ul>
                          ) : null}
                          {stock.explanation ? <p className="text-[10px] text-muted-text/80 leading-snug">{stock.explanation}</p> : null}
                        </div>
                      );
                    })}
                  </div>
                </div>
              ) : null}
            </div>
          ) : (
            <div className="rounded-xl border border-dashed border-border/40 bg-background/40 px-3 py-2.5 flex items-center justify-between gap-2">
              <span className="text-[11px] text-muted-text">个股分析预测（短期/中期走势研判）尚未生成</span>
              <button
                type="button"
                onClick={() => void handleRunMarketReview()}
                disabled={marketReviewRunning}
                className="flex h-6 items-center gap-1 rounded-full bg-elevated border border-border/50 px-2.5 text-[10px] font-medium text-muted-text hover:text-violet-500 hover:border-violet-500/40 transition-all disabled:opacity-50"
              >
                <Zap className={`w-3 h-3 ${marketReviewRunning ? 'animate-pulse' : ''}`} />
                {marketReviewRunning ? '生成中...' : '立即生成'}
              </button>
            </div>
          )}

          {/* 模型可信度（预测命中率 · 分桶校准 · 再校准建议）（折叠） */}
          <div className="rounded-xl border border-border/40 bg-background/40 overflow-hidden">
            <button
              type="button"
              onClick={() => setShowTrustPanel((v) => !v)}
              aria-expanded={showTrustPanel}
              className="flex w-full items-center justify-between px-3 py-2 text-left"
            >
              <span className="flex items-center gap-1.5 text-xs font-semibold text-muted-text">
                <Gauge className="w-3.5 h-3.5" />
                模型可信度（预测命中率 · 分桶校准 · 再校准建议）
              </span>
              <span className="flex items-center gap-1.5">
                {trustLoading ? <span className="text-[10px] text-muted-text/60 animate-pulse">加载中...</span> : null}
                <ChevronDown className={`w-3.5 h-3.5 text-muted-text transition-transform ${showTrustPanel ? 'rotate-180' : ''}`} />
              </span>
            </button>
            {showTrustPanel ? (
              <div className="px-3 pb-3 flex flex-col gap-2">
                {trustSummary ? (
                  <>
                    {/* 融合预测验证（短期 3 日 · 中期 10 日） */}
                    <div className="rounded-xl border border-border/30 bg-muted/20 p-2.5 flex flex-col gap-1.5">
                      <div className="flex items-center gap-1.5 text-[11px] font-semibold text-foreground">
                        <Activity className="w-3 h-3" /> 融合预测验证（技术×资讯×价值）
                      </div>
                      <div className="flex flex-col gap-1 text-[10px] text-muted-text">
                        <div className="flex flex-wrap gap-x-3 gap-y-0.5">
                          <span>已验证 <span className="font-mono text-foreground">{trustSummary.prediction_verification.verified}</span></span>
                          <span>待验证 <span className="font-mono text-foreground">{trustSummary.prediction_verification.pending}</span></span>
                        </div>
                        {(() => {
                          const cum = trustSummary.prediction_verification.cumulative;
                          const short = cum.short_term;
                          const medium = cum.medium_term;
                          return (
                            <div className="flex flex-wrap gap-x-3 gap-y-0.5">
                              <span>
                                短期3日命中率{' '}
                                <span className={`font-mono ${short.hit_rate != null && short.hit_rate >= 50 ? 'text-red-500' : 'text-foreground'}`}>
                                  {short.hit_rate != null ? `${short.hit_rate}%` : '—'}
                                </span>{' '}
                                <span className="text-muted-text/60">(样本 {short.samples})</span>
                              </span>
                              <span>
                                中期10日命中率{' '}
                                <span className={`font-mono ${medium.hit_rate != null && medium.hit_rate >= 50 ? 'text-red-500' : 'text-foreground'}`}>
                                  {medium.hit_rate != null ? `${medium.hit_rate}%` : '—'}
                                </span>{' '}
                                <span className="text-muted-text/60">(样本 {medium.samples})</span>
                              </span>
                            </div>
                          );
                        })()}
                      </div>
                    </div>

                    {/* 趋势信号台账：整体命中率 + 分桶校准 */}
                    <div className="rounded-xl border border-border/30 bg-muted/20 p-2.5 flex flex-col gap-1.5">
                      <div className="flex items-center gap-1.5 text-[11px] font-semibold text-foreground">
                        <BarChart3 className="w-3 h-3" /> 趋势信号台账（K线回放）
                      </div>
                      <div className="text-[10px] text-muted-text">
                        整体 1 日方向命中率{' '}
                        <span className="font-mono text-foreground">{trustSummary.trend_eval.baseline_1d != null ? `${trustSummary.trend_eval.baseline_1d}%` : '—'}</span>
                        {' '}· 看空样本占比{' '}
                        <span className="font-mono text-foreground">{trustSummary.trend_eval.short_coverage.short_ratio != null ? `${trustSummary.trend_eval.short_coverage.short_ratio}%` : '—'}</span>
                      </div>
                      <div className="overflow-x-auto">
                        <table className="w-full text-[10px] text-muted-text">
                          <thead>
                            <tr className="text-left">
                              <th className="py-0.5 pr-2 font-medium">档位</th>
                              <th className="py-0.5 pr-2 font-medium">样本</th>
                              <th className="py-0.5 font-medium">上涨概率</th>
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
                        const statusLabel = failed ? '校准失效' : weak ? '低于中性线' : '校准正常';
                        return (
                          <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10px] text-muted-text">
                            <span className="font-semibold text-foreground">强共振档监控</span>
                            <span className="font-mono">
                              80-100 {strong.up_rate}% <span className="text-muted-text/60">vs 买入档 {buy.up_rate}%</span>
                            </span>
                            <span className={`font-bold ${statusColor}`}>· {statusLabel}</span>
                          </div>
                        );
                      })()}
                    </div>

                    {/* 再校准建议 */}
                    <div className="rounded-xl border border-border/30 bg-muted/20 p-2.5 flex flex-col gap-1">
                      <div className="flex items-center gap-1.5 text-[11px] font-semibold text-foreground">
                        <ShieldAlert className="w-3 h-3" /> 再校准建议
                      </div>
                      {/* 情绪高潮(climax)降级监控：健康强共振 vs 情绪高潮命中率 */}
                      {(() => {
                        const m = trustSummary.trend_eval.climax_monitor;
                        if (m == null || m.healthy_rate_1d == null || m.climax_rate_1d == null) return null;
                        const healthyWins = m.climax_rate_1d < m.healthy_rate_1d;
                        return (
                          <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10px] text-muted-text">
                            <span className="font-semibold text-foreground">climax 降级监控</span>
                            <span className="font-mono">
                              健康强共振 {m.healthy_rate_1d}%
                              <span className="text-muted-text/60"> vs 情绪高潮 {m.climax_rate_1d}%</span>
                            </span>
                            {m.climax_share_2plus != null && (
                              <span className="font-mono text-muted-text/60">高潮占比 {m.climax_share_2plus}%</span>
                            )}
                            <span className={`font-bold ${healthyWins ? 'text-emerald-400' : 'text-amber-400'}`}>
                              · {healthyWins ? '降级方向正确' : '降级可能过度'}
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
                          <div className="flex flex-col gap-0.5 text-[10px] text-muted-text">
                            <span className="font-semibold text-foreground">climax 阈值校准</span>
                            <span className="font-mono">0旗标基线 {t.base_rate_1d}% · 强共振 {t.strong_samples} 样本</span>
                            <span className="font-mono">
                              当前阈值 ret3 {curRet3}% · %B {curPctb}
                              {(diffRet3 || diffPctb) && (
                                <span className="text-amber-400">
                                  {' '}· 建议{' '}
                                  {diffRet3 ? `ret3 ${sugRet3! < curRet3 ? '↓' : '↑'}${sugRet3}%` : ''}
                                  {diffRet3 && diffPctb ? ' · ' : ''}
                                  {diffPctb ? `%B ${sugPctb! < curPctb ? '↓' : '↑'}${sugPctb}` : ''}
                                </span>
                              )}
                            </span>
                            {envHint && <span className="font-mono text-muted-text/70">落地: {envHint}</span>}
                            {flagParts.length > 0 && <span className="font-mono">旗标衰减: {flagParts}</span>}
                            {t.ret3_buckets.length > 0 && (
                              <span className="font-mono">ret3分段: {bucketStr(t.ret3_buckets)}</span>
                            )}
                            {t.pctb_buckets.length > 0 && (
                              <span className="font-mono">%B分段: {bucketStr(t.pctb_buckets)}</span>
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
                                '维持'
                              )}
                            </span>
                          );
                        };
                        return (
                          <div className="flex flex-col gap-0.5 text-[10px] text-muted-text">
                            <span className="font-semibold text-foreground">
                              权重校准（滚动 {w.window_days} 日 · 基线1日 {w.baseline_1d}%）
                            </span>
                            {termBlock(w.short_term, '短期(1日)')}
                            {termBlock(w.medium_term, '中期(5日)')}
                          </div>
                        );
                      })()}
                      <ul className="flex flex-col gap-0.5">
                        {trustSummary.trend_eval.advice.map((a) => (
                          <li key={a} className="text-[10px] text-muted-text/90 leading-snug">· {a}</li>
                        ))}
                      </ul>
                    </div>
                  </>
                ) : (
                  <p className="text-[10px] text-muted-text/70">
                    暂无模型可信度数据（收盘后自动生成趋势台账与预测验证，需积累 1-2 个交易日）
                  </p>
                )}
              </div>
            ) : null}
          </div>

          {/* 投资策略建议（折叠） */}
          {report?.strategy ? (
            <div className="rounded-xl border border-border/40 bg-background/40 overflow-hidden">
              <button
                type="button"
                onClick={() => setShowStrategy((v) => !v)}
                aria-expanded={showStrategy}
                className="flex w-full items-center justify-between px-3 py-2 text-left"
              >
                <span className="flex items-center gap-1.5 text-xs font-semibold text-muted-text">
                  <Zap className="w-3.5 h-3.5" />
                  投资策略建议
                </span>
                <ChevronDown className={`w-3.5 h-3.5 text-muted-text transition-transform ${showStrategy ? 'rotate-180' : ''}`} />
              </button>
              {showStrategy ? (
                <div className="px-3 pb-2.5 flex flex-col gap-2">
                  {allocation ? (
                    <div>
                      <div className="flex items-center gap-1.5 mb-1 text-[11px] text-muted-text">
                        <span>配置比例</span>
                        <span className="font-mono">核心 {allocation.core}%</span>
                        <span className="font-mono">卫星 {allocation.satellite}%</span>
                        <span className="font-mono">主题 {allocation.theme}%</span>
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
                        <span className="text-[11px] font-semibold text-foreground">{profile.name}：</span>
                        <span className="text-[11px] text-muted-text">{profile.text}</span>
                      </div>
                    ))}
                  </div>
                </div>
              ) : null}
            </div>
          ) : null}

          {/* 风险提示（折叠） */}
          {report?.risk_disclosure ? (
            <div className="rounded-xl border border-border/40 bg-background/40 overflow-hidden">
              <button
                type="button"
                onClick={() => setShowRisks((v) => !v)}
                aria-expanded={showRisks}
                className="flex w-full items-center justify-between px-3 py-2 text-left"
              >
                <span className="flex items-center gap-1.5 text-xs font-semibold text-muted-text">
                  <ShieldAlert className="w-3.5 h-3.5" />
                  风险提示
                </span>
                <ChevronDown className={`w-3.5 h-3.5 text-muted-text transition-transform ${showRisks ? 'rotate-180' : ''}`} />
              </button>
              {showRisks ? (
                <div className="px-3 pb-2.5 flex flex-col gap-2">
                  <p className="text-xs text-muted-text leading-relaxed">{report.risk_disclosure.text}</p>
                  <div className="flex flex-col gap-1.5">
                    {riskItems.map((item) => (
                      <div key={item.name} className="rounded-lg border border-border/30 bg-muted/20 px-2 py-1.5">
                        <div className="text-[11px] font-semibold text-foreground">{item.name}</div>
                        <div className="text-[11px] text-muted-text leading-snug">
                          监测：{item.monitor}；应对：{item.plan}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              ) : null}
            </div>
          ) : null}

          {/* 数据来源标注 */}
          {report?.source ? (
            <p className="text-[10px] text-muted-text/60 leading-snug">{report.source}</p>
          ) : null}
        </div>
      ) : (
        <div className="py-8 flex flex-col items-center gap-3 text-center">
          <div className="text-sm text-muted-text">{error || '今日尚无开盘前分析，交易日 08:00-09:30 自动生成'}</div>
          <button
            type="button"
            onClick={() => void handleRun()}
            disabled={running}
            className="btn-primary flex h-9 items-center gap-1.5 px-4 text-xs"
          >
            <Zap className="h-3.5 w-3.5" />
            {running ? '分析中...' : '立即分析'}
          </button>
        </div>
      )}
    </motion.div>
  );
};
