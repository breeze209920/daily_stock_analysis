import React, { useState, useEffect, useCallback } from 'react';
import { trackedPredictionsApi } from '../../api/trackedPredictions';
import { systemConfigApi } from '../../api/systemConfig';
import { useStockPoolStore } from '../../stores';
import { Trash2, Sparkles } from 'lucide-react';

export const TrackedPredictionsPanel: React.FC = () => {
  const [predictions, setPredictions] = useState<any[]>([]);
  const [isVerifying, setIsVerifying] = useState(false);
  const [winRate, setWinRate] = useState(0);

  const calculateWinRate = useCallback((data: any[]) => {
    const hits = data.filter(p => p.hit_status === 'hit').length;
    const resolved = data.filter(p => p.hit_status === 'hit' || p.hit_status === 'miss').length;
    setWinRate(resolved > 0 ? Math.round((hits / resolved) * 100) : 0);
  }, []);

  const fetchData = useCallback(async () => {
    try {
      const data = await trackedPredictionsApi.getTrackedPredictions(100);
      setPredictions(data);
      calculateWinRate(data);
    } catch (err) {
      console.error(err);
    }
  }, [calculateWinRate]);

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  const handleVerify = async () => {
    try {
      setIsVerifying(true);
      await trackedPredictionsApi.verifyAll();
      await fetchData();
    } catch (err) {
      console.error(err);
    } finally {
      setIsVerifying(false);
    }
  };

  const handleDelete = async (id: number) => {
    try {
      await trackedPredictionsApi.deleteTrackedPrediction(id);
      await fetchData();
    } catch (err) {
      console.error('Failed to delete prediction', err);
    }
  };

  const handleAddToWatchlist = async (code: string) => {
    try {
      await systemConfigApi.addToWatchlist(code);
      useStockPoolStore.getState().refreshStockBar();
      alert('已成功添加到首页个股栏！');
    } catch (err) {
      console.error('Failed to add to watchlist', err);
      alert('添加到首页失败');
    }
  };

  return (
    <div className="bg-card border border-border/50 rounded-2xl w-full flex flex-col shadow-sm mb-6 overflow-hidden">
      {/* Header */}
      <div className="flex items-center justify-between px-6 py-4 border-b border-border/30 bg-surface/30">
        <div className="flex items-center gap-3">
          <div className="p-2 bg-blue-500/20 text-blue-400 rounded-lg">
            <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z" />
            </svg>
          </div>
          <div>
            <h2 className="text-lg font-bold text-foreground">AI 历史预测胜率榜 (God's Eye) - 自动复盘</h2>
            <p className="text-xs text-muted-text mt-0.5">系统自动校验历史留存的预测是否命中</p>
          </div>
        </div>
      </div>

      {/* Content */}
      <div className="flex-1 overflow-y-auto p-6 space-y-6">
        {/* Stats row */}
        <div className="grid grid-cols-3 gap-4">
          <div className="bg-surface/50 rounded-xl p-5 border border-border/50 text-center">
            <div className="text-sm text-muted-text mb-1">总跟踪标的</div>
            <div className="text-3xl font-bold font-mono text-foreground">{predictions.length}</div>
          </div>
          <div className="bg-surface/50 rounded-xl p-5 border border-border/50 text-center">
            <div className="text-sm text-muted-text mb-1">已验证标的</div>
            <div className="text-3xl font-bold font-mono text-blue-400">
              {predictions.filter(p => p.is_verified).length}
            </div>
          </div>
          <div className="bg-surface/50 rounded-xl p-5 border border-border/50 text-center flex flex-col justify-center relative overflow-hidden">
            <div className="absolute inset-0 bg-gradient-to-br from-red-500/10 to-transparent"></div>
            <div className="relative z-10">
              <div className="text-sm text-muted-text mb-1">AI 历史胜率</div>
              <div className="text-3xl font-bold font-mono text-red-400">{winRate}%</div>
            </div>
          </div>
        </div>

        <div className="flex justify-end">
          <button
            onClick={handleVerify}
            disabled={isVerifying}
            className="px-4 py-2 bg-blue-500/20 hover:bg-blue-500/30 text-blue-400 border border-blue-500/30 rounded-lg text-sm font-medium transition-all flex items-center gap-2"
          >
            {isVerifying ? (
              <>
                <div className="w-4 h-4 border-2 border-blue-400 border-t-transparent rounded-full animate-spin"></div>
                正在对账中...
              </>
            ) : (
              <>一键自动对账</>
            )}
          </button>
        </div>

        {/* Table */}
        <div className="overflow-x-auto rounded-xl border border-border/50 bg-surface/30">
          <table className="w-full text-left text-sm whitespace-nowrap">
            <thead className="bg-surface/50 text-muted-text">
              <tr>
                <th className="px-2 py-3 font-medium w-24">代码/名称</th>
                <th className="px-2 py-3 font-medium w-24">预测时间</th>
                <th className="px-2 py-3 font-medium w-32">预测内容/时价</th>
                <th className="px-3 py-3 font-medium">走势曲线</th>
                <th className="px-3 py-3 font-medium">验证时价/涨跌</th>
                <th className="px-3 py-3 font-medium">对账结果</th>
                <th className="px-3 py-3 font-medium text-right w-20">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/50">
              {predictions.length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-4 py-8 text-center text-muted-text">
                    暂无留存记录，请在选股结果中打勾留存
                  </td>
                </tr>
              ) : (
                predictions.map((p) => {
                  const isVerified = p.is_verified;
                  const diff = isVerified ? (p.verification_price - p.prediction_price) : 0;
                  const changePct = isVerified && p.prediction_price ? (diff / p.prediction_price * 100).toFixed(2) : '0.00';
                  const isRise = diff > 0;
                  const isFall = diff < 0;
                  
                  return (
                    <tr key={p.id} className="hover:bg-surface/80 transition-colors">
                      <td className="px-2 py-3">
                        <div className="font-bold text-foreground">{p.name}</div>
                        <div className="text-xs text-muted-text">{p.code}</div>
                      </td>
                      <td className="px-2 py-3 text-muted-text">
                        {new Date(p.prediction_date).toLocaleDateString()}
                      </td>
                      <td className="px-2 py-3">
                        <div className="font-mono text-secondary-text mb-1">{p.prediction_price.toFixed(2)}</div>
                        <div className="text-xs text-primary max-w-[120px] truncate" title={p.short_term_prediction}>
                          {p.short_term_prediction || '-'}
                        </div>
                      </td>
                      <td className="px-3 py-3">
                        {isVerified && (
                          <div className="w-16 h-8 opacity-80">
                            <svg viewBox="0 0 100 40" preserveAspectRatio="none" className="w-full h-full overflow-visible">
                              <path 
                                d={`M 0,20 Q 50,${isRise ? '0' : '40'} 100,${isRise ? '5' : '35'}`} 
                                fill="none" 
                                stroke={isRise ? '#ef4444' : isFall ? '#22c55e' : '#9ca3af'} 
                                strokeWidth="2" 
                                strokeLinecap="round" 
                              />
                            </svg>
                          </div>
                        )}
                      </td>
                      <td className="px-3 py-3">
                        <div className="font-mono text-secondary-text mb-1">
                          {isVerified ? p.verification_price.toFixed(2) : '-'}
                        </div>
                        {isVerified && (
                          <div className={`text-xs font-medium ${isRise ? 'text-red-500' : isFall ? 'text-green-500' : 'text-muted-text'}`}>
                            {isRise ? `+涨红 ${changePct}%` : isFall ? `-跌绿 ${changePct}%` : '平盘'}
                          </div>
                        )}
                      </td>
                      <td className="px-3 py-3">
                        {p.hit_status === 'hit' ? (
                          <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-emerald-500/10 border border-emerald-500/20 text-emerald-400 font-medium text-xs">
                            <span>🎯 精准命中</span>
                          </span>
                        ) : p.hit_status === 'miss' ? (
                          <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-surface/80 border border-border/50 text-muted-text font-medium text-xs">
                            <span>未命中</span>
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-blue-500/10 border border-blue-500/20 text-blue-400 font-medium text-xs">
                            <span>待验证</span>
                          </span>
                        )}
                      </td>
                      <td className="px-3 py-3 text-right">
                        <div className="flex items-center justify-end gap-1">
                          <button
                            onClick={() => handleAddToWatchlist(p.code)}
                            title="加入首页个股栏"
                            className="p-1.5 hover:bg-surface text-primary rounded transition-colors"
                          >
                            <Sparkles className="w-4 h-4" />
                          </button>
                          <button
                            onClick={() => {
                              if(window.confirm('确定要删除这条追踪记录吗？')) {
                                handleDelete(p.id);
                              }
                            }}
                            title="删除"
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
