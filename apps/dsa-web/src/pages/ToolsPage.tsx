import type React from 'react';
import { Suspense, useMemo, useState } from 'react';
import { Search } from 'lucide-react';
import { useSearchParams } from 'react-router-dom';
import { AppPage, PageHeader } from '../components/common';
import { Tooltip } from '../components/common/Tooltip';
import { cn } from '../utils/cn';
import { ALL_TOOLS, TOOL_GROUPS, type ToolItem } from './tools/toolRegistry';
import { prefetchRoute } from '../app/pageLoaders';
import { uiText } from '../i18n/translate';

const RECENT_TOOLS_KEY = 'dsa:tools:recent';
const RECENT_TOOLS_LIMIT = 3;

const readRecentTools = (): string[] => {
  try {
    const parsed = JSON.parse(window.localStorage.getItem(RECENT_TOOLS_KEY) ?? '[]');
    return Array.isArray(parsed) ? parsed.filter((value): value is string => typeof value === 'string') : [];
  } catch {
    return [];
  }
};

const rememberTool = (key: string): string[] => {
  const next = [key, ...readRecentTools().filter((item) => item !== key)].slice(0, RECENT_TOOLS_LIMIT);
  try {
    window.localStorage.setItem(RECENT_TOOLS_KEY, JSON.stringify(next));
  } catch {
    // 隐私模式下 localStorage 可能不可写，最近使用只是增强，不影响主流程。
  }
  return next;
};

export const ToolsPage: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const [query, setQuery] = useState('');
  const [recentKeys, setRecentKeys] = useState<string[]>(() => readRecentTools());
  const requestedKey = searchParams.get('tool');
  const activeKey = ALL_TOOLS.some((item) => item.key === requestedKey)
    ? requestedKey
    : ALL_TOOLS[0]?.key ?? '';
  const active = useMemo(
    () => ALL_TOOLS.find((item) => item.key === activeKey) ?? ALL_TOOLS[0],
    [activeKey],
  );

  const filteredGroups = useMemo(() => {
    const keyword = query.trim().toLowerCase();
    if (!keyword) return TOOL_GROUPS;
    return TOOL_GROUPS
      .map((group) => ({
        ...group,
        items: group.items.filter((item) => (
          `${item.label} ${item.hint} ${item.path}`.toLowerCase().includes(keyword)
        )),
      }))
      .filter((group) => group.items.length > 0);
  }, [query]);

  const recentTools = useMemo(
    () => recentKeys
      .map((key) => ALL_TOOLS.find((item) => item.key === key))
      .filter((item): item is ToolItem => Boolean(item)),
    [recentKeys],
  );

  const selectTool = (key: string) => {
    setRecentKeys(rememberTool(key));
    const next = new URLSearchParams(searchParams);
    next.set('tool', key);
    setSearchParams(next);
  };

  const renderChip = (item: ToolItem) => {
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
              ? 'border-[var(--nav-active-border)] bg-[var(--nav-active-bg)] font-medium text-primary'
              : 'border-border/60 bg-card/60 text-secondary-text hover:bg-hover hover:text-foreground',
          )}
        >
          {item.label}
        </button>
      </Tooltip>
    );
  };

  return (
    <AppPage className="space-y-3">
      <PageHeader
        title={uiText('auto.pages.457')}
        description={uiText('auto.pages.458')}
      />

      <div className="flex items-center gap-2 rounded-lg border border-border/60 bg-card/60 px-3 py-2">
        <Search className="h-4 w-4 shrink-0 text-muted-text" />
        <input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder={uiText('layout.tools.search')}
          aria-label={uiText('layout.tools.search')}
          className="w-full bg-transparent text-sm text-foreground outline-none placeholder:text-muted-text"
        />
      </div>

      <nav className="space-y-2" aria-label={uiText('auto.pages.459')}>
        {!query.trim() && recentTools.length > 0 ? (
          <div className="flex flex-col gap-1.5 sm:flex-row sm:items-center sm:gap-3">
            <span className="shrink-0 whitespace-nowrap text-labelToken font-semibold uppercase tracking-label text-secondary-text sm:w-24">
              {uiText('layout.tools.recent')}
            </span>
            <div className="flex flex-wrap gap-1.5">{recentTools.map(renderChip)}</div>
          </div>
        ) : null}

        {filteredGroups.map((group) => (
          <div key={group.domain} className="flex flex-col gap-1.5 sm:flex-row sm:items-center sm:gap-3">
            <span className="shrink-0 whitespace-nowrap text-labelToken font-semibold uppercase tracking-label text-secondary-text sm:w-24">
              {group.domain}
            </span>
            <div className="flex flex-wrap gap-1.5">{group.items.map(renderChip)}</div>
          </div>
        ))}

        {filteredGroups.length === 0 ? (
          <div className="px-1 py-2 text-sm text-secondary-text">{uiText('layout.tools.empty')}</div>
        ) : null}
      </nav>

      <div className="min-w-0 flex-1 rounded-lg border border-border/55 bg-card/45 p-3 sm:p-4">
        <Suspense
          fallback={(
            <div className="px-4 py-10 text-sm text-secondary-text sm:px-6 lg:px-8">
              正在加载「{active?.label ?? ''}」…
            </div>
          )}
        >
          {active ? <active.Component embedded /> : null}
        </Suspense>
      </div>
    </AppPage>
  );
};

export default ToolsPage;
