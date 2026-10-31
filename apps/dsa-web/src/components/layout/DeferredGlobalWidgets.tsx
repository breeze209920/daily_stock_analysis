import type React from 'react';
import { lazy, Suspense, useEffect, useState } from 'react';

import { useAuth } from '../../contexts/AuthContext';

const TodayRecommendWidget = lazy(() =>
  import('../dashboard/TodayRecommendWidget').then((module) => ({ default: module.TodayRecommendWidget })),
);
const RobotFloatingWidget = lazy(() =>
  import('../robot/RobotFloatingWidget').then((module) => ({ default: module.RobotFloatingWidget })),
);
const CrawlerSpiderController = lazy(() =>
  import('../robot/CrawlerSpiderController').then((module) => ({ default: module.CrawlerSpiderController })),
);
const WeightTrendLogFloatingWidget = lazy(() =>
  import('../floating/WeightTrendLogFloatingWidget').then((module) => ({
    default: module.WeightTrendLogFloatingWidget,
  })),
);
const SpiderQuickWidget = lazy(() =>
  import('../robot/SpiderQuickWidget').then((module) => ({ default: module.SpiderQuickWidget })),
);
const SiteCrawlFab = lazy(() =>
  import('../robot/SiteCrawlFab').then((module) => ({ default: module.SiteCrawlFab })),
);
const PriceAlertWatcher = lazy(() =>
  import('../alerts/PriceAlertWatcher').then((module) => ({ default: module.PriceAlertWatcher })),
);

/**
 * Secondary global surfaces are not required for first paint. Mount them after
 * the shell becomes interactive so their data clients and motion code do not
 * compete with the route's initial render.
 */
export const DeferredGlobalWidgets: React.FC = () => {
  const { authEnabled, loggedIn, isLoading } = useAuth();
  const [ready, setReady] = useState(false);

  useEffect(() => {
    if (isLoading || (authEnabled && !loggedIn) || ready) return undefined;

    const mount = () => setReady(true);
    const timer = window.setTimeout(mount, 900);
    return () => window.clearTimeout(timer);
  }, [authEnabled, isLoading, loggedIn, ready]);

  if (!ready) return null;

  return (
    <Suspense fallback={null}>
      <SpiderQuickWidget />
      <SiteCrawlFab />
      <TodayRecommendWidget />
      <RobotFloatingWidget />
      <CrawlerSpiderController />
      <WeightTrendLogFloatingWidget />
      <PriceAlertWatcher />
    </Suspense>
  );
};
