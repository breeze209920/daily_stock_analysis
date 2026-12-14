import React, { useState, useEffect, useCallback } from 'react';
import {
  Compass,
  Clock,
  Activity,
  ShieldAlert,
  TrendingUp,
  AlertTriangle,
  RefreshCw,
  DollarSign,
  ChevronRight,
  Flame,
  CheckCircle2,
  BarChart2,
  Calendar,
} from 'lucide-react';
import { playbookApi } from '../../api/playbook';
import type { PlaybookData, PlaybookHistoryItem } from '../../api/playbook';
import { uiText } from '../../i18n/translate';

export const PreMarketPlaybookConsole: React.FC = () => {
  const [data, setData] = useState<PlaybookData | null>(null);
  const [history, setHistory] = useState<PlaybookHistoryItem[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [refreshing, setRefreshing] = useState<boolean>(false);
  const [selectedDate, setSelectedDate] = useState<string>('');

  const loadData = useCallback(async (targetDate?: string) => {
    try {
      if (targetDate) {
        const res = await playbookApi.getByDate(targetDate);
        setData(res);
      } else {
        const res = await playbookApi.getToday();
        setData(res);
      }
    } catch (e) {
      console.error('加载操盘作战指引失败', e);
    }
  }, []);

  const loadHistory = useCallback(async () => {
    try {
      const hist = await playbookApi.getHistory(15);
      setHistory(hist);
    } catch (e) {
      console.error('加载历史记录失败', e);
    }
  }, []);

  useEffect(() => {
    setLoading(true);
    Promise.all([loadData(), loadHistory()]).finally(() => setLoading(false));
  }, [loadData, loadHistory]);

  const handleRefresh = async (phase = 'all') => {
    setRefreshing(true);
    try {
      await playbookApi.runPhase(phase);
      await loadData(selectedDate);
      await loadHistory();
    } catch (e) {
      console.error('刷新失败', e);
    } finally {
      setRefreshing(false);
    }
  };

  const handleSelectHistory = (dateStr: string) => {
    setSelectedDate(dateStr);
    loadData(dateStr);
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center py-20 text-muted-text gap-3">
        <RefreshCw className="w-5 h-5 animate-spin text-primary" />
        <span>{uiText('auto.components.1744')}</span>
      </div>
    );
  }

  if (!data) {
    return (
      <div className="text-center py-16 text-muted-text">
        <Compass className="w-12 h-12 mx-auto text-muted-text mb-3" />
        <p className="text-sm">{uiText('auto.components.1745')}</p>
        <button
          type="button"
          onClick={() => handleRefresh()}
          className="mt-4 px-4 py-2 bg-primary text-white rounded-xl text-xs font-semibold shadow-lg hover:bg-primary/90 transition-all"
        >
          {uiText('auto.components.1746')}
        </button>
      </div>
    );
  }

  const auction = data.call_auction_eval;
  const momentum = data.opening_15m_momentum;
  const defense = data.intraday_defense;

  return (
    <div className="space-y-6 animate-in fade-in duration-300">
      {/* ── 顶部作战状态与基准定调 ── */}
      <div className="relative overflow-hidden rounded-2xl bg-gradient-to-r from-card/90 via-surface/80 to-card/90 border border-border/40 p-5 md:p-6 backdrop-blur-xl shadow-xl">
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          <div className="space-y-2">
            <div className="flex items-center gap-2.5 flex-wrap">
              <div className="p-2 rounded-xl bg-primary/10 text-primary">
                <Compass className="w-5 h-5" />
              </div>
              <h2 className="text-lg font-bold text-foreground flex items-center gap-2">
                <span>{uiText('auto.components.1066')}</span>
              </h2>
              <span className="px-2.5 py-0.5 rounded-full bg-surface border border-border text-secondary-text text-xs font-medium">
                {data.date}
              </span>
              {selectedDate && (
                <span className="px-2 py-0.5 rounded-md bg-amber-500/20 text-amber-500 text-labelToken">
                  {uiText('auto.components.1747')}
                </span>
              )}
            </div>
            <p className="text-xs md:text-sm text-muted-text leading-relaxed max-w-3xl">
              {data.open_action || uiText('auto.components.1748')}
            </p>
          </div>

          <div className="flex items-center gap-3 shrink-0 flex-wrap">
            <button
              type="button"
              onClick={() => handleRefresh()}
              disabled={refreshing}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-surface hover:bg-hover text-foreground text-xs font-medium border border-border transition-all shadow cursor-pointer disabled:opacity-50"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? 'animate-spin text-primary' : ''}`} />
              <span>{refreshing ? uiText('auto.components.1749') : uiText('auto.components.1750')}</span>
            </button>
            {selectedDate && (
              <button
                type="button"
                onClick={() => { setSelectedDate(''); loadData(); }}
                className="px-3 py-1.5 rounded-xl bg-primary/15 text-primary text-xs font-medium hover:bg-primary/25 transition-all"
              >
                {uiText('auto.components.1751')}
              </button>
            )}
          </div>
        </div>

        {/* 关键作战指标标尺 */}
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 mt-5 pt-4 border-t border-border/50">
          <div className="p-3 rounded-xl bg-surface/40 border border-border/30">
            <span className="text-labelToken text-muted-text flex items-center gap-1">
              <TrendingUp className="w-3.5 h-3.5 text-blue-400" />
              {uiText('auto.components.1752')}
            </span>
            <div className="text-sm font-bold text-foreground mt-1 truncate">
              {data.tone_label || uiText('auto.components.1753')}
            </div>
          </div>

          <div className="p-3 rounded-xl bg-surface/40 border border-border/30">
            <span className="text-labelToken text-muted-text flex items-center gap-1">
              <Activity className="w-3.5 h-3.5 text-amber-400" />
              {uiText('auto.components.1754')}
            </span>
            <div className="text-sm font-bold mt-1 flex items-center gap-1.5">
              <span className="text-foreground">{data.a50_quote?.price || 0}</span>
              <span className={`text-xs ${Number(data.a50_quote?.change_pct || 0) >= 0 ? 'text-red-400' : 'text-emerald-400'}`}>
                {Number(data.a50_quote?.change_pct || 0) >= 0 ? '+' : ''}
                {data.a50_quote?.change_pct}%
              </span>
            </div>
          </div>

          <div className="p-3 rounded-xl bg-surface/40 border border-border/30">
            <span className="text-labelToken text-muted-text flex items-center gap-1">
              <DollarSign className="w-3.5 h-3.5 text-emerald-400" />
              {uiText('auto.components.1755')}
            </span>
            <div className="text-sm font-bold text-foreground mt-1 truncate">
              {data.suggested_position || '40%~50%'}
            </div>
          </div>

          <div className="p-3 rounded-xl bg-surface/40 border border-border/30">
            <span className="text-labelToken text-muted-text flex items-center gap-1">
              <ShieldAlert className="w-3.5 h-3.5 text-rose-400" />
              {uiText('auto.components.1756')}
            </span>
            <div className="text-sm font-bold text-emerald-400 mt-1">
              ≥ {data.min_cash_ratio || 30}{uiText('auto.components.1757')}
            </div>
          </div>
        </div>
      </div>

      {/* ── 四阶段作战时间轴与核心监控面板 ── */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* 左侧两大核心评估卡片 */}
        <div className="lg:col-span-2 space-y-6">
          {/* 阶段 1：集合竞价溢价真实性评估 (09:15-09:25) */}
          <div className="rounded-2xl bg-card/60 border border-border/40 p-5 backdrop-blur-md shadow-lg space-y-4">
            <div className="flex items-center justify-between border-b border-border/40 pb-3">
              <div className="flex items-center gap-2">
                <div className="p-1.5 rounded-lg bg-amber-500/10 text-amber-400">
                  <Flame className="w-4 h-4" />
                </div>
                <div>
                  <h3 className="text-sm font-bold text-foreground flex items-center gap-2">
                    <span>{uiText('auto.components.1758')}</span>
                    {auction?.authenticity_label && (
                      <span className="text-xs px-2 py-0.5 rounded-full bg-surface border border-border text-secondary-text font-normal">
                        {auction.authenticity_label}
                      </span>
                    )}
                  </h3>
                  <span className="text-labelToken text-muted-text">
                    {uiText('auto.components.1759')}
                  </span>
                </div>
              </div>

              {auction && (
                <div className="flex flex-col items-end">
                  <span className="text-xs text-muted-text">{uiText('auto.components.1760')}</span>
                  <span className={`text-lg font-black ${auction.authenticity_score >= 70 ? 'text-emerald-400' : auction.authenticity_score <= 45 ? 'text-rose-400' : 'text-amber-400'}`}>
                    {auction.authenticity_score} <span className="text-xs font-normal text-muted-text">/ 100</span>
                  </span>
                </div>
              )}
            </div>

            {auction ? (
              <div className="space-y-3">
                <div className="p-3.5 rounded-xl bg-surface/40 border border-border/30 text-xs text-secondary-text leading-relaxed">
                  <div className="font-semibold text-foreground mb-1 flex items-center gap-1.5">
                    <CheckCircle2 className="w-3.5 h-3.5 text-primary" />
                    <span>{uiText('auto.components.1761')}</span>
                  </div>
                  {auction.assessment}
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                  <div className="p-2.5 rounded-lg bg-surface/30 border border-border/20">
                    <span className="text-labelToken text-muted-text">{uiText('auto.components.1754')}</span>
                    <div className="text-xs font-bold text-foreground mt-0.5">
                      {auction.data_sources?.a50?.change_pct >= 0 ? '+' : ''}
                      {auction.data_sources?.a50?.change_pct}%
                    </div>
                  </div>
                  <div className="p-2.5 rounded-lg bg-surface/30 border border-border/20">
                    <span className="text-labelToken text-muted-text">{uiText('auto.components.1762')}</span>
                    <div className="text-xs font-bold text-foreground mt-0.5">
                      {auction.data_sources?.northbound?.net_flow_str} ({auction.data_sources?.northbound?.intensity})
                    </div>
                  </div>
                  <div className="p-2.5 rounded-lg bg-surface/30 border border-border/20">
                    <span className="text-labelToken text-muted-text">{uiText('auto.components.1763')}</span>
                    <div className="text-xs font-bold text-foreground mt-0.5">
                      {uiText('auto.components.1764')} {auction.data_sources?.leaders_auction?.tech_avg_pct}{uiText('auto.components.1765')} {auction.data_sources?.leaders_auction?.weight_avg_pct}%
                    </div>
                  </div>
                </div>

                <div className="text-xs text-amber-500/90 bg-amber-500/10 border border-amber-500/20 p-2.5 rounded-lg">
                  💡 <strong>{uiText('auto.components.1766')}</strong>{auction.action_advice}
                </div>
              </div>
            ) : (
              <div className="py-6 text-center text-xs text-muted-text">
                {uiText('auto.components.1767')}
              </div>
            )}
          </div>

          {/* 阶段 2：开盘前 15 分钟龙头量能承接与虚高预警 (09:30-09:45) */}
          <div className="rounded-2xl bg-card/60 border border-border/40 p-5 backdrop-blur-md shadow-lg space-y-4">
            <div className="flex items-center justify-between border-b border-border/40 pb-3">
              <div className="flex items-center gap-2">
                <div className="p-1.5 rounded-lg bg-blue-500/10 text-blue-400">
                  <BarChart2 className="w-4 h-4" />
                </div>
                <div>
                  <h3 className="text-sm font-bold text-foreground flex items-center gap-2">
                    <span>{uiText('auto.components.1768')}</span>
                    {momentum?.intake_label && (
                      <span className="text-xs px-2 py-0.5 rounded-full bg-surface border border-border text-secondary-text font-normal">
                        {momentum.intake_label}
                      </span>
                    )}
                  </h3>
                  <span className="text-labelToken text-muted-text">
                    {uiText('auto.components.1769')}
                  </span>
                </div>
              </div>

              {momentum && (
                <div className="flex items-center gap-2">
                  <span className="text-xs px-2 py-1 rounded-md bg-surface text-secondary-text font-medium">
                    {uiText('auto.components.1770')}{momentum.overall_intake_score}{uiText('auto.components.35')}
                  </span>
                </div>
              )}
            </div>

            {momentum ? (
              <div className="space-y-3">
                <div className="grid grid-cols-2 gap-3">
                  <div className="p-3 rounded-xl bg-surface/40 border border-border/30">
                    <span className="text-labelToken text-muted-text">{uiText('auto.components.1771')}</span>
                    <div className="text-sm font-bold text-blue-400 mt-1">
                      {momentum.tech_health_pct}{uiText('auto.components.1772')}
                    </div>
                  </div>
                  <div className="p-3 rounded-xl bg-surface/40 border border-border/30">
                    <span className="text-labelToken text-muted-text">{uiText('auto.components.1773')}</span>
                    <div className="text-sm font-bold text-indigo-400 mt-1">
                      {momentum.weight_health_pct}{uiText('auto.components.1772')}
                    </div>
                  </div>
                </div>

                {/* 虚高个股风险警示榜 */}
                {momentum.chasing_risk_stocks && momentum.chasing_risk_stocks.length > 0 ? (
                  <div className="p-3.5 rounded-xl bg-rose-500/10 border border-rose-500/25 space-y-2">
                    <div className="flex items-center gap-1.5 text-xs font-bold text-rose-400">
                      <AlertTriangle className="w-4 h-4 text-rose-400" />
                      <span>{uiText('auto.components.1774')}{momentum.chasing_risk_stocks.length} {uiText('auto.components.1488')}</span>
                    </div>
                    <div className="space-y-1.5 pt-1">
                      {momentum.chasing_risk_stocks.map((stock) => (
                        <div
                          key={stock.code}
                          className="flex items-center justify-between p-2 rounded-lg bg-card/60 border border-rose-500/20 text-xs"
                        >
                          <div className="flex items-center gap-2">
                            <span className="font-semibold text-foreground">{stock.name} ({stock.code})</span>
                            <span className="text-labelToken text-muted-text">{stock.sector}</span>
                          </div>
                          <div className="flex items-center gap-3">
                            <span className="text-muted-text">{uiText('auto.components.1775')}{stock.open_pct}{uiText('auto.components.1776')} {stock.current_pct}%</span>
                            <span className="px-1.5 py-0.5 rounded bg-rose-500/20 text-rose-500 text-caption font-bold">
                              {uiText('auto.components.1777')}
                            </span>
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                ) : (
                  <div className="p-3 rounded-lg bg-emerald-500/10 border border-emerald-500/20 text-xs text-emerald-500 flex items-center gap-2">
                    <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
                    <span>{uiText('auto.components.1778')}</span>
                  </div>
                )}
              </div>
            ) : (
              <div className="py-6 text-center text-xs text-muted-text">
                {uiText('auto.components.1779')}
              </div>
            )}
          </div>

          {/* 阶段 3：盘中防守与均价线 (VWAP) 破位风控 (09:30-15:00) */}
          <div className="rounded-2xl bg-card/60 border border-border/40 p-5 backdrop-blur-md shadow-lg space-y-4">
            <div className="flex items-center justify-between border-b border-border/40 pb-3">
              <div className="flex items-center gap-2">
                <div className="p-1.5 rounded-lg bg-rose-500/10 text-rose-400">
                  <ShieldAlert className="w-4 h-4" />
                </div>
                <div>
                  <h3 className="text-sm font-bold text-foreground flex items-center gap-2">
                    <span>{uiText('auto.components.1780')}</span>
                  </h3>
                  <span className="text-labelToken text-muted-text">
                    {uiText('auto.components.1781')}
                  </span>
                </div>
              </div>

              {defense && (
                <span className={`text-xs px-2.5 py-1 rounded-full font-semibold ${defense.is_defense_triggered ? 'bg-rose-500/20 text-rose-500 border border-rose-500/40' : 'bg-emerald-500/20 text-emerald-500 border border-emerald-500/40'}`}>
                  {defense.is_defense_triggered ? uiText('auto.components.1782') : uiText('auto.components.1783')}
                </span>
              )}
            </div>

            {defense ? (
              <div className="space-y-3">
                <div className={`p-3.5 rounded-xl border text-xs leading-relaxed ${defense.is_defense_triggered ? 'bg-rose-500/10 border-rose-500/30 text-rose-500' : 'bg-surface/40 border-border/30 text-secondary-text'}`}>
                  <div className="font-bold text-foreground mb-1">{defense.defense_title}</div>
                  {defense.defense_advice}
                </div>

                {defense.broken_indices && defense.broken_indices.length > 0 && (
                  <div className="space-y-1.5">
                    <span className="text-labelToken font-semibold text-muted-text">{uiText('auto.components.1784')}</span>
                    {defense.broken_indices.map((idx) => (
                      <div
                        key={idx.code}
                        className="flex items-center justify-between p-2 rounded-lg bg-surface/30 text-xs text-secondary-text border border-border/20"
                      >
                        <span className="font-medium text-foreground">{idx.name}</span>
                        <span className="text-muted-text">{uiText('auto.components.25')} {idx.price} &lt; 均价 {idx.vwap}</span>
                        <span className="text-rose-400 font-semibold">{uiText('auto.components.1785')}{idx.fall_from_high_pct}%</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ) : (
              <div className="py-6 text-center text-xs text-muted-text">
                {uiText('auto.components.1786')}
              </div>
            )}
          </div>

          {/* 阶段 4：分时 VWAP 真假突破识别与分级止盈止损网格 */}
          <div className="rounded-2xl bg-card/60 border border-border/40 p-5 backdrop-blur-md shadow-lg space-y-4">
            <div className="flex items-center justify-between border-b border-border/40 pb-3">
              <div className="flex items-center gap-2">
                <div className="p-1.5 rounded-lg bg-emerald-500/10 text-emerald-400">
                  <TrendingUp className="w-4 h-4" />
                </div>
                <div>
                  <h3 className="text-sm font-bold text-foreground flex items-center gap-2">
                    <span>{uiText('auto.components.1787')}</span>
                  </h3>
                  <span className="text-labelToken text-muted-text">
                    {uiText('auto.components.1788')}
                  </span>
                </div>
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs">
              <div className="p-3 rounded-xl bg-surface/40 border border-border/30 space-y-1">
                <div className="text-muted-text font-medium">{uiText('auto.components.1789')}</div>
                <div className="text-sm font-bold text-emerald-400">+2.5% ~ +3.0% / 1.2×ATR</div>
                <p className="text-labelToken text-muted-text">{uiText('auto.components.1790')}</p>
              </div>

              <div className="p-3 rounded-xl bg-surface/40 border border-border/30 space-y-1">
                <div className="text-muted-text font-medium">{uiText('auto.components.1791')}</div>
                <div className="text-sm font-bold text-blue-400">+5.0% ~ +7.5% / 2.5×ATR</div>
                <p className="text-labelToken text-muted-text">{uiText('auto.components.1792')}</p>
              </div>

              <div className="p-3 rounded-xl bg-surface/40 border border-border/30 space-y-1">
                <div className="text-muted-text font-medium">{uiText('auto.components.1793')}</div>
                <div className="text-sm font-bold text-rose-400">最高点回撤 &gt; 1.5%</div>
                <p className="text-labelToken text-muted-text">{uiText('auto.components.1794')}</p>
              </div>
            </div>
          </div>
        </div>

        {/* 右侧：三大时段作战总则与历史指引列表 */}
        <div className="space-y-6">
          {/* 三大作战节点规则卡 */}
          <div className="rounded-2xl bg-card/60 border border-border/40 p-5 backdrop-blur-md shadow-lg space-y-4">
            <h3 className="text-sm font-bold text-foreground flex items-center gap-2 border-b border-border/40 pb-3">
              <Clock className="w-4 h-4 text-primary" />
              <span>{uiText('auto.components.1795')}</span>
            </h3>

            <div className="space-y-3">
              {data.strategy_timeline?.map((item, idx) => (
                <div
                  key={idx}
                  className="p-3 rounded-xl bg-surface/40 border border-border/30 space-y-1.5 text-xs"
                >
                  <div className="flex items-center justify-between text-primary font-bold">
                    <span>{item.phase_name}</span>
                    <span className="text-caption px-1.5 py-0.2 rounded bg-primary/10 border border-primary/20">
                      {item.time_window}
                    </span>
                  </div>
                  <p className="text-secondary-text text-labelToken leading-relaxed">
                    <strong>{uiText('auto.components.1796')}</strong>{item.focus}
                  </p>
                  <p className="text-muted-text text-labelToken leading-relaxed">
                    <strong>{uiText('auto.components.1797')}</strong>{item.rule}
                  </p>
                </div>
              ))}
            </div>
          </div>

          {/* 历史作战指引回溯 */}
          <div className="rounded-2xl bg-card/60 border border-border/40 p-5 backdrop-blur-md shadow-lg space-y-3">
            <h3 className="text-sm font-bold text-foreground flex items-center gap-2 border-b border-border/40 pb-3">
              <Calendar className="w-4 h-4 text-amber-400" />
              <span>{uiText('auto.components.1798')}</span>
            </h3>

            <div className="space-y-2 max-h-60 overflow-y-auto pr-1">
              {history.map((item) => (
                <button
                  key={item.date}
                  type="button"
                  onClick={() => handleSelectHistory(item.date)}
                  className={`w-full text-left p-2.5 rounded-xl border transition-all text-xs flex items-center justify-between ${selectedDate === item.date ? 'bg-primary/20 border-primary text-foreground' : 'bg-surface/30 hover:bg-hover/60 border-border/30 text-secondary-text'}`}
                >
                  <div>
                    <div className="font-semibold text-foreground">{item.date}</div>
                    <div className="text-caption text-muted-text">{item.tone_label}</div>
                  </div>
                  <div className="flex items-center gap-1.5">
                    {item.authenticity_score && (
                      <span className="text-caption px-1.5 py-0.5 rounded bg-surface text-secondary-text">
                        {item.authenticity_score}{uiText('auto.components.35')}
                      </span>
                    )}
                    <ChevronRight className="w-3.5 h-3.5 text-muted-text" />
                  </div>
                </button>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
