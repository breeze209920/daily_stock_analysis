import type React from 'react';

const FORCE_MAP_URL = 'https://stock.jiayiai.vip/industry-force/index.html?embed=1&v=20261017-7';

/**
 * The force map is self-contained so its fixed data snapshot and canvas loop
 * stay isolated from the dashboard bundle.
 */
export const IndustryForceMap: React.FC<{ className?: string }> = ({ className = '' }) => (
  <div
    data-testid="industry-heatmap-panel"
    className={`overflow-hidden rounded-xl border border-border/40 bg-[#060a10] ${className}`}
    style={{ height: '680px' }}
  >
    <iframe
      data-testid="industry-force-map-frame"
      title="申万行业势力图"
      src={FORCE_MAP_URL}
      className="block h-full w-full border-0 bg-[#060a10]"
      loading="eager"
    />
  </div>
);

export default IndustryForceMap;
