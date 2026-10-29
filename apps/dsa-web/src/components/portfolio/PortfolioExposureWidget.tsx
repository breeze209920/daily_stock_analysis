import React, { useEffect, useState, useMemo } from 'react';
import { PieChart, Pie, Cell, Tooltip, ResponsiveContainer, BarChart, Bar, XAxis, YAxis, CartesianGrid } from 'recharts';
import { portfolioExposureApi } from '../../api/portfolioExposure';
import type { PortfolioExposureData } from '../../api/portfolioExposure';
import { PieChart as ChartPieIcon } from 'lucide-react';
import { notification } from '../common/Message';
import { uiText } from '../../i18n/translate';

const COLORS = ['#4F46E5', '#10B981', '#F59E0B', '#EF4444', '#8B5CF6', '#3B82F6', '#EC4899', '#14B8A6', '#F97316', '#6366F1'];

interface Props {
  priorityFilter?: string;
  title?: string;
}

export const PortfolioExposureWidget: React.FC<Props> = ({ priorityFilter, title = "风险敞口与行业集中度" }) => {
  const [data, setData] = useState<PortfolioExposureData | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    const fetchExposure = async () => {
      setLoading(true);
      try {
        const res = await portfolioExposureApi.getExposure(priorityFilter);
        setData(res);
      } catch {
        notification.error({ message: '获取风险敞口数据失败' });
      } finally {
        setLoading(false);
      }
    };
    fetchExposure();
  }, [priorityFilter]);

  const pieData = useMemo(() => {
    if (!data?.sector_exposure) return [];
    return Object.entries(data.sector_exposure)
      .map(([name, stat]) => ({
        name,
        value: stat.value,
        percentage: stat.percentage
      }))
      .sort((a, b) => b.value - a.value);
  }, [data]);

  const barData = useMemo(() => {
    if (!data?.top_holdings) return [];
    return data.top_holdings.map(item => ({
      name: item.name,
      value: item.value,
      sector: item.sector
    }));
  }, [data]);

  if (loading) {
    return <div className="h-64 flex items-center justify-center text-muted-text">{uiText('auto.components.1880')}</div>;
  }

  if (!data || data.total_value === 0) {
    return (
      <div className="bg-card rounded-xl shadow-sm border border-border/60 p-6 flex flex-col items-center justify-center text-muted-text h-64">
        <ChartPieIcon className="w-12 h-12 mb-2 opacity-50" />
        <p>{uiText('auto.components.1881')}</p>
      </div>
    );
  }

  return (
    <div className="bg-card rounded-xl shadow-sm border border-border/60 p-6">
      <h3 className="text-lg font-semibold text-foreground mb-6 flex items-center gap-2">
        <ChartPieIcon className="w-5 h-5 text-indigo-500" />
        {title} 
        <span className="text-sm font-normal text-secondary-text ml-auto">
          {uiText('auto.components.1882')}{(data.total_value / 10000).toFixed(2)}{uiText('auto.components.1883')}
        </span>
      </h3>
      
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-8">
        <div className="flex flex-col">
          <h4 className="text-sm font-medium text-secondary-text mb-4 text-center">{uiText('auto.components.1884')}</h4>
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <PieChart>
                <Pie
                  data={pieData}
                  cx="50%"
                  cy="50%"
                  innerRadius={60}
                  outerRadius={80}
                  paddingAngle={5}
                  dataKey="value"
                  label={({ name, percent }) => `${name} ${((percent || 0) * 100).toFixed(1)}%`}
                  labelLine={false}
                >
                  {pieData.map((_entry, index) => (
                    <Cell key={`cell-${index}`} fill={COLORS[index % COLORS.length]} />
                  ))}
                </Pie>
                <Tooltip 
                  formatter={(value: any, name: any, props: any) => [
                    `¥${((value || 0) / 10000).toFixed(2)}万 (${props.payload.percentage.toFixed(1)}%)`,
                    name
                  ]}
                  contentStyle={{ borderRadius: '8px', border: 'none', boxShadow: '0 4px 6px -1px rgb(0 0 0 / 0.1)' }}
                />
              </PieChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="flex flex-col">
          <h4 className="text-sm font-medium text-secondary-text mb-4 text-center">{uiText('auto.components.1885')}</h4>
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={barData} layout="vertical" margin={{ top: 0, right: 30, left: 40, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" horizontal={true} vertical={false} stroke="#E5E7EB" />
                <XAxis type="number" hide />
                <YAxis 
                  type="category" 
                  dataKey="name" 
                  axisLine={false} 
                  tickLine={false} 
                  tick={{ fontSize: 12, fill: '#4B5563' }}
                  width={80}
                />
                <Tooltip 
                  formatter={(value: any, _name: any, props: any) => [
                    `¥${((value || 0) / 10000).toFixed(2)}万 (${props.payload.sector})`,
                    '持仓价值'
                  ]}
                  contentStyle={{ borderRadius: '8px', border: 'none', boxShadow: '0 4px 6px -1px rgb(0 0 0 / 0.1)' }}
                />
                <Bar dataKey="value" radius={[0, 4, 4, 0]} maxBarSize={30}>
                  {barData.map((_entry, index) => (
                    <Cell key={`cell-${index}`} fill={COLORS[index % COLORS.length]} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>
    </div>
  );
};
