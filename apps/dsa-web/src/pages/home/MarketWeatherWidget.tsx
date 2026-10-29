import type React from 'react';
import { ErrorBoundary } from '../../components/common/ErrorBoundary';
import { MarketWeatherRadar } from '../../components/dashboard/MarketWeatherRadar';
import type { useSmartVisibility } from '../../hooks/useSmartVisibility';

type WeatherVisibility = ReturnType<typeof useSmartVisibility>;

export interface MarketWeatherWidgetProps {
  score?: number;
  trend?: 'up' | 'down' | 'flat';
  visibility: WeatherVisibility;
  refreshKey: number;
}

/**
 * 实时推理中枢「天气」页签内容：只承载大盘天气上半部分的情绪仪表盘摘要。
 * 次日预报与 AI 3 日走势模组已下线，结论分别由「盘前 / 四价」页签与盯盘大屏承担。
 * 系统控制入口（任务面板 / 运行配置 / 开盘前研判 / 一键刷新）已整体移出天气区，
 * 作为中枢下方独立操作行渲染，不再随天气显隐一起折叠。
 */
export const MarketWeatherWidget: React.FC<MarketWeatherWidgetProps> = ({
  score,
  trend,
  visibility,
  refreshKey,
}) => (
  <ErrorBoundary fallback={<div className="p-4 text-center text-danger text-sm">大盘天气雷达加载失败</div>}>
    <MarketWeatherRadar
      score={score}
      trend={trend}
      visibilityMode={visibility.mode}
      onToggleVisibility={visibility.togglePin}
      refreshKey={refreshKey}
    />
  </ErrorBoundary>
);
