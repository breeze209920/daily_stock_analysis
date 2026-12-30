import React, { useMemo } from 'react';
import { motion } from 'framer-motion';

import type { SectorRankings } from '../../types/analysis';
import { uiText } from '../../i18n/translate';

interface SectorHeatmapProps {
  sectors: SectorRankings;
  cnColorMode?: boolean;
}

export const SectorHeatmap: React.FC<SectorHeatmapProps> = ({
  sectors,
  cnColorMode = true,
}) => {
  const getColor = (change: number) => {
    const intensity = Math.min(Math.abs(change) / 5, 1); // Normalize 0-5%
    const opacity = 0.4 + 0.6 * intensity;
    if (change > 0) {
      // 中国红: 色板 red-07 (229, 57, 53)
      return cnColorMode ? `rgba(229, 57, 53, ${opacity})` : `rgba(38, 166, 154, ${opacity})`;
    } else if (change < 0) {
      // 绿: 色板 cyan-01 (0, 137, 123)
      return cnColorMode ? `rgba(0, 137, 123, ${opacity})` : `rgba(239, 83, 80, ${opacity})`;
    }
    return 'rgba(128, 128, 128, 0.2)'; // Neutral
  };

  // Sort sectors by absolute change for visual importance
  const sortedSectors = useMemo(() => {
    const allSectors = [...(sectors.top || []), ...(sectors.bottom || [])];
    return allSectors.sort((a, b) => Math.abs(b.changePct || 0) - Math.abs(a.changePct || 0));
  }, [sectors]);

  if (!sortedSectors || sortedSectors.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center p-6 border shadow-lg backdrop-blur-xl bg-card/60 border-border/30 rounded-2xl h-32 mt-4">
        <p className="text-muted-foreground text-sm">{uiText('auto.components.1149')}</p>
      </div>
    );
  }

  return (
    <motion.div 
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.5 }}
      className="p-4 mt-4 border shadow-xl backdrop-blur-xl bg-card/70 border-border/30 rounded-3xl transition-all duration-300 hover:shadow-2xl hover:border-border/50"
    >
      <h3 className="mb-3 text-sm font-semibold text-foreground/80 flex items-center gap-2">
        <span className="w-1.5 h-1.5 rounded-full bg-blue-500 animate-pulse" />
        {uiText('auto.components.1150')}
      </h3>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6">
        {sortedSectors.map((sector, idx) => {
          const changePct = sector.changePct || 0;
          const isUp = changePct > 0;
          return (
            <motion.div
              key={sector.name}
              initial={{ opacity: 0, scale: 0.9 }}
              animate={{ opacity: 1, scale: 1 }}
              transition={{ duration: 0.3, delay: idx * 0.05 }}
              className="flex flex-col items-center justify-center py-2 px-1 rounded-xl border border-white/10 shadow-sm transition-transform hover:scale-105 hover:z-10 relative overflow-hidden"
              style={{ backgroundColor: getColor(changePct) }}
              title={`${sector.name}: ${changePct > 0 ? '+' : ''}${changePct}%`}
            >
              <div className="absolute inset-0 bg-gradient-to-b from-white/10 to-transparent pointer-events-none" />
              <span className="text-xs font-medium text-white drop-shadow-md truncate w-full text-center px-1">
                {sector.name}
              </span>
              <span className="text-sm font-bold text-white drop-shadow-md mt-0.5 tracking-tight">
                {isUp ? '+' : ''}{changePct}%
              </span>
            </motion.div>
          );
        })}
      </div>
    </motion.div>
  );
};
