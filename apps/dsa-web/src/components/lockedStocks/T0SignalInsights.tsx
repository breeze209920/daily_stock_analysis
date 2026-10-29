import React, { useEffect, useState } from 'react';
import { Spin } from '../common';
import { decisionSignalsApi } from '../../api/decisionSignals';
import type { DecisionSignalItem } from '../../types/decisionSignals';
import { Lightbulb, Target, ShieldAlert, Crosshair } from 'lucide-react';
import dayjs from 'dayjs';
import { uiText } from '../../i18n/translate';

interface Props {
  stockCode: string;
}

export const T0SignalInsights: React.FC<Props> = ({ stockCode }) => {
  const [signal, setSignal] = useState<DecisionSignalItem | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let mounted = true;
    decisionSignalsApi.getLatest(stockCode, { limit: 1 })
      .then(res => {
        if (!mounted) return;
        const validSignal = res.items?.find(s => s.triggerSource === 'intelligent_t0');
        if (validSignal) {
          setSignal(validSignal);
        }
      })
      .catch(() => {})
      .finally(() => {
        if (mounted) setLoading(false);
      });
    
    return () => { mounted = false; };
  }, [stockCode]);

  if (loading) {
    return <Spin size="small" />;
  }

  if (!signal) {
    return <div className="text-xs text-muted-foreground italic">{uiText('auto.components.1665')}</div>;
  }

  const isBuy = ['buy', 'add'].includes(signal.action);
  const isSell = ['sell', 'reduce'].includes(signal.action);
  
  let actionColor = 'text-muted-text';
  if (isBuy) actionColor = 'text-red-500';
  else if (isSell) actionColor = 'text-green-500';

  return (
    <div className="bg-primary/5 rounded-lg border border-primary/20 p-4 mt-2">
      <div className="flex items-center gap-2 mb-3">
        <Lightbulb className="w-4 h-4 text-primary" />
        <h4 className="font-semibold text-primary">{uiText('auto.components.1666')}{dayjs(signal.createdAt).format('MM-DD HH:mm')})</h4>
        <span className={`px-2 py-0.5 rounded-full bg-background text-xs font-bold border ${actionColor} border-border/40 ml-2`}>
          {signal.actionLabel}
        </span>
      </div>
      
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 mb-3">
        <div className="flex flex-col bg-background p-2 rounded border border-border/40">
          <span className="text-xs text-muted-foreground flex items-center gap-1 mb-1">
            <Target className="w-3 h-3" /> {uiText('auto.components.1667')}
          </span>
          <span className="font-mono text-sm">{signal.entryLow} - {signal.entryHigh}</span>
        </div>
        <div className="flex flex-col bg-background p-2 rounded border border-border/40">
          <span className="text-xs text-muted-foreground flex items-center gap-1 mb-1">
            <Crosshair className="w-3 h-3" /> {uiText('auto.components.1668')}
          </span>
          <span className="font-mono text-sm text-red-500">{signal.targetPrice || '-'}</span>
        </div>
        <div className="flex flex-col bg-background p-2 rounded border border-border/40">
          <span className="text-xs text-muted-foreground flex items-center gap-1 mb-1">
            <ShieldAlert className="w-3 h-3" /> {uiText('auto.components.1669')}
          </span>
          <span className="font-mono text-sm text-green-500">{signal.stopLoss || '-'}</span>
        </div>
      </div>
      
      <p className="text-xs text-secondary-text leading-relaxed bg-background p-3 rounded border border-border/40">
        {signal.reason}
      </p>
    </div>
  );
};
