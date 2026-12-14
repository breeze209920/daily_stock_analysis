import React, { useState, useEffect, useCallback } from 'react';
import { trackedPredictionsApi } from '../../api/trackedPredictions';
import { Trash2, ScanLine, Activity, RefreshCw } from 'lucide-react';
import { klineApi } from '../../api/kline';
import { Modal } from '../common';
import { InlineAlert } from '../common/InlineAlert';
import { ForecastAccuracySummary } from '../common/predict/ForecastAccuracySummary';
import { uiText } from '../../i18n/translate';

export const TrackedPredictionsPanel: React.FC = () => {
  const [predictions, setPredictions] = useState<any[]>([]);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [sortedPredictions, setSortedPredictions] = useState<any[]>([]);
  const [isSortLocked, setIsSortLocked] = useState(true);
  
  const [isVerifying, setIsVerifying] = useState(false);
  const [verifyingId, setVerifyingId] = useState<number | null>(null);
  const [winRate, setWinRate] = useState(0);
  const [loading, setLoading] = useState(true);
  const [currentQuotes, setCurrentQuotes] = useState<Record<string, number>>({});

  const calculateWinRate = useCallback((data: any[]) => {
    const hits = data.filter(p => p.hit_status === 'hit').length;
    const resolved = data.filter(p => p.hit_status === 'hit' || p.hit_status === 'miss').length;
    setWinRate(resolved > 0 ? Math.round((hits / resolved) * 100) : 0);
  }, []);

  const fetchData = useCallback(async () => {
    try {
      setLoading(true);
      const data = await trackedPredictionsApi.getTrackedPredictions(100);
      setPredictions(data);
      calculateWinRate(data);
    } catch (err) {
      console.warn('Failed to load tracked predictions', err);
      setErrorMsg('预测台账加载失败，请稍后重试');
    } finally {
      setLoading(false);
    }
  }, [calculateWinRate]);

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  // 高频轮询实时行情
  useEffect(() => {
    let alive = true;
    let isFetching = false;
    let timeoutId: ReturnType<typeof setTimeout>;

    const fetchQuotes = async () => {
      if (!alive || predictions.length === 0) return;
      if (isFetching) return;
      isFetching = true;
      const codes = predictions.map(p => p.code);
      try {
        const resp = await klineApi.getRealtimeQuotesBatch(codes);
        if (!alive) return;
        if (resp && resp.items) {
          const quotesMap: Record<string, number> = {};
          resp.items.forEach(q => {
            if (q.price !== undefined && q.price !== null) {
              quotesMap[q.stockCode] = q.price;
            }
          });
          setCurrentQuotes(quotesMap);
        }
      } catch (err) {
        console.warn('Failed to fetch realtime quotes in TrackedPredictionsPanel', err);
      } finally {
        isFetching = false;
        // 关键：卸载后不再续排。否则请求在飞时卸载，finally 会再排一个 setTimeout，
        // 而 cleanup 已经跑过，新定时器无人回收 —— 会一直每 10s 请求并对已卸载组件 setState。
        if (alive) timeoutId = setTimeout(fetchQuotes, 10000);
      }
    };

    fetchQuotes();
    return () => {
      alive = false;
      clearTimeout(timeoutId);
    };
  }, [predictions]);

  // 排序核心计算器：根据当前时价或结算价的涨幅，从高到低进行降序排列
  const getSortedData = useCallback((baseData: any[], quotes: Record<string, number>) => {
    return [...baseData].sort((a, b) => {
      const isVerifiedA = a.hit_status !== 'pending' && a.hit_status != null;
      const priceA = isVerifiedA ? a.verification_price : quotes[a.code];
      const diffA = priceA !== undefined && priceA !== null ? (priceA - a.prediction_price) : 0;
      const pctA = a.prediction_price ? (diffA / a.prediction_price) * 100 : 0;

      const isVerifiedB = b.hit_status !== 'pending' && b.hit_status != null;
      const priceB = isVerifiedB ? b.verification_price : quotes[b.code];
      const diffB = priceB !== undefined && priceB !== null ? (priceB - b.prediction_price) : 0;
      const pctB = b.prediction_price ? (diffB / b.prediction_price) * 100 : 0;

      return pctB - pctA;
    });
  }, []);

  // 响应式排序触发链：平滑缓冲处理
  useEffect(() => {
    if (!isSortLocked) {
      // 1. 未锁定时：任何实时行情或底册变化都将立刻触发重新排序与平滑重排
      setSortedPredictions(getSortedData(predictions, currentQuotes));
    } else {
      // 2. 锁定时：只有在物理底册变化（比如删除个股、初次载入）时才重排序，实时价格 quotes 跳动仅局部更新文字而不改变物理顺序
      setSortedPredictions(prev => {
        const prevIds = prev.map(p => p.id).join(',');
        const currentIds = predictions.map(p => p.id).join(',');
        if (prevIds !== currentIds || prev.length === 0) {
          return getSortedData(predictions, currentQuotes);
        }
        return prev;
      });
    }
  }, [predictions, currentQuotes, isSortLocked, getSortedData]);

  const handleVerify = async () => {
    try {
      setIsVerifying(true);
      await trackedPredictionsApi.verifyAll();
      await fetchData();
    } catch (err) {
      console.warn('Failed to verify tracked predictions', err);
      setErrorMsg('批量验证失败，请稍后重试');
    } finally {
      setIsVerifying(false);
    }
  };

  const handleVerifySingle = async (id: number) => {
    try {
      setVerifyingId(id);
      const res = await trackedPredictionsApi.verifyPrediction(id);
      if (res.status === 'success') {
        if (res.hit_status === 'pending') {
          setErrorMsg(res.message || '时间或幅度不足以判定结果');
        }
        await fetchData();
      }
    } catch (err) {
      console.warn('Failed to verify prediction', err);
      setErrorMsg('验证失败，请稍后重试');
    } finally {
      setVerifyingId(null);
    }
  };

  const handleDelete = async (id: number) => {
    try {
      await trackedPredictionsApi.deleteTrackedPrediction(id);
      await fetchData();
    } catch (err) {
      console.warn('Failed to delete prediction', err);
      setErrorMsg('删除失败，请稍后重试');
    }
  };

  return (
    <div className="bg-card border border-border/50 rounded-2xl w-full flex flex-col shadow-sm mb-6 overflow-hidden">
      {/* Header */}
      <div className="flex items-center justify-between px-6 py-4 border-b border-border/30 bg-surface/30">
        <div className="flex items-center gap-3">
          <div className="p-2 bg-blue-500/20 text-blue-400 rounded-lg">
            <Activity className="w-5 h-5" />
          </div>
          <div>
            <h2 className="text-lg font-bold text-foreground">{uiText('auto.components.1354')}</h2>
            <p className="text-xs text-muted-text mt-0.5">{uiText('auto.components.1355')}</p>
          </div>
        </div>
        
        {/* 锁定行位置开关 + 刷新 */}
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => void fetchData()}
            disabled={loading}
            aria-label={uiText('auto.components.547')}
            className="flex items-center gap-1.5 text-xs text-muted-text bg-surface/80 border border-border/60 rounded-lg px-2.5 py-1.5 transition-colors hover:text-foreground disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin text-primary' : ''}`} />
            <span className="hidden sm:inline">{uiText('auto.components.547')}</span>
          </button>
          <label className="flex items-center gap-2 cursor-pointer select-none text-xs text-muted-text bg-surface/80 border border-border/60 rounded-lg px-2.5 py-1.5 transition-colors hover:text-foreground">
            <input
              type="checkbox"
              className="w-3.5 h-3.5 rounded border-border/60 text-blue-500 focus:ring-blue-500/50 accent-blue-500 cursor-pointer"
              checked={isSortLocked}
              onChange={(e) => setIsSortLocked(e.target.checked)}
            />
            <span>{uiText('auto.components.1356')}</span>
          </label>
        </div>
      </div>

      {errorMsg ? (
        <div className="px-6 pt-4">
          <InlineAlert
            variant="danger"
            message={errorMsg}
            action={
              <button
                type="button"
                onClick={() => setErrorMsg(null)}
                className="rounded-lg border border-border/50 px-2.5 py-1 text-xs text-muted-text transition-colors hover:text-foreground"
              >
                关闭
              </button>
            }
          />
        </div>
      ) : null}

      {/* Content */}
      <div className="flex-1 overflow-y-auto p-6 space-y-6">
        {/* Stats row：与四价预测面板共用同一套质量统计单元 */}
        <ForecastAccuracySummary
          testId="tracked-predictions-accuracy"
          layout="grid"
          columns={3}
          items={[
            { key: 'total', label: uiText('auto.components.1357'), value: predictions.length },
            {
              key: 'verified',
              label: uiText('auto.components.1358'),
              value: predictions.filter(p => p.hit_status !== 'pending' && p.hit_status != null).length,
            },
            { key: 'winRate', label: uiText('auto.components.1359'), value: `${winRate}%`, tone: 'danger' },
          ]}
        />

        <div className="flex justify-end">
          <button
            onClick={handleVerify}
            disabled={isVerifying}
            className={`px-4 py-2 border rounded-lg text-sm font-medium transition-all flex items-center gap-2 relative overflow-hidden ${
              isVerifying 
                ? 'bg-blue-500/30 text-blue-300 border-blue-500/50 cursor-not-allowed' 
                : 'bg-blue-500/10 hover:bg-blue-500/20 text-blue-400 border-blue-500/30'
            }`}
          >
            {isVerifying ? (
              <>
                <div className="absolute inset-0 bg-gradient-to-r from-transparent via-blue-400/20 to-transparent -translate-x-full animate-[shimmer_1.5s_infinite]" />
                <ScanLine className="w-4 h-4 animate-pulse text-blue-300" />
                {uiText('auto.components.1360')}
              </>
            ) : (
              <>
                <ScanLine className="w-4 h-4" />
                {uiText('auto.components.1361')}
              </>
            )}
          </button>
        </div>

        {/* Table */}
        <div className="overflow-x-auto rounded-xl border border-border/50 bg-surface/30">
          <table className="w-full text-left text-sm whitespace-nowrap">
            <thead className="bg-surface/50 text-muted-text">
              <tr>
                <th className="px-4 py-3 font-medium w-32">{uiText('auto.components.1362')}</th>
                <th className="px-2 py-3 font-medium w-24">{uiText('auto.components.1363')}</th>
                <th className="px-2 py-3 font-medium w-32">{uiText('auto.components.1364')}</th>
                <th className="px-3 py-3 text-left text-xs font-medium text-muted-text uppercase tracking-wider">{uiText('auto.components.1365')}</th>
                <th className="px-3 py-3 font-medium w-48">{uiText('auto.components.1366')}</th>
                <th className="px-3 py-3 font-medium text-right w-20">{uiText('auto.components.748')}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/50">
              {sortedPredictions.length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-4 py-8 text-center text-muted-text">
                    {uiText('auto.components.1367')}
                  </td>
                </tr>
              ) : (
                sortedPredictions.map((p) => {
                  const isVerified = p.hit_status !== 'pending' && p.hit_status != null;
                  // 智能映射：如果已结清，显示归档结账价；如果是未结清，从高频状态机中提取实时价
                  const currentPrice = isVerified ? p.verification_price : currentQuotes[p.code];
                  const hasPrice = currentPrice !== undefined && currentPrice !== null;
                  const diff = hasPrice ? (currentPrice - p.prediction_price) : 0;
                  const changePct = hasPrice && p.prediction_price ? ((diff / p.prediction_price) * 100).toFixed(2) : '0.00';
                  const isRise = diff > 0;
                  const isFall = diff < 0;
                  
                  return (
                    <tr key={p.id} className="hover:bg-surface/80 transition-colors">
                      <td className="px-4 py-3">
                        <div className="flex items-center gap-1.5">
                          <span className="font-bold text-foreground">{p.name}</span>
                          {p.screening_tag ? (
                            <span className="rounded bg-amber-500/10 px-1 py-0.5 text-microToken font-semibold text-amber-400 ring-1 ring-amber-500/25">
                              {p.screening_tag}
                            </span>
                          ) : null}
                        </div>
                        <div className="text-xs text-muted-text">{p.code}</div>
                      </td>
                      <td className="px-2 py-3 text-muted-text">
                        {new Date(p.prediction_date).toLocaleDateString()}
                      </td>
                      <td className="px-2 py-3">
                        <div className="font-mono text-secondary-text mb-1">{p.prediction_price.toFixed(2)}</div>
                        <div className="text-xs text-blue-400 max-w-[120px] truncate" aria-label={p.short_term_prediction}>
                          {p.short_term_prediction || '-'}
                        </div>
                        {p.payload?.horizon_forecasts?.['3d'] ? (
                          <div
                            className="mt-1 text-microToken text-muted-text"
                            data-testid={`tracked-horizon-${p.id}`}
                          >
                            {uiText('auto.components.1368')} <span className="font-mono">{Number(p.payload.horizon_forecasts['3d'].pred_close).toFixed(2)}</span>
                            {p.payload.horizon_forecasts['3d'].confidence != null ? (
                              <span className="ml-1">{uiText('auto.components.1369')} {Number(p.payload.horizon_forecasts['3d'].confidence).toFixed(0)}%</span>
                            ) : null}
                            {p.payload?.verification?.horizons?.['3'] ? (
                              <div className={p.payload.verification.horizons['3'].direction_hit ? 'text-red-400' : 'text-green-400'}>
                                {uiText('auto.components.1370')} {Number(p.payload.verification.horizons['3'].actual_close).toFixed(2)}
                                {' · '}
                                {p.payload.verification.horizons['3'].direction_hit ? uiText('auto.components.607') : uiText('auto.components.1371')}
                                {p.payload.verification.horizons['3'].covered_86 === false ? ' ' + uiText('auto.components.1372') : ''}
                              </div>
                            ) : null}
                          </div>
                        ) : null}
                      </td>

                      <td className="px-3 py-3">
                        <div className={`font-mono mb-1 ${isVerified ? 'text-foreground font-bold' : 'text-secondary-text'}`}>
                          {hasPrice ? currentPrice.toFixed(2) : '-'}
                        </div>
                        {hasPrice && (
                          <div className="flex flex-col gap-0.5">
                            <div className={`text-xs font-semibold ${isRise ? 'text-red-500' : isFall ? 'text-green-500' : 'text-muted-text'}`}>
                              {isRise ? `+${changePct}%` : isFall ? `${changePct}%` : '0.00%'}
                            </div>
                            <span className="text-microToken text-muted-text/70 select-none">
                              {isVerified ? uiText('auto.components.1373') : uiText('auto.components.1374')}
                            </span>
                          </div>
                        )}
                      </td>
                      <td className="px-3 py-3">
                        <div className="flex flex-col gap-1.5">
                          {p.hit_status === 'hit' ? (
                            <span className="inline-flex items-center justify-center w-fit gap-1 px-2.5 py-1 rounded border bg-red-500/10 border-red-500/30 text-red-500 font-medium text-xs shadow-[0_0_8px_rgba(239,68,68,0.2)]">
                              {uiText('auto.components.1375')}
                            </span>
                          ) : p.hit_status === 'miss' ? (
                            <span className="inline-flex items-center justify-center w-fit gap-1 px-2.5 py-1 rounded border bg-green-500/10 border-green-500/30 text-green-500 font-medium text-xs">
                              {uiText('auto.components.1376')}
                            </span>
                          ) : (
                            <button 
                              onClick={() => handleVerifySingle(p.id)}
                              disabled={verifyingId === p.id}
                              className={`inline-flex items-center justify-center w-fit gap-1 px-2.5 py-1 rounded border font-medium text-xs transition-colors ${
                                verifyingId === p.id 
                                  ? 'bg-blue-500/10 border-blue-500/30 text-blue-400 cursor-wait'
                                  : 'bg-surface/80 border-border text-muted-text hover:bg-primary/10 hover:text-primary hover:border-primary/30 cursor-pointer'
                              }`}
                            >
                              {verifyingId === p.id ? (
                                <>
                                  <ScanLine className="w-3 h-3 animate-spin" />
                                  {uiText('auto.components.1377')}
                                </>
                              ) : (
                                uiText('auto.components.1378')
                              )}
                            </button>
                          )}
                          
                          {/* 后期对账结果展示 */}
                          {p.secondary_status === 'tradable' && (
                            <span className="inline-flex items-center w-fit text-caption text-amber-500 font-medium px-1.5 py-0.5 rounded bg-amber-500/10">
                              {uiText('auto.components.1379')}
                            </span>
                          )}
                          {p.secondary_status === 'abandon' && (
                            <div className="flex items-center gap-1 mt-0.5">
                              <span className="inline-flex items-center w-fit text-caption text-muted-text/80 line-through decoration-muted-text/50">
                                {uiText('auto.components.1380')}
                              </span>
                              {!isVerifying && p.hit_status !== 'pending' && (
                                <button
                                  onClick={() => handleVerifySingle(p.id)}
                                  className="text-caption text-blue-400 hover:text-blue-300 underline underline-offset-2"
                                >
                                  {uiText('auto.components.1381')}
                                </button>
                              )}
                            </div>
                          )}
                          {p.secondary_status == null && p.hit_status !== 'pending' && p.hit_status != null && (
                            <button
                               onClick={() => handleVerifySingle(p.id)}
                               className="text-caption text-blue-400 hover:text-blue-300 underline underline-offset-2"
                            >
                              {uiText('auto.components.1382')}
                            </button>
                          )}
                        </div>
                      </td>
                      <td className="px-3 py-3 text-right">
                        <div className="flex items-center justify-end gap-1">

                          <button
                            onClick={() => {
                              Modal.confirm?.({
                                title: '删除追踪记录',
                                content: '确定要删除这条追踪记录吗？',
                                okText: '删除',
                                okType: 'danger',
                                onOk: () => handleDelete(p.id),
                              });
                            }}
                            title={uiText('auto.components.1284')}
                            className="p-1.5 hover:bg-surface text-muted-text hover:text-red-400 rounded transition-colors"
                          >
                            <Trash2 className="w-4 h-4" />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
