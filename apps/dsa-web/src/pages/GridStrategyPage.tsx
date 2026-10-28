import React, { useState } from 'react';
import type { FormEvent } from 'react';
import { Target, Layers, Calculator, Info, Clock, Play, ArrowRight, ShieldAlert, ArrowDownCircle, BadgeAlert, Activity, CheckCircle2 } from 'lucide-react';
import { gridApi } from '../api/grid';
import type { GridPlan, UnwindingAdvice } from '../api/grid';
import { notification } from '../components/common/Message';

export const GridStrategyPage: React.FC = () => {
    const [activeTab, setActiveTab] = useState<'grid' | 'unwinding'>('grid');

    // Grid form state
    const [gridCode, setGridCode] = useState('');
    const [gridAmount, setGridAmount] = useState('100000');
    const [gridLoading, setGridLoading] = useState(false);
    const [gridResult, setGridResult] = useState<GridPlan | null>(null);

    // Unwinding form state
    const [unwCode, setUnwCode] = useState('');
    const [unwCost, setUnwCost] = useState('');
    const [unwCurrent, setUnwCurrent] = useState('');
    const [unwShares, setUnwShares] = useState('');
    const [unwLoading, setUnwLoading] = useState(false);
    const [unwResult, setUnwResult] = useState<UnwindingAdvice | null>(null);

    const handleGenerateGrid = async (e: FormEvent) => {
        e.preventDefault();
        if (!gridCode) return;
        setGridLoading(true);
        try {
            // Axios post<T> 返回 AxiosResponse<T>，实际数据在 .data 中
            const res = await gridApi.generateGrid(
                gridCode,
                parseFloat(gridAmount) || 100000
            );
            setGridResult(res.data);
        } catch (err: unknown) {
            const msg = err instanceof Error ? err.message : '网格生成失败';
            notification.error(msg);
        } finally {
            setGridLoading(false);
        }
    };

    const handleGenerateUnwinding = async (e: FormEvent) => {
        e.preventDefault();
        if (!unwCode || !unwCost || !unwCurrent || !unwShares) return;
        setUnwLoading(true);
        try {
            const res = await gridApi.generateUnwinding(
                unwCode,
                parseFloat(unwCost),
                parseFloat(unwCurrent),
                parseInt(unwShares, 10)
            );
            setUnwResult(res.data);
        } catch (err: unknown) {
            const msg = err instanceof Error ? err.message : '解套建议生成失败';
            notification.error(msg);
        } finally {
            setUnwLoading(false);
        }
    };

    return (
        <div className="max-w-6xl mx-auto space-y-4">
            <header className="mb-4">
                <h1 className="text-3xl font-bold mb-2 flex items-center gap-3">
                    <div className="p-2 bg-[hsl(var(--primary))]/10 rounded-xl">
                        <Layers className="w-8 h-8 text-[hsl(var(--primary))]" />
                    </div>
                    网格与解套系统
                </h1>
                <p className="text-[hsl(var(--muted-foreground))]">基于底层 ATR 波动率与支撑位的动态网格与分批解套建议生成器。</p>
            </header>

            <div className="flex bg-[hsl(var(--card))] border border-[hsl(var(--border))]/50 rounded-lg p-1 w-fit mb-6 shadow-sm">
                <button
                    className={`px-6 py-2.5 rounded-md text-sm font-medium transition-all ${
                        activeTab === 'grid' 
                        ? 'bg-[hsl(var(--primary))] text-primary-foreground shadow-sm' 
                        : 'text-[hsl(var(--muted-foreground))] hover:bg-[hsl(var(--secondary))]'
                    }`}
                    onClick={() => setActiveTab('grid')}
                >
                    <div className="flex items-center gap-2">
                        <Target className="w-4 h-4" /> 动态网格策略
                    </div>
                </button>
                <button
                    className={`px-6 py-2.5 rounded-md text-sm font-medium transition-all ${
                        activeTab === 'unwinding' 
                        ? 'bg-rose-500 text-white shadow-sm' 
                        : 'text-[hsl(var(--muted-foreground))] hover:bg-[hsl(var(--secondary))]'
                    }`}
                    onClick={() => setActiveTab('unwinding')}
                >
                    <div className="flex items-center gap-2">
                        <ShieldAlert className="w-4 h-4" /> 深套T0解套
                    </div>
                </button>
            </div>

            {/* TAB: GRID */}
            {activeTab === 'grid' && (
                <div className="grid md:grid-cols-12 gap-6 animate-in fade-in zoom-in-95 duration-300">
                    <div className="md:col-span-4 space-y-6">
                        <form onSubmit={handleGenerateGrid} className="bg-[hsl(var(--card))] p-4 rounded-2xl border border-[hsl(var(--border))]/50 shadow-sm space-y-4">
                            <h2 className="text-lg font-bold flex items-center gap-2 mb-4">
                                <Calculator className="w-5 h-5 text-[hsl(var(--primary))]" /> 参数设置
                            </h2>
                            <div className="space-y-4">
                                <div>
                                    <label className="block text-sm font-medium mb-1.5 text-[hsl(var(--foreground))]">股票代码</label>
                                    <input 
                                        type="text" 
                                        className="input-base w-full"
                                        placeholder="如: 600519 或 AAPL"
                                        value={gridCode}
                                        onChange={e => setGridCode(e.target.value)}
                                        required
                                    />
                                </div>
                                <div>
                                    <label className="block text-sm font-medium mb-1.5 text-[hsl(var(--foreground))]">总投资额 (元)</label>
                                    <input 
                                        type="number" 
                                        className="input-base w-full"
                                        value={gridAmount}
                                        onChange={e => setGridAmount(e.target.value)}
                                        min="10000"
                                        step="1000"
                                        required
                                    />
                                </div>
                            </div>
                            <button 
                                type="submit" 
                                className="btn-primary w-full h-11 text-base mt-2 flex items-center justify-center gap-2"
                                disabled={gridLoading}
                            >
                                {gridLoading ? <Clock className="w-5 h-5 animate-spin" /> : <Play className="w-5 h-5" />}
                                测算动态网格
                            </button>
                        </form>

                        <div className="bg-blue-500/10 border border-blue-500/20 p-5 rounded-2xl">
                            <h4 className="font-medium text-blue-400 flex items-center gap-2 mb-2">
                                <Info className="w-4 h-4" /> 网格原理
                            </h4>
                            <p className="text-sm text-blue-300/80 leading-relaxed">
                                系统基于股票最近 60 日的真实波幅 (ATR) 自动测算适合的网格间距，波动越大的股票网格越宽，避免频繁触发无利可图的交易。
                            </p>
                        </div>
                    </div>

                    <div className="md:col-span-8">
                        {gridResult ? (
                            <div className="bg-[hsl(var(--card))] p-6 lg:p-8 rounded-2xl border border-[hsl(var(--border))]/50 shadow-sm">
                                <h3 className="text-xl font-bold mb-6 flex items-center gap-3">
                                    <span className="text-[hsl(var(--primary))]">{gridResult.stock_code}</span> 网格部署计划
                                </h3>
                                
                                <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mb-8">
                                    <div className="p-4 bg-[hsl(var(--background))] rounded-xl border border-[hsl(var(--border))]/30">
                                        <div className="text-xs text-[hsl(var(--muted-foreground))] mb-1">当前基准价</div>
                                        <div className="text-lg font-bold">{gridResult.current_price.toFixed(2)}</div>
                                    </div>
                                    <div className="p-4 bg-[hsl(var(--background))] rounded-xl border border-[hsl(var(--border))]/30">
                                        <div className="text-xs text-[hsl(var(--muted-foreground))] mb-1">网格间距 (ATR)</div>
                                        {/* grid_step_pct 是字符串（如 "2.05%"），直接显示 */}
                                        <div className="text-lg font-bold text-amber-500">{gridResult.grid_step_pct}</div>
                                    </div>
                                    <div className="p-4 bg-[hsl(var(--background))] rounded-xl border border-[hsl(var(--border))]/30">
                                        <div className="text-xs text-[hsl(var(--muted-foreground))] mb-1">ATR 平均幅</div>
                                        <div className="text-lg font-bold">{gridResult.atr_value.toFixed(2)}</div>
                                    </div>
                                    <div className="p-4 bg-[hsl(var(--background))] rounded-xl border border-[hsl(var(--border))]/30">
                                        <div className="text-xs text-[hsl(var(--muted-foreground))] mb-1">网格档数</div>
                                        <div className="text-lg font-bold">{gridResult.grid_levels.length} 档</div>
                                    </div>
                                </div>

                                <div className="space-y-4">
                                    <h4 className="font-bold text-[hsl(var(--foreground))] mb-4 border-b border-[hsl(var(--border))]/50 pb-2">下跌分档买入计划</h4>
                                    <div className="space-y-3">
                                        {/* 后端返回 grid_levels 数组，不是 levels */}
                                        {gridResult.grid_levels.map((lvl) => (
                                            <div key={lvl.level} className="flex flex-wrap md:flex-nowrap items-center justify-between p-4 bg-[hsl(var(--secondary))]/30 hover:bg-[hsl(var(--secondary))]/50 transition-colors rounded-xl border border-[hsl(var(--border))]/30 gap-4">
                                                <div className="flex items-center gap-3 w-full md:w-auto">
                                                    <div className="w-8 h-8 rounded-full bg-[hsl(var(--primary))]/20 text-[hsl(var(--primary))] flex items-center justify-center font-bold text-sm">
                                                        {lvl.level}
                                                    </div>
                                                    <div>
                                                        <div className="text-xs text-[hsl(var(--muted-foreground))]">触发价格&nbsp;<span className="text-gray-400">{lvl.drop_from_current}</span></div>
                                                        <div className="font-bold text-emerald-500">¥{lvl.buy_price.toFixed(2)}</div>
                                                    </div>
                                                </div>
                                                <div className="w-full md:w-auto flex items-center justify-between md:justify-end gap-6 text-sm">
                                                    <div>
                                                        <span className="text-[hsl(var(--muted-foreground))] mr-2">买入</span>
                                                        {/* 后端字段为 shares_to_buy，不是 buy_shares */}
                                                        <span className="font-medium">{lvl.shares_to_buy} 股</span>
                                                    </div>
                                                    <div className="flex items-center gap-2 pl-4 border-l border-[hsl(var(--border))]/50">
                                                        <span className="text-[hsl(var(--muted-foreground))]">反弹卖出价</span>
                                                        <ArrowRight className="w-4 h-4 text-rose-500" />
                                                        {/* 后端字段为 sell_price，不是 sell_target */}
                                                        <span className="font-bold text-rose-500">¥{lvl.sell_price.toFixed(2)}</span>
                                                    </div>
                                                </div>
                                            </div>
                                        ))}
                                    </div>
                                </div>
                                {gridResult.suggestion && (
                                    <p className="mt-4 text-sm text-[hsl(var(--muted-foreground))] bg-[hsl(var(--secondary))]/20 rounded-xl px-4 py-3">
                                        {gridResult.suggestion}
                                    </p>
                                )}
                            </div>
                        ) : (
                            <div className="h-full min-h-[400px] flex flex-col items-center justify-center text-center p-10 border-2 border-dashed border-[hsl(var(--border))]/50 rounded-2xl bg-[hsl(var(--card))]/30">
                                <div className="p-4 rounded-full bg-[hsl(var(--primary))]/5 mb-4">
                                    <Target className="w-12 h-12 text-[hsl(var(--muted-foreground))]/40" />
                                </div>
                                <h3 className="text-lg font-medium text-[hsl(var(--muted-foreground))]">在左侧输入代码开始测算</h3>
                                <p className="text-sm text-[hsl(var(--muted-foreground))]/60 mt-2 max-w-sm">系统将读取历史波动率，为您量身定制网格交易的底仓和价位分布。</p>
                            </div>
                        )}
                    </div>
                </div>
            )}

            {/* TAB: UNWINDING */}
            {activeTab === 'unwinding' && (
                <div className="grid md:grid-cols-12 gap-6 animate-in fade-in zoom-in-95 duration-300">
                    <div className="md:col-span-4 space-y-6">
                        <form onSubmit={handleGenerateUnwinding} className="bg-[hsl(var(--card))] p-4 rounded-2xl border border-[hsl(var(--border))]/50 shadow-sm space-y-4">
                            <h2 className="text-lg font-bold flex items-center gap-2 mb-4">
                                <BadgeAlert className="w-5 h-5 text-rose-500" /> 持仓信息
                            </h2>
                            <div className="space-y-4">
                                <div>
                                    <label className="block text-sm font-medium mb-1.5 text-[hsl(var(--foreground))]">股票代码</label>
                                    <input 
                                        type="text" 
                                        className="input-base w-full"
                                        placeholder="如: 600519"
                                        value={unwCode}
                                        onChange={e => setUnwCode(e.target.value)}
                                        required
                                    />
                                </div>
                                <div>
                                    <label className="block text-sm font-medium mb-1.5 text-[hsl(var(--foreground))]">当前均价 (成本)</label>
                                    <input 
                                        type="number" 
                                        className="input-base w-full"
                                        value={unwCost}
                                        onChange={e => setUnwCost(e.target.value)}
                                        step="0.01"
                                        required
                                    />
                                </div>
                                <div>
                                    <label className="block text-sm font-medium mb-1.5 text-[hsl(var(--foreground))]">最新现价</label>
                                    <input 
                                        type="number" 
                                        className="input-base w-full"
                                        value={unwCurrent}
                                        onChange={e => setUnwCurrent(e.target.value)}
                                        step="0.01"
                                        required
                                    />
                                </div>
                                <div>
                                    <label className="block text-sm font-medium mb-1.5 text-[hsl(var(--foreground))]">被套股数</label>
                                    <input 
                                        type="number" 
                                        className="input-base w-full"
                                        value={unwShares}
                                        onChange={e => setUnwShares(e.target.value)}
                                        step="100"
                                        min="100"
                                        required
                                    />
                                </div>
                            </div>
                            <button 
                                type="submit" 
                                className="w-full h-11 text-base mt-2 flex items-center justify-center gap-2 bg-rose-500 hover:bg-rose-600 text-white rounded-lg font-medium transition-colors"
                                disabled={unwLoading}
                            >
                                {unwLoading ? <Clock className="w-5 h-5 animate-spin" /> : <ShieldAlert className="w-5 h-5" />}
                                生成解套预案
                            </button>
                        </form>
                    </div>

                    <div className="md:col-span-8">
                        {unwResult ? (
                            <div className="bg-[hsl(var(--card))] p-6 lg:p-8 rounded-2xl border border-[hsl(var(--border))]/50 shadow-sm">
                                <div className="flex items-start justify-between mb-8 pb-6 border-b border-[hsl(var(--border))]/50">
                                    <div>
                                        <h3 className="text-xl font-bold flex items-center gap-3 mb-2">
                                            {unwResult.stock_code} 解套行动预案
                                        </h3>
                                        <div className="flex items-center gap-3">
                                            <span className={`px-2.5 py-1 rounded-md text-xs font-bold ${unwResult.status === 'UNDER_WATER' ? 'bg-rose-500/10 text-rose-500' : 'bg-emerald-500/10 text-emerald-500'}`}>
                                                {unwResult.status === 'UNDER_WATER' ? '深水区' : '安全区'}
                                            </span>
                                            <span className="text-[hsl(var(--muted-foreground))] text-sm">当前亏损幅度: <span className="font-bold text-rose-500">{unwResult.loss_pct}</span></span>
                                        </div>
                                    </div>
                                    {unwResult.t0_monitoring_added && (
                                        <div className="flex items-center gap-2 px-3 py-1.5 bg-indigo-500/10 border border-indigo-500/20 text-indigo-400 rounded-lg text-sm">
                                            <Activity className="w-4 h-4" /> 高频 T0 监控已开启
                                        </div>
                                    )}
                                </div>

                                {unwResult.status !== 'UNDER_WATER' ? (
                                    <div className="p-4 bg-emerald-500/10 border border-emerald-500/20 rounded-xl text-emerald-500">
                                        <p className="flex items-center gap-2 font-medium">
                                            <CheckCircle2 className="w-5 h-5" />
                                            {unwResult.advice}
                                        </p>
                                    </div>
                                ) : (
                                    <div className="space-y-8">
                                        <div className="grid md:grid-cols-2 gap-4">
                                            <div className="p-4 bg-[hsl(var(--secondary))]/30 rounded-xl border border-[hsl(var(--border))]/30">
                                                <div className="text-xs text-[hsl(var(--muted-foreground))] mb-1">建议单次 T+0 仓位</div>
                                                <div className="text-xl font-bold">{unwResult.t0_shares_per_trade} 股</div>
                                                <div className="text-xs text-[hsl(var(--muted-foreground))] mt-2">约底仓的 1/4</div>
                                            </div>
                                            <div className="p-4 bg-[hsl(var(--secondary))]/30 rounded-xl border border-[hsl(var(--border))]/30">
                                                <div className="text-xs text-[hsl(var(--muted-foreground))] mb-1">单次预期日内价差</div>
                                                <div className="text-xl font-bold text-emerald-500">¥{unwResult.expected_daily_spread}</div>
                                                <div className="text-xs text-[hsl(var(--muted-foreground))] mt-2">基于 ATR 动态计算</div>
                                            </div>
                                        </div>

                                        {unwResult.unwinding_stages && unwResult.unwinding_stages.length > 0 && (
                                            <div>
                                                <h4 className="font-bold mb-4 flex items-center gap-2">
                                                    <ArrowDownCircle className="w-5 h-5 text-indigo-500" /> 层阶做 T 支撑位计划
                                                </h4>
                                                <div className="space-y-3 relative before:absolute before:inset-0 before:ml-4 before:-translate-x-px md:before:mx-auto md:before:translate-x-0 before:h-full before:w-0.5 before:bg-gradient-to-b before:from-indigo-500/50 before:to-transparent">
                                                    {unwResult.unwinding_stages.map((stage) => (
                                                        <div key={stage.stage} className="relative flex items-center justify-between md:justify-normal md:odd:flex-row-reverse group is-active">
                                                            <div className="flex items-center justify-center w-8 h-8 rounded-full border-4 border-[hsl(var(--card))] bg-indigo-500 text-white font-bold text-xs shadow-sm z-10 shrink-0 md:order-1 md:group-odd:-translate-x-1/2 md:group-even:translate-x-1/2">
                                                                {stage.stage}
                                                            </div>
                                                            <div className="w-[calc(100%-3rem)] md:w-[calc(50%-2rem)] p-4 rounded-xl border border-[hsl(var(--border))]/50 bg-[hsl(var(--background))] shadow-sm group-hover:border-indigo-500/50 transition-colors">
                                                                <div className="flex justify-between items-start mb-2">
                                                                    <div className="text-sm font-bold text-[hsl(var(--foreground))]">触发价: <span className="text-emerald-500">¥{stage.trigger_price}</span></div>
                                                                    <div className="text-xs px-2 py-0.5 rounded-full bg-rose-500/10 text-rose-500">{stage.drop_from_current}</div>
                                                                </div>
                                                                <p className="text-sm text-[hsl(var(--muted-foreground))] mb-3">{stage.action}</p>
                                                                <div className="flex items-center gap-2 text-xs font-medium pt-2 border-t border-[hsl(var(--border))]/50">
                                                                    <span className="text-[hsl(var(--muted-foreground))]">日内反弹目标:</span>
                                                                    <span className="text-rose-500">¥{stage.target_exit}</span>
                                                                </div>
                                                            </div>
                                                        </div>
                                                    ))}
                                                </div>
                                            </div>
                                        )}

                                        <div className="p-4 bg-rose-500/10 border border-rose-500/20 rounded-xl space-y-2">
                                            <h4 className="font-bold text-rose-500 flex items-center gap-2 text-sm">
                                                <ShieldAlert className="w-4 h-4" /> 纪律警告
                                            </h4>
                                            <p className="text-sm text-rose-400/90 leading-relaxed">
                                                {unwResult.risk_warning}
                                            </p>
                                        </div>

                                        <p className="text-xs text-[hsl(var(--muted-foreground))]/70 flex items-start gap-1.5">
                                            <Info className="w-3.5 h-3.5 mt-0.5 shrink-0" /> {unwResult.system_note}
                                        </p>
                                    </div>
                                )}
                            </div>
                        ) : (
                            <div className="h-full min-h-[400px] flex flex-col items-center justify-center text-center p-10 border-2 border-dashed border-[hsl(var(--border))]/50 rounded-2xl bg-[hsl(var(--card))]/30">
                                <div className="p-4 rounded-full bg-rose-500/5 mb-4">
                                    <ShieldAlert className="w-12 h-12 text-rose-500/40" />
                                </div>
                                <h3 className="text-lg font-medium text-[hsl(var(--muted-foreground))]">输入持仓成本分析解套方案</h3>
                                <p className="text-sm text-[hsl(var(--muted-foreground))]/60 mt-2 max-w-sm">融合 K 线支撑位分析，计算单笔做 T 最佳仓位，并自动接入实时异动高频监控。</p>
                            </div>
                        )}
                    </div>
                </div>
            )}
        </div>
    );
};

export default GridStrategyPage;
