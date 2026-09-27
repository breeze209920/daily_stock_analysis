import type React from 'react';
import { Activity, CalendarClock, ShieldAlert, Target } from 'lucide-react';
import { StatCard } from '../common';
import type { NewStockStats } from '../../types/newStocks';

interface NewStockStatsCardsProps {
  stats: NewStockStats | null;
  /** 当前列表中仍处于无涨跌幅期内的数量 */
  inWindowCount: number;
}

/** 顶部统计卡：跟踪中 / 无涨跌幅期内 / 待复核 / 识别准确率 */
export const NewStockStatsCards: React.FC<NewStockStatsCardsProps> = ({
  stats,
  inWindowCount,
}) => {
  const pendingReview = (stats?.conflicts ?? 0) + (stats?.unverified ?? 0);
  const accuracy = stats?.accuracyPct ?? 0;

  return (
    <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
      <StatCard
        label="跟踪中"
        tone="primary"
        value={stats?.total ?? 0}
        hint={`双源一致 ${stats?.verified ?? 0} 只`}
        icon={<Activity className="h-5 w-5" />}
      />
      <StatCard
        label="无涨跌幅期内"
        tone="warning"
        value={inWindowCount}
        hint="按板块判定"
        icon={<CalendarClock className="h-5 w-5" />}
      />
      <StatCard
        label="待复核"
        tone="danger"
        value={pendingReview}
        hint={`多源冲突 ${stats?.conflicts ?? 0} · 未验证 ${stats?.unverified ?? 0}`}
        icon={<ShieldAlert className="h-5 w-5" />}
      />
      <StatCard
        label="识别准确率"
        tone="success"
        value={`${accuracy.toFixed(1)}%`}
        hint={`已复核 ${stats?.reviewed ?? 0} · 人工修正 ${stats?.corrected ?? 0}`}
        icon={<Target className="h-5 w-5" />}
      />
    </div>
  );
};
