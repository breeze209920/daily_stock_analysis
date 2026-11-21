import type React from 'react';
import { useMemo } from 'react';

import { MarketForceMapPanel } from '../components/dashboard/MarketForceMapPanelTemplate';

/** QA-only isolated surface for the full-spectrum force map. */
export const ForceMapPreviewPage: React.FC = () => {
  const params = useMemo(() => new URLSearchParams(window.location.search), []);
  const code = (params.get('code') || '000001').trim();
  const name = (params.get('name') || '平安银行').trim();
  return (
    <div className="min-h-screen bg-background p-2 sm:p-3">
      <MarketForceMapPanel selectedStockCode={code} selectedStockName={name} />
    </div>
  );
};

export default ForceMapPreviewPage;
