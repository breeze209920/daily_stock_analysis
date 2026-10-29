import React, { useEffect, useState, useMemo } from 'react';
import { ResponsiveContainer, LineChart, Line, XAxis, YAxis, Tooltip, CartesianGrid } from 'recharts';
import { shadowTradingApi } from '../api/shadowTrading';
import type { ShadowTradingData } from '../api/shadowTrading';
import { BarChart3 as ChartBarIcon, RefreshCw as ArrowPathIcon } from 'lucide-react';
import { Modal, notification } from '../components/common';
import { PortfolioExposureWidget } from '../components/portfolio/PortfolioExposureWidget';
import { uiText } from '../i18n/translate';

const ShadowTradingPage: React.FC = () => {
  const [data, setData] = useState<ShadowTradingData | null>(null);
  const [loading, setLoading] = useState(false);

  const fetchCurve = async () => {
    setLoading(true);
    try {
      const result = await shadowTradingApi.getEquityCurve();
      setData(result);
    } catch {
      notification.error({ message: '加载资金曲线失败' });
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchCurve();
  }, []);

  const handleSync = () => {
    Modal.confirm?.({
      title: '手动同步平仓',
      content: '将触发一次暗盘持仓同步与平仓结算，确定继续吗？',
      onOk: () => {
        void (async () => {
          try {
            await shadowTradingApi.triggerSync();
            notification.success({ message: '暗盘交易已同步' });
            fetchCurve();
          } catch {
            notification.error({ message: '同步失败' });
          }
        })();
      },
    });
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
    <div className="p-3 sm:p-4 lg:p-5 space-y-4 animate-fade-in min-h-full">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-foreground flex items-center gap-2">
            <ChartBarIcon className="w-6 h-6 text-primary" />
            {uiText('auto.pages.365')}
          </h1>
          <p className="mt-1 text-sm text-secondary-text">
            {uiText('auto.pages.366')}
          </p>
        </div>
        <button
          onClick={handleSync}
          className="inline-flex items-center gap-2 px-4 py-2 bg-indigo-600 text-white rounded-lg shadow hover:bg-indigo-700 transition-colors"
        >
          <ArrowPathIcon className="w-4 h-4" />
          {uiText('auto.pages.367')}
        </button>
      </div>

      <div className="bg-card rounded-xl shadow-sm border border-border/60 p-6">
        <h3 className="text-lg font-semibold text-foreground mb-6">{uiText('auto.pages.368')}</h3>
        
        {loading ? (
          <div className="h-64 flex items-center justify-center text-muted-text">{uiText('auto.components.174')}</div>
        ) : (
          <div className="h-96 w-full">
            {formattedCurve.length > 0 ? (
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={formattedCurve} margin={{ top: 10, right: 30, left: 20, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="hsl(var(--border))" />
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
              <div className="h-full flex items-center justify-center flex-col text-muted-text">
                <ChartBarIcon className="w-12 h-12 mb-2 opacity-50" />
                <p>{uiText('auto.pages.369')}</p>
                <p className="text-sm mt-1">{uiText('auto.pages.370')}</p>
              </div>
            )}
          </div>
        )}
      </div>
      
      {/* 风险敞口分析 Widget */}
      <PortfolioExposureWidget priorityFilter="SHADOW" title={uiText('auto.pages.371')} />
    </div>
  );
};

export default ShadowTradingPage;
