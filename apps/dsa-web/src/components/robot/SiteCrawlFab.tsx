import type React from 'react';
import { useEffect, useState } from 'react';
import { Bug, Loader2 } from 'lucide-react';
import { useLocation, useNavigate } from 'react-router-dom';

import { siteCrawlerApi, type SiteCrawlJob } from '../../api/siteCrawler';
import { uiText } from '../../i18n/translate';

const ACTIVE_STATUSES = new Set<SiteCrawlJob['status']>(['queued', 'running']);

const pickRunningJob = (items: SiteCrawlJob[]): SiteCrawlJob | null =>
  items.find((item) => ACTIVE_STATUSES.has(item.status)) ?? null;

/**
 * 全站抓取的悬浮入口：空闲时是「全站爬虫」按钮，有任务在跑时展开为
 * 「全页自动采集中 · N/M 页」，点击进入 `/site-crawler` 查看详情与结果分析。
 *
 * 移动端与桌面端都显示：移动端上移到 `8rem`，避开底部常驻浮标横排；
 * 桌面端维持 `20rem`，位于既有蜘蛛 / 助手浮标上方。
 */
export const SiteCrawlFab: React.FC = () => {
  const [job, setJob] = useState<SiteCrawlJob | null>(null);
  const navigate = useNavigate();
  const location = useLocation();

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      try {
        const result = await siteCrawlerApi.listJobs();
        if (!cancelled) setJob(pickRunningJob(result.items ?? []));
      } catch {
        // 未登录或接口暂不可用时静默，避免在首页反复弹出错误提示
      }
    };
    void load();
    const timer = window.setInterval(() => void load(), 10000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, []);

  // 已经在该页面内时不再显示重复入口
  if (location.pathname === '/site-crawler') return null;

  const pages = job?.stats?.pages_crawled ?? 0;
  const maxPages = job?.request?.max_pages ?? 0;

  return (
    <div className="fixed right-6 z-[92] flex flex-col items-end gap-2 bottom-[calc(8rem+env(safe-area-inset-bottom))] lg:bottom-[calc(20rem+env(safe-area-inset-bottom))]">
      {job ? (
        <button
          type="button"
          onClick={() => navigate('/site-crawler')}
          aria-label={uiText('siteCrawler.fab.running')}
          className="flex items-center gap-2 rounded-full border border-emerald-400/40 bg-background/95 px-3 py-1.5 text-xs font-medium text-foreground shadow-lg backdrop-blur transition-transform hover:scale-[1.02]"
        >
          <span className="relative flex h-2 w-2" aria-hidden="true">
            <span className="absolute inset-0 animate-ping rounded-full bg-emerald-400/70" />
            <span className="h-2 w-2 rounded-full bg-emerald-400" />
          </span>
          <span>{uiText('siteCrawler.fab.running')}</span>
          <span className="text-[11px] text-secondary-text">
            {pages}
            {maxPages ? `/${maxPages}` : ''} {uiText('siteCrawler.fab.pages')}
          </span>
        </button>
      ) : null}

      <button
        type="button"
        onClick={() => navigate('/site-crawler')}
        aria-label={uiText('siteCrawler.fab.idle')}
        title={uiText('siteCrawler.fab.idle')}
        className="flex items-center gap-2 rounded-full border border-border/60 bg-background/95 px-3 py-1.5 text-xs font-medium text-foreground shadow-lg backdrop-blur transition-transform hover:scale-[1.02] hover:border-primary/50"
      >
        {job ? (
          <Loader2 className="h-4 w-4 animate-spin text-emerald-500" />
        ) : (
          <Bug className="h-4 w-4 text-primary" strokeWidth={1.8} />
        )}
        <span>{uiText('siteCrawler.fab.idle')}</span>
      </button>
    </div>
  );
};

export default SiteCrawlFab;
