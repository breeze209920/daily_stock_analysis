import React, { useState, useEffect } from 'react';
import { Play, Activity, TrendingUp, AlertTriangle, CheckCircle, RefreshCw } from 'lucide-react';
import { Card } from '../common';
import { backtestApi } from '../../api/backtest';
import type { AsyncBacktestSubmitRequest, AsyncBacktestStatusResponse } from '../../types/backtest';
import { EquityCurveChart } from './EquityCurveChart';
import { uiText } from '../../i18n/translate';

type StrategyType = 'macd' | 'boll' | 'kdj';

export const QuantBacktestPanel: React.FC = () => {
  const [strategy, setStrategy] = useState<StrategyType>('macd');
  const [code, setCode] = useState('sh000001');
  const [startDate, setStartDate] = useState('2023-01-01');
  const [endDate, setEndDate] = useState('2024-01-01');
  
  // MACD Params
  const [fastPeriod, setFastPeriod] = useState(12);
  const [slowPeriod, setSlowPeriod] = useState(26);
  const [signalPeriod, setSignalPeriod] = useState(9);
  
  // Task State
  const [taskId, setTaskId] = useState<string | null>(null);
  const [status, setStatus] = useState<AsyncBacktestStatusResponse['status'] | 'idle'>('idle');
  const [result, setResult] = useState<AsyncBacktestStatusResponse['result'] | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Polling logic
  useEffect(() => {
    let interval: ReturnType<typeof setInterval>;
    
    if (taskId && (status === 'pending' || status === 'started')) {
      interval = setInterval(async () => {
        try {
          const res = await backtestApi.getBacktestTaskStatus(taskId);
          setStatus(res.status);
          if (res.status === 'success') {
            setResult(res.result);
            clearInterval(interval);
          } else if (res.status === 'failure') {
            setError(res.error || '回测任务执行失败');
            clearInterval(interval);
          }
        } catch (err: unknown) {
          setError(err instanceof Error ? err.message : '轮询任务状态失败');
          setStatus('failure');
          clearInterval(interval);
        }
      }, 1500); // 轮询间隔 1.5 秒
    }
    
    return () => clearInterval(interval);
  }, [taskId, status]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setResult(null);
    setStatus('pending');
    
    let params: Record<string, unknown> = {};
    if (strategy === 'macd') {
      params = { fast_period: fastPeriod, slow_period: slowPeriod, signal_period: signalPeriod };
    }
    
    const request: AsyncBacktestSubmitRequest = {
      strategyName: strategy,
      code,
      startDate,
      endDate,
      params,
    };
    
    try {
      const res = await backtestApi.submitAsyncBacktest(request);
      setTaskId(res.taskId);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : '提交回测任务失败');
      setStatus('idle');
    }
  };

  const isRunning = status === 'pending' || status === 'started';

  return (
    <div className="flex min-h-0 w-full min-w-0 flex-col gap-4 md:flex-row md:gap-6">
      {/* 侧边栏：参数配置 */}
      <Card className="flex w-full min-w-0 flex-shrink-0 flex-col gap-5 border-border/50 bg-card/50 p-4 backdrop-blur sm:p-5 md:w-80 md:gap-6">
        <div>
          <h2 className="text-lg font-bold text-foreground mb-1 flex items-center gap-2">
            <Activity className="w-5 h-5 text-primary" />
            {uiText('auto.components.47')}
          </h2>
          <p className="text-xs text-muted-text">{uiText('auto.components.48')}</p>
        </div>

        <form onSubmit={handleSubmit} className="flex flex-col gap-5 flex-1">
          <div className="space-y-4">
            <div className="flex flex-col gap-1.5">
              <label htmlFor="backtest-code" className="text-xs font-semibold text-muted-foreground">{uiText('auto.components.49')}</label>
              <input
                id="backtest-code"
                type="text"
                value={code}
                onChange={e => setCode(e.target.value)}
                className="input-surface input-focus-glow h-10 w-full rounded-lg border bg-transparent px-3 text-sm"
                required
              />
            </div>
            
            <div className="grid min-w-0 grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="flex min-w-0 flex-col gap-1.5">
                <label htmlFor="backtest-start" className="text-xs font-semibold text-muted-foreground">{uiText('auto.components.50')}</label>
                <input
                  id="backtest-start"
                  type="date"
                  value={startDate}
                  onChange={e => setStartDate(e.target.value)}
                  className="input-surface input-focus-glow h-10 min-w-0 w-full max-w-full rounded-lg border bg-transparent px-3 text-sm"
                  required
                />
              </div>
              <div className="flex min-w-0 flex-col gap-1.5">
                <label htmlFor="backtest-end" className="text-xs font-semibold text-muted-foreground">{uiText('auto.components.51')}</label>
                <input
                  id="backtest-end"
                  type="date"
                  value={endDate}
                  onChange={e => setEndDate(e.target.value)}
                  className="input-surface input-focus-glow h-10 min-w-0 w-full max-w-full rounded-lg border bg-transparent px-3 text-sm"
                  required
                />
              </div>
            </div>

            <div className="flex flex-col gap-1.5 mt-4">
              <label htmlFor="backtest-strategy" className="text-xs font-semibold text-muted-foreground">{uiText('auto.components.52')}</label>
              <select
                id="backtest-strategy"
                value={strategy}
                onChange={e => setStrategy(e.target.value as StrategyType)}
                className="input-surface input-focus-glow h-10 w-full rounded-lg border bg-transparent px-3 text-sm outline-none"
              >
                <option value="macd">{uiText('auto.components.53')}</option>
                <option value="boll">{uiText('auto.components.54')}</option>
                <option value="kdj">{uiText('auto.components.55')}</option>
              </select>
            </div>

            {/* 动态超参表单 (以 MACD 为例) */}
            {strategy === 'macd' && (
              <div className="p-4 bg-muted/30 rounded-lg border border-border/40 space-y-3 mt-2">
                <h3 className="text-xs font-bold text-muted-text uppercase tracking-wider mb-2">{uiText('auto.components.56')}</h3>
                <div className="flex items-center justify-between gap-4">
                  <label htmlFor="backtest-fast" className="text-xs text-foreground font-medium">{uiText('auto.components.57')}</label>
                  <input id="backtest-fast" type="number" value={fastPeriod} onChange={e => setFastPeriod(Number(e.target.value))} className="w-20 input-surface h-8 rounded px-2 text-xs text-right" />
                </div>
                <div className="flex items-center justify-between gap-4">
                  <label htmlFor="backtest-slow" className="text-xs text-foreground font-medium">{uiText('auto.components.58')}</label>
                  <input id="backtest-slow" type="number" value={slowPeriod} onChange={e => setSlowPeriod(Number(e.target.value))} className="w-20 input-surface h-8 rounded px-2 text-xs text-right" />
                </div>
                <div className="flex items-center justify-between gap-4">
                  <label htmlFor="backtest-signal" className="text-xs text-foreground font-medium">{uiText('auto.components.59')}</label>
                  <input id="backtest-signal" type="number" value={signalPeriod} onChange={e => setSignalPeriod(Number(e.target.value))} className="w-20 input-surface h-8 rounded px-2 text-xs text-right" />
                </div>
              </div>
            )}
            
            {/* BOLL 和 KDJ 简略处理，真实场景下同理添加 */}
            {(strategy === 'boll' || strategy === 'kdj') && (
              <div className="p-4 bg-muted/30 rounded-lg border border-border/40 mt-2">
                <p className="text-xs text-muted-text text-center py-2">{uiText('auto.components.60')}</p>
              </div>
            )}
          </div>

          <div className="mt-auto pt-6">
            <button
              type="submit"
              disabled={isRunning}
              className="w-full h-12 flex items-center justify-center gap-2 bg-primary text-primary-foreground font-semibold rounded-xl shadow-lg hover:shadow-primary/25 hover:bg-primary/90 transition-all disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {isRunning ? (
                <>
                  <RefreshCw className="w-4 h-4 animate-spin" />
                  {uiText('auto.components.61')}
                </>
              ) : (
                <>
                  <Play className="w-4 h-4 fill-current" />
                  {uiText('auto.components.62')}
                </>
              )}
            </button>
          </div>
        </form>
      </Card>

      {/* 主数据面板 */}
      <div className="flex min-w-0 flex-1 flex-col gap-4 md:gap-6">
        
        {/* 状态栏 */}
        {status !== 'idle' && (
          <div className={`px-4 py-3 rounded-lg border flex items-center gap-3 ${
            status === 'success' ? 'bg-green-500/10 border-green-500/20 text-green-600 dark:text-green-400' :
            status === 'failure' ? 'bg-red-500/10 border-red-500/20 text-red-600 dark:text-red-400' :
            'bg-blue-500/10 border-blue-500/20 text-blue-600 dark:text-blue-400'
          }`}>
            {status === 'success' ? <CheckCircle className="w-5 h-5" /> : 
             status === 'failure' ? <AlertTriangle className="w-5 h-5" /> : 
             <RefreshCw className="w-5 h-5 animate-spin" />}
            <div className="flex flex-col">
              <span className="font-semibold text-sm">
                {status === 'success' ? uiText('auto.components.63') : status === 'failure' ? uiText('auto.components.64') : uiText('auto.components.65')}
              </span>
              {(status === 'pending' || status === 'started') && (
                <span className="text-xs opacity-80">Task ID: {taskId}</span>
              )}
              {error && <span className="text-xs opacity-80">{error}</span>}
            </div>
          </div>
        )}

        {/* 结果大屏 */}
        {result && (
          <div className="flex flex-col gap-6 animate-fade-in">
            {/* 指标卡片 */}
            <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
              <Card className="p-4 flex flex-col gap-1 border-border/50">
                <span className="text-xs font-semibold text-muted-text uppercase tracking-wider">{uiText('auto.components.66')}</span>
                <span className={`text-2xl font-bold ${result.metrics.total_return_pct >= 0 ? 'text-red-500' : 'text-green-500'}`}>
                  {result.metrics.total_return_pct >= 0 ? '+' : ''}{result.metrics.total_return_pct.toFixed(2)}%
                </span>
              </Card>
              <Card className="p-4 flex flex-col gap-1 border-border/50">
                <span className="text-xs font-semibold text-muted-text uppercase tracking-wider">{uiText('auto.components.67')}</span>
                <span className="text-2xl font-bold text-green-500">
                  {result.metrics.max_drawdown_pct.toFixed(2)}%
                </span>
              </Card>
              <Card className="p-4 flex flex-col gap-1 border-border/50">
                <span className="text-xs font-semibold text-muted-text uppercase tracking-wider">{uiText('auto.components.68')}</span>
                <span className="text-2xl font-bold text-foreground">
                  {result.metrics.win_rate_pct.toFixed(2)}%
                </span>
              </Card>
              <Card className="p-4 flex flex-col gap-1 border-border/50">
                <span className="text-xs font-semibold text-muted-text uppercase tracking-wider">{uiText('auto.components.69')}</span>
                <span className="text-2xl font-bold text-foreground">
                  {result.metrics.sharpe_ratio.toFixed(2)}
                </span>
              </Card>
            </div>

            {/* 资金曲线 */}
            <Card className="p-5 flex flex-col gap-4 border-border/50 flex-1 min-h-[400px]">
              <div className="flex items-center gap-2">
                <TrendingUp className="w-5 h-5 text-primary" />
                <h3 className="font-bold text-foreground">{uiText('auto.components.70')}</h3>
              </div>
              <div className="flex-1 w-full bg-background rounded-lg border border-border/40 p-2">
                <EquityCurveChart data={result.equity_curve} height={380} />
              </div>
            </Card>
          </div>
        )}
        
        {/* 空状态占位 */}
        {!result && status !== 'pending' && status !== 'started' && (
          <div className="flex min-h-[260px] flex-1 items-center justify-center rounded-xl border-2 border-dashed border-border/50 bg-card/20 p-5">
            <div className="flex flex-col items-center text-muted-text/60 gap-3">
              <Activity className="w-12 h-12" />
              <p className="text-sm font-medium tracking-wide">{uiText('auto.components.71')}</p>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
