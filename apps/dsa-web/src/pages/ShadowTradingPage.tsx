import React, { useEffect, useState, useMemo } from 'react';
import { ResponsiveContainer, LineChart, Line, XAxis, YAxis, Tooltip, CartesianGrid } from 'recharts';
import { shadowTradingApi } from '../api/shadowTrading';
import type { ShadowTradingData } from '../api/shadowTrading';
import { BarChart3 as ChartBarIcon, RefreshCw as ArrowPathIcon } from 'lucide-react';
import { notification } from '../components/common';
import { PortfolioExposureWidget } from '../components/portfolio/PortfolioExposureWidget';

const ShadowTradingPage: React.FC = () => {
  const [data, setData] = useState<ShadowTradingData | null>(null);
  const [loading, setLoading] = useState(false);

  const fetchCurve = async () => {
    setLoading(true);
    try {
      const result = await shadowTradingApi.getEquityCurve();
      setData(result);
    } catch {
      notification.error({ message: 'Failed to load equity curve' });
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchCurve();
  }, []);

  const handleSync = async () => {
    try {
      await shadowTradingApi.triggerSync();
      notification.success({ message: 'Synced shadow trades' });
      fetchCurve();
    } catch {
      notification.error({ message: 'Sync failed' });
    }
  };

  const formattedCurve = useMemo(() => {
    if (!data?.curve) return [];
    return data.curve.map(d => ({
      ...d,
      shortDate: d.date.split('T')[0],
      pnl: d.floating_pnl + d.realized_pnl
    }));
  }, [data]);

  return (
    <div className="p-4 sm:p-6 lg:p-8 space-y-6 animate-fade-in bg-gray-50/50 min-h-full">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-gray-900 flex items-center gap-2">
            <ChartBarIcon className="w-6 h-6 text-indigo-500" />
            暗盘模拟与资金曲线 (Shadow Trading)
          </h1>
          <p className="mt-1 text-sm text-gray-500">
            基于凯利公式的 AI 预测全自动模拟交易，验证真实资本效率。
          </p>
        </div>
        <button
          onClick={handleSync}
          className="inline-flex items-center gap-2 px-4 py-2 bg-indigo-600 text-white rounded-lg shadow hover:bg-indigo-700 transition-colors"
        >
          <ArrowPathIcon className="w-4 h-4" />
          手动同步平仓
        </button>
      </div>

      <div className="bg-white rounded-xl shadow-sm border border-gray-100 p-6">
        <h3 className="text-lg font-semibold text-gray-800 mb-6">账户净值曲线 (Equity Curve)</h3>
        
        {loading ? (
          <div className="h-64 flex items-center justify-center text-gray-400">Loading...</div>
        ) : (
          <div className="h-96 w-full">
            {formattedCurve.length > 0 ? (
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={formattedCurve} margin={{ top: 10, right: 30, left: 20, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#E5E7EB" />
                  <XAxis 
                    dataKey="shortDate" 
                    axisLine={false}
                    tickLine={false}
                    tick={{ fill: '#6B7280', fontSize: 12 }}
                    dy={10}
                  />
                  <YAxis 
                    domain={['auto', 'auto']}
                    axisLine={false}
                    tickLine={false}
                    tick={{ fill: '#6B7280', fontSize: 12 }}
                    tickFormatter={(val) => `¥${(val/10000).toFixed(0)}w`}
                  />
                  <Tooltip 
                    contentStyle={{ borderRadius: '8px', border: 'none', boxShadow: '0 4px 6px -1px rgb(0 0 0 / 0.1)' }}
                    formatter={(value: any, _name: any) => [`¥${(value || 0).toFixed(2)}`, '净值']}
                    labelStyle={{ color: '#374151', fontWeight: 600, marginBottom: '4px' }}
                  />
                  <Line 
                    type="monotone" 
                    dataKey="equity" 
                    stroke="#4F46E5" 
                    strokeWidth={3}
                    dot={false}
                    activeDot={{ r: 6, strokeWidth: 0, fill: '#4F46E5' }}
                  />
                </LineChart>
              </ResponsiveContainer>
            ) : (
              <div className="h-full flex items-center justify-center flex-col text-gray-400">
                <ChartBarIcon className="w-12 h-12 mb-2 opacity-50" />
                <p>暂无模拟交易历史数据</p>
                <p className="text-sm mt-1">系统会在每天盘后自动产生净值节点</p>
              </div>
            )}
          </div>
        )}
      </div>
      
      {/* 风险敞口分析 Widget */}
      <PortfolioExposureWidget priorityFilter="SHADOW" title="暗盘交易风险敞口 (Shadow Trading Exposure)" />
    </div>
  );
};

export default ShadowTradingPage;
