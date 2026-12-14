import React from 'react';
import useSWR from 'swr';
import { useNavigate } from 'react-router-dom';
import { ArrowRight, Rocket } from 'lucide-react';

import { newStocksApi } from '../../api/newStocks';
import { uiText } from '../../i18n/translate';

/**
 * 「选股成果」页签里的新股概览条：把新股识别的交叉校验结果直接带进盯盘大屏，
 * 完整清单与复核仍在 /ipo。
 */
export const DashboardNewStockStrip: React.FC = () => {
  const navigate = useNavigate();
  const { data, error } = useSWR(
    'new-stocks-stats',
    () => newStocksApi.stats(),
    { revalidateOnFocus: false, shouldRetryOnError: false, dedupingInterval: 60_000 },
  );

  return (
    <div
      data-testid="dashboard-new-stock-strip"
      className="flex flex-wrap items-center gap-2 rounded-xl border border-border/45 bg-background/25 px-2.5 py-1.5 text-labelToken"
    >
      <Rocket className="h-3.5 w-3.5 text-amber-400" />
      <span className="text-xs font-semibold text-foreground">{uiText('auto.components.579')}</span>
      {error ? (
        <span className="text-muted-text">{uiText('auto.components.580')}</span>
      ) : (
        <>
          <span className="text-muted-text">
            {uiText('auto.components.581')} <b className="font-mono text-success">{data?.verified ?? '—'}</b>
          </span>
          <span className="text-muted-text">
            {uiText('auto.components.582')} <b className="font-mono text-danger">{data?.conflicts ?? '—'}</b>
          </span>
          <span className="text-muted-text">
            {uiText('auto.components.583')} <b className="font-mono text-warning">{data?.unverified ?? '—'}</b>
          </span>
        </>
      )}
      <button
        type="button"
        onClick={() => navigate('/ipo')}
        className="ml-auto flex items-center gap-1 rounded-md border border-border/50 px-2 py-0.5 text-caption text-muted-text transition-colors hover:border-primary/40 hover:text-primary"
      >
        {uiText('auto.components.584')}
        <ArrowRight className="h-3 w-3" />
      </button>
    </div>
  );
};
