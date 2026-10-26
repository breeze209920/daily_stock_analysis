import type React from 'react';
import { ErrorBoundary } from '../../components/common/ErrorBoundary';
import { MarketWeatherRadar } from '../../components/dashboard/MarketWeatherRadar';
import type { SectorRankings } from '../../types/analysis';
import type { useSmartVisibility } from '../../hooks/useSmartVisibility';
import { SystemControlCenter } from './lazyHomePanels';

type WeatherVisibility = ReturnType<typeof useSmartVisibility>;

export interface MarketWeatherWidgetProps {
  score?: number;
  trend?: 'up' | 'down' | 'flat';
  historyScores: number[];
  visibility: WeatherVisibility;
  refreshKey: number;
  activeTaskCount: number;
  marketSectors?: SectorRankings;
  onOpenTaskDrawer: () => void;
  onRefreshAll: () => void | Promise<void>;
  onNavigateWorkflows: () => void;
  onOpenPreMarket: () => void;
  preMarketActive: boolean;
}

/** First-screen market weather card with an isolated failure boundary. */
export const MarketWeatherWidget: React.FC<MarketWeatherWidgetProps> = ({
  score,
  trend,
  historyScores,
  visibility,
  refreshKey,
  activeTaskCount,
  marketSectors,
  onOpenTaskDrawer,
  onRefreshAll,
  onNavigateWorkflows,
  onOpenPreMarket,
  preMarketActive,
}) => (
  <ErrorBoundary fallback={<div className="p-4 text-center text-danger text-sm">大盘天气雷达加载失败</div>}>
    <MarketWeatherRadar
      score={score}
      trend={trend}
      historyScores={historyScores}
      visibilityMode={visibility.mode}
      onToggleVisibility={visibility.togglePin}
      refreshKey={refreshKey}
    >
      <SystemControlCenter
        activeTaskCount={activeTaskCount}
        onOpenTaskDrawer={onOpenTaskDrawer}
        onRefreshAll={onRefreshAll}
        onNavigateWorkflows={onNavigateWorkflows}
        onOpenPreMarket={onOpenPreMarket}
        preMarketActive={preMarketActive}
        marketSectors={marketSectors}
      />
    </MarketWeatherRadar>
  </ErrorBoundary>
);
