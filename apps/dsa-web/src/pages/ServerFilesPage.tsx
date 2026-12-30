import React, { useState } from 'react';
import useSWR from 'swr';
import { ArrowLeft, Folder, FileCode2, RefreshCw, Hash, ChevronRight } from 'lucide-react';
import { systemApi, type ServerTreeEntry } from '../api/system';
import { formatLocalDateTime, formatSizeBytes } from '../utils/format';
import { uiText } from '../i18n/translate';

const formatSize = (size: number | null): string => formatSizeBytes(size, '—');

const formatTime = (iso: string | null): string =>
  formatLocalDateTime(iso, { locale: 'zh-CN', hour12: false, empty: '—' });

const ENTRY_TYPES: Record<string, string> = {
  py: 'python', ts: 'typescript', tsx: 'typescript', js: 'javascript',
  json: 'json', yml: 'yaml', yaml: 'yaml', md: 'markdown', css: 'css',
  html: 'html', sh: 'shell', spec: 'spec', txt: 'text',
};

function fileKind(name: string): string {
  const dot = name.lastIndexOf('.');
  if (dot < 0) return 'file';
  return ENTRY_TYPES[name.slice(dot + 1).toLowerCase()] ?? 'file';
}

export const ServerFilesPage: React.FC<{ embedded?: boolean }> = ({ embedded = false }) => {
  const [path, setPath] = useState('');
  const [showHash, setShowHash] = useState(false);

  const { data, error, isLoading, mutate } = useSWR(
    ['server-tree', path, showHash],
    () => systemApi.getServerTree(path, showHash),
    { keepPreviousData: true },
  );

  const version = data?.version ?? {};
  const segments = path ? path.split('/') : [];
  const breadcrumbs = segments.map((seg, i) => ({
    label: seg,
    path: segments.slice(0, i + 1).join('/'),
  }));

  const goTo = (nextPath: string) => setPath(nextPath);
  const openEntry = (entry: ServerTreeEntry) => {
    if (entry.type === 'dir') goTo(entry.path);
  };

  return (
    <div
      className={
        embedded
          ? 'text-foreground'
          : 'min-h-full bg-background text-foreground p-4 md:p-6 max-w-5xl mx-auto'
      }
    >
      <div className="flex items-center justify-between gap-3 mb-3">
        <div className="flex items-center gap-2">
          <Folder className="w-5 h-5 text-primary" />
          <h1 className={embedded ? 'text-base font-semibold' : 'text-lg font-bold'}>{uiText('auto.pages.331')}</h1>
          <span className="text-xs text-muted-text">{uiText('auto.pages.332')}</span>
        </div>
        <button
          type="button"
          onClick={() => mutate()}
          className="flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-medium bg-surface border border-border/50 hover:border-primary/40 transition-colors"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${isLoading ? 'animate-spin' : ''}`} /> {uiText('auto.components.547')}
        </button>
      </div>

      {/* 部署指纹：确认服务器运行版本 */}
      <div className="mb-4 rounded-xl border border-primary/20 bg-surface/60 p-3.5 text-xs space-y-1.5">
        <div className="font-bold text-primary text-sm mb-1">{uiText('auto.pages.333')}</div>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-1 text-muted-text font-mono">
          <span>{uiText('auto.pages.334')} <b className="text-foreground">{String(version.version ?? '—')}</b></span>
          <span>{uiText('auto.pages.335')} <b className="text-foreground">{String(version.build_time ?? '—')}</b></span>
          <span className="truncate">{uiText('auto.pages.336')} <b className="text-foreground">{String(version.frontend_md5 ?? '—')}</b></span>
          <span className="truncate">{uiText('auto.pages.337')} <b className="text-foreground">{String(version.backend_md5 ?? '—')}</b></span>
          <span>{uiText('auto.components.1611')} <b className="text-foreground">{String(version.git_sha ?? '—')}</b></span>
        </div>
      </div>

      {/* 面包屑 + 工具条 */}
      <div className="flex flex-wrap items-center gap-2 mb-3">
        <button
          type="button"
          onClick={() => goTo('')}
          className={`flex items-center gap-1 px-2 py-1 rounded-md text-xs ${path === '' ? 'bg-primary/15 text-primary font-semibold' : 'bg-surface border border-border/40 hover:border-primary/40'}`}
        >
          <Folder className="w-3.5 h-3.5" /> {data?.root ? data.root.split('/').pop() : uiText('auto.pages.338')}
        </button>
        {breadcrumbs.map((cr) => (
          <span key={cr.path} className="flex items-center gap-1">
            <ChevronRight className="w-3 h-3 text-muted-text/50" />
            <button
              type="button"
              onClick={() => goTo(cr.path)}
              className={`px-2 py-1 rounded-md text-xs ${path === cr.path ? 'bg-primary/15 text-primary font-semibold' : 'bg-surface border border-border/40 hover:border-primary/40'}`}
            >
              {cr.label}
            </button>
          </span>
        ))}
        <div className="ml-auto flex items-center gap-2">
          <label className="flex items-center gap-1.5 text-xs text-muted-text cursor-pointer select-none">
            <input
              type="checkbox"
              checked={showHash}
              onChange={(e) => setShowHash(e.target.checked)}
              className="accent-primary"
            />
            <Hash className="w-3.5 h-3.5" /> MD5
          </label>
          {!path && (
            <span className="text-caption text-muted-text/70">{uiText('auto.pages.339')}</span>
          )}
        </div>
      </div>

      {isLoading && !data ? (
        <div className="text-center text-sm text-muted-text py-16">{uiText('auto.pages.340')}</div>
      ) : error ? (
        <div className="rounded-xl border border-danger/30 bg-danger/10 p-6 text-center text-sm">
          <div className="font-semibold text-danger mb-1">{uiText('auto.pages.341')}</div>
          <div className="text-muted-text">
            {error?.response?.status === 401
              ? uiText('auto.pages.342')
              : uiText('auto.pages.343')}
          </div>
        </div>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-border/40">
          <table className="w-full table-min-w-md text-sm">
            <thead>
              <tr className="bg-surface/80 text-xs text-muted-text">
                <th className="text-left px-3 py-2 font-medium">{uiText('auto.components.1847')}</th>
                <th className="text-left px-3 py-2 font-medium w-24">{uiText('auto.pages.344')}</th>
                <th className="text-left px-3 py-2 font-medium w-44">{uiText('auto.pages.345')}</th>
                {showHash && <th className="text-left px-3 py-2 font-medium">MD5</th>}
              </tr>
            </thead>
            <tbody>
              {data?.entries.map((entry) => (
                <tr
                  key={entry.path}
                  onClick={() => openEntry(entry)}
                  className={`border-t border-border/30 ${entry.type === 'dir' ? 'cursor-pointer hover:bg-primary/5' : 'hover:bg-surface/40'}`}
                >
                  <td className="px-3 py-2">
                    <span className="flex items-center gap-2 font-mono">
                      {entry.type === 'dir'
                        ? <Folder className="w-4 h-4 text-amber-500/80 shrink-0" />
                        : <FileCode2 className={`w-4 h-4 shrink-0 ${fileKind(entry.name) === 'file' ? 'text-muted-text/60' : 'text-sky-500/80'}`} />}
                      <span className={entry.type === 'dir' ? 'text-primary font-medium' : ''}>
                        {entry.name}
                        {entry.type === 'dir' && '/'}
                      </span>
                    </span>
                  </td>
                  <td className="px-3 py-2 text-xs text-muted-text font-mono">{formatSize(entry.size)}</td>
                  <td className="px-3 py-2 text-xs text-muted-text">{formatTime(entry.mtime)}</td>
                  {showHash && (
                    <td className="px-3 py-2 text-labelToken text-muted-text font-mono">{entry.md5 ?? '—'}</td>
                  )}
                </tr>
              ))}
              {data && data.entries.length === 0 && (
                <tr>
                  <td colSpan={showHash ? 4 : 3} className="px-3 py-10 text-center text-muted-text text-sm">
                    {uiText('auto.pages.346')}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      )}

      <button
        type="button"
        onClick={() => {
          const parent = segments.slice(0, -1).join('/');
          goTo(parent);
        }}
        disabled={!path}
        className="mt-4 flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs bg-surface border border-border/50 hover:border-primary/40 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
      >
        <ArrowLeft className="w-3.5 h-3.5" /> {uiText('auto.pages.347')}
      </button>
    </div>
  );
};

export default ServerFilesPage;
