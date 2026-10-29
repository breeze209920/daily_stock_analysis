import type React from 'react';
import { Suspense, useMemo } from 'react';
import { useSearchParams } from 'react-router-dom';
import { AppPage, PageHeader } from '../components/common';
import { Tooltip } from '../components/common/Tooltip';
import { cn } from '../utils/cn';
import { ALL_TOOLS, TOOL_GROUPS } from './tools/toolRegistry';
import { prefetchRoute } from '../app/pageLoaders';
import { uiText } from '../i18n/translate';

export const ToolsPage: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedKey = searchParams.get('tool');
  const activeKey = ALL_TOOLS.some((item) => item.key === requestedKey)
    ? requestedKey
    : ALL_TOOLS[0]?.key ?? '';
  const active = useMemo(
    () => ALL_TOOLS.find((item) => item.key === activeKey) ?? ALL_TOOLS[0],
    [activeKey],
  );
  const selectTool = (key: string) => {
    const next = new URLSearchParams(searchParams);
    next.set('tool', key);
    setSearchParams(next);
  };

  return (
    <AppPage className="space-y-3">
      <PageHeader
        eyebrow="工具"
        title={uiText('auto.pages.457')}
        description={uiText('auto.pages.458')}
      />
      <nav className="space-y-2" aria-label={uiText('auto.pages.459')}>
          {TOOL_GROUPS.map((group) => (
            <div key={group.group} className="flex flex-col gap-1.5 sm:flex-row sm:items-center sm:gap-3">
              <span className="shrink-0 text-[11px] font-semibold uppercase tracking-[0.18em] text-secondary-text sm:w-16">
                {group.group}
              </span>
              <div className="flex flex-wrap gap-1.5">
                {group.items.map((item) => {
                  const isActive = item.key === active?.key;
                  return (
                    <Tooltip key={item.key} content={item.hint}>
                      <button
                        type="button"
                        aria-current={isActive ? 'page' : undefined}
                        onClick={() => selectTool(item.key)}
                        onPointerEnter={() => prefetchRoute(item.path)}
                        onFocus={() => prefetchRoute(item.path)}
                        className={cn(
                          'rounded-full border px-3 py-1.5 text-sm transition-colors',
                          isActive
                            ? 'border-[var(--nav-active-border)] bg-[var(--nav-active-bg)] font-medium text-[hsl(var(--primary))]'
                            : 'border-border/60 bg-card/60 text-secondary-text hover:bg-hover hover:text-foreground',
                        )}
                      >
                        {item.label}
                      </button>
                    </Tooltip>
                  );
                })}
              </div>
            </div>
          ))}
      </nav>

      <div className="min-w-0 flex-1 rounded-lg border border-border/55 bg-card/45">
        <Suspense
          fallback={(
            <div className="px-4 py-10 text-sm text-secondary-text sm:px-6 lg:px-8">
              正在加载「{active?.label ?? ''}」…
            </div>
          )}
        >
          {active ? <active.Component /> : null}
        </Suspense>
      </div>
    </AppPage>
  );
};

export default ToolsPage;
