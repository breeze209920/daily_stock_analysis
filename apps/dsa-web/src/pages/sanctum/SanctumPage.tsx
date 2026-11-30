import { Armchair, MessageCircle, NotebookPen } from 'lucide-react';
import { useSearchParams } from 'react-router-dom';

import { AppPage } from '../../components/common';
import { cn } from '../../utils/cn';
import { SanctumHubPage } from './SanctumHubPage';
import { SanctumSeatsPage } from './SanctumSeatsPage';
import { SanctumWorkbenchPage } from './SanctumWorkbenchPage';
import { uiText } from '../../i18n/translate';

type SanctumTabKey = 'seats' | 'workbench' | 'hub';

const TABS: { key: SanctumTabKey; label: string; icon: React.ReactNode }[] = [
  { key: 'seats', label: '空间预约', icon: <Armchair className="h-4 w-4" aria-hidden="true" /> },
  { key: 'workbench', label: '投研工作台', icon: <NotebookPen className="h-4 w-4" aria-hidden="true" /> },
  { key: 'hub', label: '在线交流', icon: <MessageCircle className="h-4 w-4" aria-hidden="true" /> },
];

const isSanctumTab = (value: string | null): value is SanctumTabKey =>
  value === 'seats' || value === 'workbench' || value === 'hub';

/**
 * 禅静室统一入口：空间预约、投研工作台、在线交流收敛到同一个模块与同一条路由。
 * 旧的 /sanctum/seats、/sanctum/workbench、/sanctum/hub 会在路由层重定向到这里。
 */
export const SanctumPage: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const tabParam = searchParams.get('tab');
  const activeTab: SanctumTabKey = isSanctumTab(tabParam) ? tabParam : 'seats';

  const switchTab = (key: SanctumTabKey) => {
    const next = new URLSearchParams(searchParams);
    next.set('tab', key);
    setSearchParams(next, { replace: true });
  };

  return (
    <AppPage>
      <div
        role="tablist"
        aria-label={uiText('auto.pages.767')}
        className="flex flex-wrap gap-2 rounded-2xl border border-border/50 bg-card/60 p-1.5"
      >
        {TABS.map(({ key, label, icon }) => {
          const active = key === activeTab;
          return (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => switchTab(key)}
              className={cn(
                'flex items-center gap-2 rounded-xl px-3.5 py-2 text-sm transition-colors',
                active
                  ? 'bg-primary/10 font-medium text-primary'
                  : 'text-secondary-text hover:bg-hover hover:text-foreground',
              )}
            >
              {icon}
              {label}
            </button>
          );
        })}
      </div>

      <div className="mt-3">
        {activeTab === 'seats' ? <SanctumSeatsPage /> : null}
        {activeTab === 'workbench' ? <SanctumWorkbenchPage /> : null}
        {activeTab === 'hub' ? <SanctumHubPage /> : null}
      </div>
    </AppPage>
  );
};

export default SanctumPage;
