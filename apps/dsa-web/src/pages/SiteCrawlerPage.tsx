import type React from 'react';
import { useEffect, useMemo, useState } from 'react';
import { Download, Globe, Loader2, Play, RefreshCw } from 'lucide-react';
import { AppPage, PageHeader } from '../components/common';
import {
  siteCrawlerApi,
  type SiteCrawlAnalysis,
  type SiteCrawlJob,
  type SiteCrawlJobStatus,
  type SiteCrawlRequest,
  type SiteCrawlStats,
} from '../api/siteCrawler';
import { toApiErrorMessage } from '../api/error';
import { uiText } from '../i18n/translate';

const ACTIVE_STATUSES: readonly SiteCrawlJobStatus[] = ['queued', 'running'];

const STATUS_LABELS: Record<SiteCrawlJobStatus, string> = {
  queued: '排队中',
  running: '抓取中',
  succeeded: '已完成',
  failed: '失败',
};

const STATUS_CLASSES: Record<SiteCrawlJobStatus, string> = {
  queued: 'bg-surface text-secondary-text border-border/60',
  running: 'bg-primary/10 text-primary border-primary/30',
  succeeded: 'bg-success/10 text-success border-success/30',
  failed: 'bg-danger/10 text-danger border-danger/30',
};

const isActive = (status: SiteCrawlJobStatus): boolean => ACTIVE_STATUSES.includes(status);

const splitPatterns = (value: string): string[] =>
  value
    .split(/[,，\n]/)
    .map((item) => item.trim())
    .filter(Boolean);

const formatDuration = (seconds?: number): string => {
  if (!seconds || !Number.isFinite(seconds)) return '—';
  if (seconds < 60) return `${seconds.toFixed(1)} 秒`;
  const minutes = Math.floor(seconds / 60);
  const rest = Math.round(seconds % 60);
  return `${minutes} 分 ${rest} 秒`;
};

interface FormState {
  url: string;
  maxPages: number;
  maxDepth: number;
  navigationMode: 'http' | 'browser';
  llmMode: 'off' | 'auto' | 'full';
  requestInterval: number;
  maxPaginationPages: number;
  respectRobots: boolean;
  followSitemaps: boolean;
  sameSiteOnly: boolean;
  include: string;
  exclude: string;
  inlineHtml: boolean;
}

const INITIAL_FORM: FormState = {
  url: 'https://quotes.toscrape.com',
  maxPages: 20,
  maxDepth: 2,
  navigationMode: 'http',
  llmMode: 'off',
  requestInterval: 0.5,
  maxPaginationPages: 10,
  respectRobots: true,
  followSitemaps: true,
  sameSiteOnly: true,
  include: '',
  exclude: '',
  inlineHtml: false,
};

const buildPayload = (form: FormState): SiteCrawlRequest => ({
  url: form.url.trim(),
  max_pages: form.maxPages,
  max_depth: form.maxDepth,
  navigation_mode: form.navigationMode,
  llm_mode: form.llmMode,
  respect_robots: form.respectRobots,
  follow_sitemaps: form.followSitemaps,
  same_site_only: form.sameSiteOnly,
  max_pagination_pages: form.maxPaginationPages,
  request_interval: form.requestInterval,
  include_patterns: splitPatterns(form.include),
  exclude_patterns: splitPatterns(form.exclude),
  inline_html: form.inlineHtml,
});

export const SiteCrawlerPage: React.FC = () => {
  const [form, setForm] = useState<FormState>(INITIAL_FORM);
  const [jobs, setJobs] = useState<SiteCrawlJob[]>([]);
  const [activeJob, setActiveJob] = useState<SiteCrawlJob | null>(null);
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [loadingJobs, setLoadingJobs] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [analysis, setAnalysis] = useState<SiteCrawlAnalysis | null>(null);
  const [analysisLoading, setAnalysisLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refreshJobs = async () => {
    setLoadingJobs(true);
    try {
      const result = await siteCrawlerApi.listJobs();
      setJobs(result.items ?? []);
    } catch (err) {
      setError(toApiErrorMessage(err));
    } finally {
      setLoadingJobs(false);
    }
  };

  useEffect(() => {
    let cancelled = false;
    siteCrawlerApi
      .listJobs()
      .then((result) => {
        if (!cancelled) setJobs(result.items ?? []);
      })
      .catch((err) => {
        if (!cancelled) setError(toApiErrorMessage(err));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!activeJobId) return undefined;
    let cancelled = false;
    let timer: number | undefined;

    const tick = async () => {
      try {
        const job = await siteCrawlerApi.getJob(activeJobId);
        if (cancelled) return;
        setActiveJob(job);
        if (!isActive(job.status) && timer) {
          window.clearInterval(timer);
          timer = undefined;
          void refreshJobs();
        }
      } catch (err) {
        if (!cancelled) setError(toApiErrorMessage(err));
      }
    };

    void tick();
    timer = window.setInterval(() => void tick(), 2000);
    return () => {
      cancelled = true;
      if (timer) window.clearInterval(timer);
    };
  }, [activeJobId]);

  useEffect(() => {
    if (!activeJob || activeJob.status !== 'succeeded') {
      setAnalysis(null);
      return undefined;
    }
    let cancelled = false;
    setAnalysisLoading(true);
    siteCrawlerApi
      .analyzeJob(activeJob.jobId)
      .then((result) => {
        if (!cancelled) setAnalysis(result);
      })
      .catch((err) => {
        if (!cancelled) setError(toApiErrorMessage(err));
      })
      .finally(() => {
        if (!cancelled) setAnalysisLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [activeJob]);

  const update = <K extends keyof FormState>(key: K, value: FormState[K]) => {
    setForm((prev) => ({ ...prev, [key]: value }));
  };

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    setError(null);
    setCreating(true);
    try {
      const job = await siteCrawlerApi.createJob(buildPayload(form));
      setActiveJob(job);
      setActiveJobId(job.jobId);
      setJobs((prev) => [job, ...prev.filter((item) => item.jobId !== job.jobId)]);
    } catch (err) {
      setError(toApiErrorMessage(err));
    } finally {
      setCreating(false);
    }
  };

  const handleSelectJob = (job: SiteCrawlJob) => {
    setActiveJob(job);
    setActiveJobId(isActive(job.status) ? job.jobId : null);
    if (!isActive(job.status)) {
      void siteCrawlerApi
        .getJob(job.jobId)
        .then(setActiveJob)
        .catch((err) => setError(toApiErrorMessage(err)));
    }
  };

  const handleDownload = async () => {
    if (!activeJob) return;
    setDownloading(true);
    setError(null);
    try {
      const blob = await siteCrawlerApi.downloadJob(activeJob.jobId);
      const href = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = href;
      anchor.download = `site-crawl-${activeJob.jobId}.zip`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(href);
    } catch (err) {
      setError(toApiErrorMessage(err));
    } finally {
      setDownloading(false);
    }
  };

  const stats: SiteCrawlStats = activeJob?.stats ?? activeJob?.summary?.stats ?? {};
  const stopReason = activeJob?.summary?.stopReason;
  const recentJobs = useMemo(
    () => [...jobs].sort((a, b) => (b.createdAt ?? '').localeCompare(a.createdAt ?? '')),
    [jobs],
  );

  return (
    <AppPage className="space-y-3">
      <PageHeader
        eyebrow="运维工具"
        title={uiText('auto.pages.698')}
        description={uiText('auto.pages.699')}
      />

      {error ? (
        <div className="rounded-lg border border-danger/30 bg-danger/10 px-3 py-2 text-sm text-danger">
          {error}
        </div>
      ) : null}

      <form
        onSubmit={handleSubmit}
        className="rounded-xl border border-border/60 bg-card/60 p-4 space-y-4"
      >
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <label className="flex flex-col gap-1 text-xs text-secondary-text">
            {uiText('auto.pages.700')}
            <input
              required
              value={form.url}
              onChange={(event) => update('url', event.target.value)}
              placeholder="https://example.com"
              className="rounded-lg border border-border/60 bg-base px-3 py-2 text-sm text-foreground outline-none focus:border-primary/60"
            />
          </label>
          <div className="grid grid-cols-2 gap-3">
            <label className="flex flex-col gap-1 text-xs text-secondary-text">
              {uiText('auto.pages.701')}
              <input
                type="number"
                min={1}
                max={200}
                value={form.maxPages}
                onChange={(event) => update('maxPages', Number(event.target.value))}
                className="rounded-lg border border-border/60 bg-base px-3 py-2 text-sm text-foreground outline-none focus:border-primary/60"
              />
            </label>
            <label className="flex flex-col gap-1 text-xs text-secondary-text">
              {uiText('auto.pages.702')}
              <input
                type="number"
                min={0}
                max={5}
                value={form.maxDepth}
                onChange={(event) => update('maxDepth', Number(event.target.value))}
                className="rounded-lg border border-border/60 bg-base px-3 py-2 text-sm text-foreground outline-none focus:border-primary/60"
              />
            </label>
          </div>
          <label className="flex flex-col gap-1 text-xs text-secondary-text">
            {uiText('auto.pages.703')}
            <select
              value={form.navigationMode}
              onChange={(event) => update('navigationMode', event.target.value as FormState['navigationMode'])}
              className="rounded-lg border border-border/60 bg-base px-3 py-2 text-sm text-foreground outline-none focus:border-primary/60"
            >
              <option value="http">{uiText('auto.pages.704')}</option>
              <option value="browser">{uiText('auto.pages.705')}</option>
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs text-secondary-text">
            {uiText('auto.pages.706')}
            <select
              value={form.llmMode}
              onChange={(event) => update('llmMode', event.target.value as FormState['llmMode'])}
              className="rounded-lg border border-border/60 bg-base px-3 py-2 text-sm text-foreground outline-none focus:border-primary/60"
            >
              <option value="off">{uiText('auto.components.207')}</option>
              <option value="auto">{uiText('auto.pages.707')}</option>
              <option value="full">{uiText('auto.pages.708')}</option>
            </select>
          </label>
          <div className="grid grid-cols-2 gap-3">
            <label className="flex flex-col gap-1 text-xs text-secondary-text">
              {uiText('auto.pages.709')}
              <input
                type="number"
                min={0}
                max={10}
                step={0.1}
                value={form.requestInterval}
                onChange={(event) => update('requestInterval', Number(event.target.value))}
                className="rounded-lg border border-border/60 bg-base px-3 py-2 text-sm text-foreground outline-none focus:border-primary/60"
              />
            </label>
            <label className="flex flex-col gap-1 text-xs text-secondary-text">
              {uiText('auto.pages.710')}
              <input
                type="number"
                min={0}
                max={50}
                value={form.maxPaginationPages}
                onChange={(event) => update('maxPaginationPages', Number(event.target.value))}
                className="rounded-lg border border-border/60 bg-base px-3 py-2 text-sm text-foreground outline-none focus:border-primary/60"
              />
            </label>
          </div>
          <label className="flex flex-col gap-1 text-xs text-secondary-text">
            {uiText('auto.pages.711')}
            <input
              value={form.include}
              onChange={(event) => update('include', event.target.value)}
              placeholder="/article/"
              className="rounded-lg border border-border/60 bg-base px-3 py-2 text-sm text-foreground outline-none focus:border-primary/60"
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-secondary-text">
            {uiText('auto.pages.712')}
            <input
              value={form.exclude}
              onChange={(event) => update('exclude', event.target.value)}
              placeholder="/tag/"
              className="rounded-lg border border-border/60 bg-base px-3 py-2 text-sm text-foreground outline-none focus:border-primary/60"
            />
          </label>
        </div>

        <div className="flex flex-wrap items-center gap-4 text-xs text-secondary-text">
          <label className="flex items-center gap-1.5 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={form.respectRobots}
              onChange={(event) => update('respectRobots', event.target.checked)}
              className="accent-primary"
            />
            {uiText('auto.pages.713')}
          </label>
          <label className="flex items-center gap-1.5 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={form.followSitemaps}
              onChange={(event) => update('followSitemaps', event.target.checked)}
              className="accent-primary"
            />
            {uiText('auto.pages.714')}
          </label>
          <label className="flex items-center gap-1.5 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={form.sameSiteOnly}
              onChange={(event) => update('sameSiteOnly', event.target.checked)}
              className="accent-primary"
            />
            {uiText('auto.pages.715')}
          </label>
          <label className="flex items-center gap-1.5 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={form.inlineHtml}
              onChange={(event) => update('inlineHtml', event.target.checked)}
              className="accent-primary"
            />
            {uiText('auto.pages.716')}
          </label>

          <button
            type="submit"
            disabled={creating}
            className="ml-auto flex items-center gap-1.5 rounded-lg bg-primary px-3.5 py-2 text-sm font-medium text-primary-foreground hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {creating ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
            {uiText('auto.pages.717')}
          </button>
        </div>
      </form>

      {activeJob ? (
        <section className="rounded-xl border border-border/60 bg-card/60 p-4 space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <Globe className="h-4 w-4 text-primary" />
            <span className="text-sm font-semibold text-foreground">{activeJob.request?.url ?? activeJob.jobId}</span>
            <span className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${STATUS_CLASSES[activeJob.status]}`}>
              {STATUS_LABELS[activeJob.status]}
            </span>
            {activeJob.status === 'running' ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" />
            ) : null}
            {activeJob.status === 'succeeded' ? (
              <button
                type="button"
                onClick={() => void handleDownload()}
                disabled={downloading}
                className="ml-auto flex items-center gap-1.5 rounded-lg border border-primary/40 px-3 py-1.5 text-xs font-medium text-primary hover:bg-primary/10 disabled:opacity-50"
              >
                {downloading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />}
                {uiText('auto.pages.718')}
              </button>
            ) : null}
          </div>

          {activeJob.error ? <div className="text-sm text-danger">{activeJob.error}</div> : null}

          <div className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-4">
            <div className="rounded-lg bg-surface/60 px-3 py-2">
              <div className="text-secondary-text">{uiText('auto.pages.719')}</div>
              <div className="text-base font-semibold text-foreground">{stats.pages_crawled ?? 0}</div>
            </div>
            <div className="rounded-lg bg-surface/60 px-3 py-2">
              <div className="text-secondary-text">{uiText('auto.components.2467')}</div>
              <div className="text-base font-semibold text-foreground">{stats.pages_failed ?? 0}</div>
            </div>
            <div className="rounded-lg bg-surface/60 px-3 py-2">
              <div className="text-secondary-text">{uiText('auto.pages.720')}</div>
              <div className="text-base font-semibold text-foreground">{stats.links_discovered ?? 0}</div>
            </div>
            <div className="rounded-lg bg-surface/60 px-3 py-2">
              <div className="text-secondary-text">{uiText('auto.pages.132')}</div>
              <div className="text-base font-semibold text-foreground">{formatDuration(stats.duration_seconds)}</div>
            </div>
            <div className="rounded-lg bg-surface/60 px-3 py-2">
              <div className="text-secondary-text">{uiText('auto.pages.721')}</div>
              <div className="text-base font-semibold text-foreground">{stats.pagination_pages ?? 0}</div>
            </div>
            <div className="rounded-lg bg-surface/60 px-3 py-2">
              <div className="text-secondary-text">{uiText('auto.pages.722')}</div>
              <div className="text-base font-semibold text-foreground">{stats.robots_blocked ?? 0}</div>
            </div>
            <div className="rounded-lg bg-surface/60 px-3 py-2">
              <div className="text-secondary-text">{uiText('auto.pages.723')}</div>
              <div className="text-base font-semibold text-foreground">{stats.llm_calls ?? 0}</div>
            </div>
            <div className="rounded-lg bg-surface/60 px-3 py-2">
              <div className="text-secondary-text">{uiText('auto.pages.724')}</div>
              <div className="text-base font-semibold text-foreground">{stopReason ?? '—'}</div>
            </div>
          </div>

          {activeJob.runDir ? (
            <div className="truncate text-[11px] text-secondary-text font-mono">{uiText('auto.pages.725')}{activeJob.runDir}</div>
          ) : null}
        </section>
      ) : null}

      {activeJob?.status === 'succeeded' ? (
        <section className="rounded-xl border border-border/60 bg-card/60">
          <div className="flex items-center justify-between gap-2 border-b border-border/40 px-4 py-2.5">
            <span className="text-sm font-semibold text-foreground">{uiText('siteCrawler.analysis.title')}</span>
            {analysisLoading ? <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" /> : null}
          </div>
          {analysis ? (
            <div className="space-y-3 p-4">
              <div className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-4">
                <div className="rounded-lg bg-surface/60 px-3 py-2">
                  <div className="text-secondary-text">{uiText('siteCrawler.analysis.totalPages')}</div>
                  <div className="text-base font-semibold text-foreground">{analysis.insights.totalPages ?? 0}</div>
                </div>
                <div className="rounded-lg bg-surface/60 px-3 py-2">
                  <div className="text-secondary-text">{uiText('siteCrawler.analysis.pagesWithContent')}</div>
                  <div className="text-base font-semibold text-foreground">{analysis.insights.pagesWithContent ?? 0}</div>
                </div>
                <div className="rounded-lg bg-surface/60 px-3 py-2">
                  <div className="text-secondary-text">{uiText('siteCrawler.analysis.avgWords')}</div>
                  <div className="text-base font-semibold text-foreground">{analysis.insights.avgWordCount ?? 0}</div>
                </div>
                <div className="rounded-lg bg-surface/60 px-3 py-2">
                  <div className="text-secondary-text">{uiText('siteCrawler.analysis.maxWords')}</div>
                  <div className="text-base font-semibold text-foreground">{analysis.insights.maxWordCount ?? 0}</div>
                </div>
              </div>

              {analysis.insights.pageTypes && Object.keys(analysis.insights.pageTypes).length > 0 ? (
                <div className="flex flex-wrap items-center gap-2 text-xs text-secondary-text">
                  <span className="text-foreground">{uiText('siteCrawler.analysis.pageTypes')}</span>
                  {Object.entries(analysis.insights.pageTypes).map(([type, count]) => (
                    <span key={type} className="rounded-full border border-border/60 px-2 py-0.5">
                      {type} · {count}
                    </span>
                  ))}
                </div>
              ) : null}

              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="text-xs text-secondary-text">
                      <th className="px-3 py-2 text-left font-medium">{uiText('siteCrawler.analysis.pageTitle')}</th>
                      <th className="px-3 py-2 text-left font-medium">{uiText('siteCrawler.analysis.pageType')}</th>
                      <th className="px-3 py-2 text-left font-medium">{uiText('siteCrawler.analysis.words')}</th>
                      <th className="px-3 py-2 text-left font-medium">{uiText('siteCrawler.analysis.depth')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {analysis.pages.map((page) => (
                      <tr key={page.url} className="border-t border-border/30">
                        <td className="max-w-[24rem] truncate px-3 py-2 text-xs">
                          <a
                            href={page.url}
                            target="_blank"
                            rel="noreferrer"
                            className="text-primary hover:underline"
                          >
                            {page.title || page.url}
                          </a>
                        </td>
                        <td className="px-3 py-2 text-xs text-secondary-text">{page.pageType ?? '—'}</td>
                        <td className="px-3 py-2 text-xs text-secondary-text">{page.wordCount ?? 0}</td>
                        <td className="px-3 py-2 text-xs text-secondary-text">{page.depth ?? 0}</td>
                      </tr>
                    ))}
                    {analysis.pages.length === 0 ? (
                      <tr>
                        <td colSpan={4} className="px-3 py-8 text-center text-sm text-secondary-text">
                          {uiText('siteCrawler.analysis.empty')}
                        </td>
                      </tr>
                    ) : null}
                  </tbody>
                </table>
              </div>
            </div>
          ) : (
            <div className="px-4 py-8 text-center text-sm text-secondary-text">
              {analysisLoading ? uiText('siteCrawler.analysis.loading') : uiText('siteCrawler.analysis.empty')}
            </div>
          )}
        </section>
      ) : null}

      <section className="rounded-xl border border-border/60 bg-card/60">
        <div className="flex items-center justify-between gap-2 border-b border-border/40 px-4 py-2.5">
          <span className="text-sm font-semibold text-foreground">{uiText('auto.pages.726')}</span>
          <button
            type="button"
            onClick={() => void refreshJobs()}
            className="flex items-center gap-1 rounded-lg border border-border/60 px-2.5 py-1.5 text-xs text-secondary-text hover:border-primary/40 hover:text-foreground"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loadingJobs ? 'animate-spin' : ''}`} />
            {uiText('auto.components.547')}
          </button>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-xs text-secondary-text">
                <th className="px-4 py-2 text-left font-medium">{uiText('auto.components.857')}</th>
                <th className="px-4 py-2 text-left font-medium">{uiText('auto.components.15')}</th>
                <th className="px-4 py-2 text-left font-medium">{uiText('auto.pages.727')}</th>
                <th className="px-4 py-2 text-left font-medium">{uiText('auto.pages.728')}</th>
              </tr>
            </thead>
            <tbody>
              {recentJobs.map((job) => (
                <tr
                  key={job.jobId}
                  onClick={() => handleSelectJob(job)}
                  className="cursor-pointer border-t border-border/30 hover:bg-primary/5"
                >
                  <td className="max-w-[22rem] truncate px-4 py-2 font-mono text-xs text-foreground">
                    {job.request?.url ?? job.jobId}
                  </td>
                  <td className="px-4 py-2">
                    <span className={`rounded-full border px-2 py-0.5 text-[11px] ${STATUS_CLASSES[job.status]}`}>
                      {STATUS_LABELS[job.status]}
                    </span>
                  </td>
                  <td className="px-4 py-2 text-xs text-secondary-text">{job.stats?.pages_crawled ?? 0}</td>
                  <td className="px-4 py-2 text-xs text-secondary-text">{job.createdAt ?? '—'}</td>
                </tr>
              ))}
              {recentJobs.length === 0 ? (
                <tr>
                  <td colSpan={4} className="px-4 py-10 text-center text-sm text-secondary-text">
                    {uiText('auto.pages.729')}
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
      </section>
    </AppPage>
  );
};

export default SiteCrawlerPage;
