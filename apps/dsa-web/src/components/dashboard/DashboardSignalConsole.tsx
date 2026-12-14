import React from 'react';
import useSWR from 'swr';
import { useNavigate } from 'react-router-dom';
import { ArrowRight, Loader2, Radio } from 'lucide-react';

import { decisionSignalsApi } from '../../api/decisionSignals';
import { DecisionSignalCard } from '../decision-signals/DecisionSignalDisplay';
import { uiText } from '../../i18n/translate';

/**
 * 推理中枢「信号」页签：只展示当前有效的决策信号，避免为了看几条信号
 * 跳到完整的 /decision-signals 页面再筛一遍状态。
 */
export const DashboardSignalConsole: React.FC = () => {
  const navigate = useNavigate();
  const { data, error, isLoading } = useSWR(
    ['decision-signals-active'],
    () => decisionSignalsApi.list({ status: 'active', page: 1, pageSize: 5 }),
    { revalidateOnFocus: false, shouldRetryOnError: false, dedupingInterval: 30_000 },
  );

  const items = data?.items ?? [];

  return (
    <div data-testid="dashboard-signal-console" className="space-y-2">
      <div className="flex flex-wrap items-center gap-2 rounded-xl border border-border/45 bg-background/25 px-2.5 py-1.5">
        <Radio className="h-3.5 w-3.5 text-primary" />
        <span className="text-xs font-semibold text-foreground">{uiText('auto.components.615')}</span>
        <span className="font-mono text-labelToken text-muted-text">
          {isLoading ? uiText('auto.components.616') : `${data?.total ?? items.length} 条`}
        </span>
        {isLoading ? <Loader2 className="h-3 w-3 animate-spin text-muted-text" /> : null}
        <button
          type="button"
          onClick={() => navigate('/decision-signals')}
          className="ml-auto flex items-center gap-1 rounded-md border border-border/50 px-2 py-0.5 text-caption text-muted-text transition-colors hover:border-primary/40 hover:text-primary"
        >
          {uiText('auto.components.617')}
          <ArrowRight className="h-3 w-3" />
        </button>
      </div>

      {error ? (
        <p className="rounded-xl border border-danger/30 bg-danger/10 px-3 py-2 text-xs text-danger">
          {uiText('auto.components.618')}
        </p>
      ) : null}

      {!error && !isLoading && items.length === 0 ? (
        <p className="rounded-xl border border-border/45 bg-background/25 px-3 py-4 text-center text-xs text-muted-text">
          {uiText('auto.components.619')}
        </p>
      ) : null}

      {items.length > 0 ? (
        <div className="space-y-2">
          {items.map((item) => (
            <DecisionSignalCard key={item.id} item={item} />
          ))}
        </div>
      ) : null}
    </div>
  );
};
