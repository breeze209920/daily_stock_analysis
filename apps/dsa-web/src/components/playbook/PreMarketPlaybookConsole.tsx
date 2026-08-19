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
      <div className="flex items-center justify-center py-20 text-slate-400 gap-3">
        <RefreshCw className="w-5 h-5 animate-spin text-primary" />
        <span>正在加载操盘作战指引控制台...</span>
      </div>
    );
  }

  if (!data) {
    return (
      <div className="text-center py-16 text-slate-400">
        <Compass className="w-12 h-12 mx-auto text-slate-500 mb-3" />
        <p className="text-sm">暂无操盘指引数据，点击下方按钮生成</p>
        <button
          type="button"
          onClick={() => handleRefresh()}
          className="mt-4 px-4 py-2 bg-primary text-white rounded-xl text-xs font-semibold shadow-lg hover:bg-primary/90 transition-all"
        >
          立即生成今日指引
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
      <div className="relative overflow-hidden rounded-2xl bg-gradient-to-r from-slate-900/90 via-slate-800/80 to-slate-900/90 border border-slate-700/40 p-5 md:p-6 backdrop-blur-xl shadow-xl">
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          <div className="space-y-2">
            <div className="flex items-center gap-2.5 flex-wrap">
              <div className="p-2 rounded-xl bg-primary/10 text-primary">
                <Compass className="w-5 h-5" />
              </div>
              <h2 className="text-lg font-bold text-slate-100 flex items-center gap-2">
                <span>开盘前 30 分钟操盘作战指引 (Pre-Market Playbook)</span>
              </h2>
              <span className="px-2.5 py-0.5 rounded-full bg-slate-800 border border-slate-700 text-slate-300 text-xs font-medium">
                {data.date}
              </span>
              {selectedDate && (
                <span className="px-2 py-0.5 rounded-md bg-amber-500/20 text-amber-300 text-[11px]">
                  历史复盘模式
                </span>
              )}
            </div>
            <p className="text-xs md:text-sm text-slate-400 leading-relaxed max-w-3xl">
              {data.open_action || '重点监控集合竞价开盘溢价真实性与早盘龙头量能承接，严格执行均价线防守纪律。'}
            </p>
          </div>

          <div className="flex items-center gap-3 shrink-0 flex-wrap">
            <button
              type="button"
              onClick={() => handleRefresh()}
              disabled={refreshing}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium border border-slate-700 transition-all shadow cursor-pointer disabled:opacity-50"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? 'animate-spin text-primary' : ''}`} />
              <span>{refreshing ? '正在扫描...' : '实时扫描'}</span>
            </button>
            {selectedDate && (
              <button
                type="button"
                onClick={() => { setSelectedDate(''); loadData(); }}
                className="px-3 py-1.5 rounded-xl bg-primary/15 text-primary text-xs font-medium hover:bg-primary/25 transition-all"
              >
                返回今日
              </button>
            )}
          </div>
        </div>

        {/* 关键作战指标标尺 */}
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 mt-5 pt-4 border-t border-slate-700/50">
          <div className="p-3 rounded-xl bg-slate-800/40 border border-slate-700/30">
            <span className="text-[11px] text-slate-400 flex items-center gap-1">
              <TrendingUp className="w-3.5 h-3.5 text-blue-400" />
              市场基调
            </span>
            <div className="text-sm font-bold text-slate-100 mt-1 truncate">
              {data.tone_label || '中性平稳'}
            </div>
          </div>

          <div className="p-3 rounded-xl bg-slate-800/40 border border-slate-700/30">
            <span className="text-[11px] text-slate-400 flex items-center gap-1">
              <Activity className="w-3.5 h-3.5 text-amber-400" />
              富时 A50 期指
            </span>
            <div className="text-sm font-bold mt-1 flex items-center gap-1.5">
              <span className="text-slate-100">{data.a50_quote?.price || 0}</span>
              <span className={`text-xs ${Number(data.a50_quote?.change_pct || 0) >= 0 ? 'text-red-400' : 'text-emerald-400'}`}>
                {Number(data.a50_quote?.change_pct || 0) >= 0 ? '+' : ''}
                {data.a50_quote?.change_pct}%
              </span>
            </div>
          </div>

          <div className="p-3 rounded-xl bg-slate-800/40 border border-slate-700/30">
            <span className="text-[11px] text-slate-400 flex items-center gap-1">
              <DollarSign className="w-3.5 h-3.5 text-emerald-400" />
              建议仓位
            </span>
            <div className="text-sm font-bold text-slate-100 mt-1 truncate">
              {data.suggested_position || '40%~50%'}
            </div>
          </div>

          <div className="p-3 rounded-xl bg-slate-800/40 border border-slate-700/30">
            <span className="text-[11px] text-slate-400 flex items-center gap-1">
              <ShieldAlert className="w-3.5 h-3.5 text-rose-400" />
              机动现金防守线
            </span>
            <div className="text-sm font-bold text-emerald-400 mt-1">
              ≥ {data.min_cash_ratio || 30}% (强制保留)
            </div>
          </div>
        </div>
      </div>

      {/* ── 四阶段作战时间轴与核心监控面板 ── */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* 左侧两大核心评估卡片 */}
        <div className="lg:col-span-2 space-y-6">
          {/* 阶段 1：集合竞价溢价真实性评估 (09:15-09:25) */}
          <div className="rounded-2xl bg-slate-900/60 border border-slate-700/40 p-5 backdrop-blur-md shadow-lg space-y-4">
            <div className="flex items-center justify-between border-b border-slate-700/40 pb-3">
              <div className="flex items-center gap-2">
                <div className="p-1.5 rounded-lg bg-amber-500/10 text-amber-400">
                  <Flame className="w-4 h-4" />
                </div>
                <div>
                  <h3 className="text-sm font-bold text-slate-100 flex items-center gap-2">
                    <span>集合竞价 (09:15-09:25) 溢价真实性评估</span>
                    {auction?.authenticity_label && (
                      <span className="text-xs px-2 py-0.5 rounded-full bg-slate-800 border border-slate-700 text-slate-300 font-normal">
                        {auction.authenticity_label}
                      </span>
                    )}
                  </h3>
                  <span className="text-[11px] text-slate-400">
                    北向撮合意向 + 富时 A50 期指 + 龙头竞价量比交叉验证
                  </span>
                </div>
              </div>

              {auction && (
                <div className="flex flex-col items-end">
                  <span className="text-xs text-slate-400">可信度评分</span>
                  <span className={`text-lg font-black ${auction.authenticity_score >= 70 ? 'text-emerald-400' : auction.authenticity_score <= 45 ? 'text-rose-400' : 'text-amber-400'}`}>
                    {auction.authenticity_score} <span className="text-xs font-normal text-slate-400">/ 100</span>
                  </span>
                </div>
              )}
            </div>

            {auction ? (
              <div className="space-y-3">
                <div className="p-3.5 rounded-xl bg-slate-800/40 border border-slate-700/30 text-xs text-slate-300 leading-relaxed">
                  <div className="font-semibold text-slate-200 mb-1 flex items-center gap-1.5">
                    <CheckCircle2 className="w-3.5 h-3.5 text-primary" />
                    <span>研判推导与定性：</span>
                  </div>
                  {auction.assessment}
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                  <div className="p-2.5 rounded-lg bg-slate-800/30 border border-slate-700/20">
                    <span className="text-[11px] text-slate-400">富时 A50 期指</span>
                    <div className="text-xs font-bold text-slate-200 mt-0.5">
                      {auction.data_sources?.a50?.change_pct >= 0 ? '+' : ''}
                      {auction.data_sources?.a50?.change_pct}%
                    </div>
                  </div>
                  <div className="p-2.5 rounded-lg bg-slate-800/30 border border-slate-700/20">
                    <span className="text-[11px] text-slate-400">北向撮合意向</span>
                    <div className="text-xs font-bold text-slate-200 mt-0.5">
                      {auction.data_sources?.northbound?.net_flow_str} ({auction.data_sources?.northbound?.intensity})
                    </div>
                  </div>
                  <div className="p-2.5 rounded-lg bg-slate-800/30 border border-slate-700/20">
                    <span className="text-[11px] text-slate-400">科技/权重龙头竞价</span>
                    <div className="text-xs font-bold text-slate-200 mt-0.5">
                      科技 {auction.data_sources?.leaders_auction?.tech_avg_pct}% · 权重 {auction.data_sources?.leaders_auction?.weight_avg_pct}%
                    </div>
                  </div>
                </div>

                <div className="text-xs text-amber-300/90 bg-amber-500/10 border border-amber-500/20 p-2.5 rounded-lg">
                  💡 <strong>操作指令：</strong>{auction.action_advice}
                </div>
              </div>
            ) : (
              <div className="py-6 text-center text-xs text-slate-400">
                09:15 集合竞价开始后将自动采集并输出真实性报告
              </div>
            )}
          </div>

          {/* 阶段 2：开盘前 15 分钟龙头量能承接与虚高预警 (09:30-09:45) */}
          <div className="rounded-2xl bg-slate-900/60 border border-slate-700/40 p-5 backdrop-blur-md shadow-lg space-y-4">
            <div className="flex items-center justify-between border-b border-slate-700/40 pb-3">
              <div className="flex items-center gap-2">
                <div className="p-1.5 rounded-lg bg-blue-500/10 text-blue-400">
                  <BarChart2 className="w-4 h-4" />
                </div>
                <div>
                  <h3 className="text-sm font-bold text-slate-100 flex items-center gap-2">
                    <span>开盘前 15 分钟 (09:30-09:45) 龙头量能承接与虚高预警</span>
                    {momentum?.intake_label && (
                      <span className="text-xs px-2 py-0.5 rounded-full bg-slate-800 border border-slate-700 text-slate-300 font-normal">
                        {momentum.intake_label}
                      </span>
                    )}
                  </h3>
                  <span className="text-[11px] text-slate-400">
                    监控科技与权重龙头量能承接，自动标记集合竞价虚高个股
                  </span>
                </div>
              </div>

              {momentum && (
                <div className="flex items-center gap-2">
                  <span className="text-xs px-2 py-1 rounded-md bg-slate-800 text-slate-300 font-medium">
                    承接评分：{momentum.overall_intake_score}分
                  </span>
                </div>
              )}
            </div>

            {momentum ? (
              <div className="space-y-3">
                <div className="grid grid-cols-2 gap-3">
                  <div className="p-3 rounded-xl bg-slate-800/40 border border-slate-700/30">
                    <span className="text-[11px] text-slate-400">科技龙头健康度 (半导体/算力)</span>
                    <div className="text-sm font-bold text-blue-400 mt-1">
                      {momentum.tech_health_pct}% 标的多头承接
                    </div>
                  </div>
                  <div className="p-3 rounded-xl bg-slate-800/40 border border-slate-700/30">
                    <span className="text-[11px] text-slate-400">权重蓝筹健康度 (金融/中字头)</span>
                    <div className="text-sm font-bold text-indigo-400 mt-1">
                      {momentum.weight_health_pct}% 标的多头承接
                    </div>
                  </div>
                </div>

                {/* 虚高个股风险警示榜 */}
                {momentum.chasing_risk_stocks && momentum.chasing_risk_stocks.length > 0 ? (
                  <div className="p-3.5 rounded-xl bg-rose-500/10 border border-rose-500/25 space-y-2">
                    <div className="flex items-center gap-1.5 text-xs font-bold text-rose-400">
                      <AlertTriangle className="w-4 h-4 text-rose-400" />
                      <span>【追买风险预警】集合竞价虚高无承接标的（{momentum.chasing_risk_stocks.length} 只）</span>
                    </div>
                    <div className="space-y-1.5 pt-1">
                      {momentum.chasing_risk_stocks.map((stock) => (
                        <div
                          key={stock.code}
                          className="flex items-center justify-between p-2 rounded-lg bg-slate-900/60 border border-rose-500/20 text-xs"
                        >
                          <div className="flex items-center gap-2">
                            <span className="font-semibold text-slate-200">{stock.name} ({stock.code})</span>
                            <span className="text-[11px] text-slate-400">{stock.sector}</span>
                          </div>
                          <div className="flex items-center gap-3">
                            <span className="text-slate-400">开盘 +{stock.open_pct}% → 现 {stock.current_pct}%</span>
                            <span className="px-1.5 py-0.5 rounded bg-rose-500/20 text-rose-300 text-[10px] font-bold">
                              严禁追高
                            </span>
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                ) : (
                  <div className="p-3 rounded-lg bg-emerald-500/10 border border-emerald-500/20 text-xs text-emerald-300 flex items-center gap-2">
                    <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
                    <span>当前无高开虚高跳水标的，早盘龙头承接力健康。</span>
                  </div>
                )}
              </div>
            ) : (
              <div className="py-6 text-center text-xs text-slate-400">
                09:30 开盘后将自动计算 15 分钟龙头量能承接率
              </div>
            )}
          </div>

          {/* 阶段 3：盘中防守与均价线 (VWAP) 破位风控 (09:30-15:00) */}
          <div className="rounded-2xl bg-slate-900/60 border border-slate-700/40 p-5 backdrop-blur-md shadow-lg space-y-4">
            <div className="flex items-center justify-between border-b border-slate-700/40 pb-3">
              <div className="flex items-center gap-2">
                <div className="p-1.5 rounded-lg bg-rose-500/10 text-rose-400">
                  <ShieldAlert className="w-4 h-4" />
                </div>
                <div>
                  <h3 className="text-sm font-bold text-slate-100 flex items-center gap-2">
                    <span>盘中防守与止损：分时均价线 (VWAP) 风控机制</span>
                  </h3>
                  <span className="text-[11px] text-slate-400">
                    若外围传导偏暖但 A 股冲高回落跌破均价线，严格启动防守纪律，保留机动现金
                  </span>
                </div>
              </div>

              {defense && (
                <span className={`text-xs px-2.5 py-1 rounded-full font-semibold ${defense.is_defense_triggered ? 'bg-rose-500/20 text-rose-300 border border-rose-500/40' : 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/40'}`}>
                  {defense.is_defense_triggered ? '🚨 防守纪律生效中' : '✅ 均线支撑正常'}
                </span>
              )}
            </div>

            {defense ? (
              <div className="space-y-3">
                <div className={`p-3.5 rounded-xl border text-xs leading-relaxed ${defense.is_defense_triggered ? 'bg-rose-500/10 border-rose-500/30 text-rose-200' : 'bg-slate-800/40 border-slate-700/30 text-slate-300'}`}>
                  <div className="font-bold text-slate-100 mb-1">{defense.defense_title}</div>
                  {defense.defense_advice}
                </div>

                {defense.broken_indices && defense.broken_indices.length > 0 && (
                  <div className="space-y-1.5">
                    <span className="text-[11px] font-semibold text-slate-400">破均线指数列表：</span>
                    {defense.broken_indices.map((idx) => (
                      <div
                        key={idx.code}
                        className="flex items-center justify-between p-2 rounded-lg bg-slate-800/30 text-xs text-slate-300 border border-slate-700/20"
                      >
                        <span className="font-medium text-slate-200">{idx.name}</span>
                        <span className="text-slate-400">现价 {idx.price} &lt; 均价 {idx.vwap}</span>
                        <span className="text-rose-400 font-semibold">自高点回落 -{idx.fall_from_high_pct}%</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ) : (
              <div className="py-6 text-center text-xs text-slate-400">
                盘中持续监控分时均价线与冲高回落风控指标
              </div>
            )}
          </div>

          {/* 阶段 4：分时 VWAP 真假突破识别与分级止盈止损网格 */}
          <div className="rounded-2xl bg-slate-900/60 border border-slate-700/40 p-5 backdrop-blur-md shadow-lg space-y-4">
            <div className="flex items-center justify-between border-b border-slate-700/40 pb-3">
              <div className="flex items-center gap-2">
                <div className="p-1.5 rounded-lg bg-emerald-500/10 text-emerald-400">
                  <TrendingUp className="w-4 h-4" />
                </div>
                <div>
                  <h3 className="text-sm font-bold text-slate-100 flex items-center gap-2">
                    <span>分时量价真假突破与分级止盈网格 (Tiered Targets)</span>
                  </h3>
                  <span className="text-[11px] text-slate-400">
                    放量真突破确认买点，缩量假突破诱多扣分，动态分级止盈锁定利润
                  </span>
                </div>
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs">
              <div className="p-3 rounded-xl bg-slate-800/40 border border-slate-700/30 space-y-1">
                <div className="text-slate-400 font-medium">第一止盈档 (落袋 50%)</div>
                <div className="text-sm font-bold text-emerald-400">+2.5% ~ +3.0% / 1.2×ATR</div>
                <p className="text-[11px] text-slate-400">达到后锁定半仓利润，余仓上移止损线</p>
              </div>

              <div className="p-3 rounded-xl bg-slate-800/40 border border-slate-700/30 space-y-1">
                <div className="text-slate-400 font-medium">第二止盈档 (利润奔跑)</div>
                <div className="text-sm font-bold text-blue-400">+5.0% ~ +7.5% / 2.5×ATR</div>
                <p className="text-[11px] text-slate-400">顺势持有至分时跌破 VWAP 均价线清仓</p>
              </div>

              <div className="p-3 rounded-xl bg-slate-800/40 border border-slate-700/30 space-y-1">
                <div className="text-slate-400 font-medium">动态跟踪止损 (Trailing Stop)</div>
                <div className="text-sm font-bold text-rose-400">最高点回撤 &gt; 1.5%</div>
                <p className="text-[11px] text-slate-400">盈利后回落至保本线强制平仓，杜绝盈利转亏损</p>
              </div>
            </div>
          </div>
        </div>

        {/* 右侧：三大时段作战总则与历史指引列表 */}
        <div className="space-y-6">
          {/* 三大作战节点规则卡 */}
          <div className="rounded-2xl bg-slate-900/60 border border-slate-700/40 p-5 backdrop-blur-md shadow-lg space-y-4">
            <h3 className="text-sm font-bold text-slate-100 flex items-center gap-2 border-b border-slate-700/40 pb-3">
              <Clock className="w-4 h-4 text-primary" />
              <span>三大作战节点执行纪律</span>
            </h3>

            <div className="space-y-3">
              {data.strategy_timeline?.map((item, idx) => (
                <div
                  key={idx}
                  className="p-3 rounded-xl bg-slate-800/40 border border-slate-700/30 space-y-1.5 text-xs"
                >
                  <div className="flex items-center justify-between text-primary font-bold">
                    <span>{item.phase_name}</span>
                    <span className="text-[10px] px-1.5 py-0.2 rounded bg-primary/10 border border-primary/20">
                      {item.time_window}
                    </span>
                  </div>
                  <p className="text-slate-300 text-[11px] leading-relaxed">
                    <strong>重点：</strong>{item.focus}
                  </p>
                  <p className="text-slate-400 text-[11px] leading-relaxed">
                    <strong>纪律：</strong>{item.rule}
                  </p>
                </div>
              ))}
            </div>
          </div>

          {/* 历史作战指引回溯 */}
          <div className="rounded-2xl bg-slate-900/60 border border-slate-700/40 p-5 backdrop-blur-md shadow-lg space-y-3">
            <h3 className="text-sm font-bold text-slate-100 flex items-center gap-2 border-b border-slate-700/40 pb-3">
              <Calendar className="w-4 h-4 text-amber-400" />
              <span>历史操盘指引回溯</span>
            </h3>

            <div className="space-y-2 max-h-60 overflow-y-auto pr-1">
              {history.map((item) => (
                <button
                  key={item.date}
                  type="button"
                  onClick={() => handleSelectHistory(item.date)}
                  className={`w-full text-left p-2.5 rounded-xl border transition-all text-xs flex items-center justify-between ${selectedDate === item.date ? 'bg-primary/20 border-primary text-slate-100' : 'bg-slate-800/30 hover:bg-slate-800/60 border-slate-700/30 text-slate-300'}`}
                >
                  <div>
                    <div className="font-semibold text-slate-200">{item.date}</div>
                    <div className="text-[10px] text-slate-400">{item.tone_label}</div>
                  </div>
                  <div className="flex items-center gap-1.5">
                    {item.authenticity_score && (
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-300">
                        {item.authenticity_score}分
                      </span>
                    )}
                    <ChevronRight className="w-3.5 h-3.5 text-slate-500" />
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
