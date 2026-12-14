import React, { useCallback, useEffect, useMemo, useState } from 'react';

import { fetchUiTextCatalog, uiTextApi, type UiTextCatalogItem, type UiTextVersionSummary } from '../../api/uiText';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { UI_TEXT, type UiLanguage } from '../../i18n/uiText';
import {
  getUiTextOverrideVersion,
  refreshUiTextOverrides,
  useUiTextOverrides,
} from '../../i18n/uiTextOverrides';
import { Button, ConfirmDialog } from '../common';
import { SettingsSectionCard } from './SettingsSectionCard';

const PAGE_SIZE = 40;

type DraftMap = Record<string, string>;

const FRONTEND_KEYS = Object.keys(UI_TEXT.zh) as string[];

// 后端文案键的分类由键前缀推导，与 `backend_copy` 的 group 语义一致。
const BACKEND_NOTIFY_CATEGORY = 'backend.notify';
const BACKEND_BOT_CATEGORY = 'backend.bot';

function categoryOf(key: string): string {
  if (key.startsWith(`${BACKEND_NOTIFY_CATEGORY}.`)) return BACKEND_NOTIFY_CATEGORY;
  if (key.startsWith(`${BACKEND_BOT_CATEGORY}.`)) return BACKEND_BOT_CATEGORY;
  return key.split('.')[0] ?? 'other';
}

/**
 * 「设置 → 文案配置」：集中查看 / 检索 / 编辑全站文案。
 *
 * - 默认文案永远是代码内置的 `UI_TEXT`，服务端只保存覆盖值；留空保存即恢复默认。
 * - 保存后立即 `refreshUiTextOverrides(true)`，全站 `t()` 调用方同步重渲染，无需重新编译或重启。
 * - 每次保存/重置/恢复都会在后端生成版本快照，可在此回溯与恢复。
 */
export const UiTextConfigPanel: React.FC = () => {
  const { t, language } = useUiLanguage();
  const overrides = useUiTextOverrides();

  const [editLanguage, setEditLanguage] = useState<UiLanguage>(language);
  const [keyword, setKeyword] = useState('');
  const [category, setCategory] = useState('*');
  const [page, setPage] = useState(1);
  const [drafts, setDrafts] = useState<DraftMap>({});
  const [isSaving, setIsSaving] = useState(false);
  const [status, setStatus] = useState<{ type: 'success' | 'error'; text: string } | null>(null);
  const [isVersionOpen, setIsVersionOpen] = useState(false);
  const [versions, setVersions] = useState<UiTextVersionSummary[]>([]);
  const [versionLoading, setVersionLoading] = useState(false);
  const [versionError, setVersionError] = useState('');
  const [restoreTarget, setRestoreTarget] = useState<UiTextVersionSummary | null>(null);
  const [backendItems, setBackendItems] = useState<UiTextCatalogItem[]>([]);

  const editDefaults = UI_TEXT[editLanguage];
  const editOverrides = overrides[editLanguage] ?? {};

  // 首次进入拉取一次最新覆盖值（Provider 已拉过一次，这里只做对齐）
  // 同时拉取后端文案目录，把通知 / 机器人键并入同一列表。
  useEffect(() => {
    void refreshUiTextOverrides();
    let cancelled = false;
    void fetchUiTextCatalog()
      .then((result) => {
        if (!cancelled) setBackendItems(result.items ?? []);
      })
      .catch(() => {
        // 目录不可用时仅展示前端文案，不阻断既有编辑 / 保存流程。
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const backendDefaults = useMemo(() => {
    const map: Record<string, string> = {};
    backendItems.forEach((item) => {
      map[item.key] = item.default_text;
    });
    return map;
  }, [backendItems]);

  const allKeys = useMemo(
    () => [...FRONTEND_KEYS, ...backendItems.map((item) => item.key)],
    [backendItems],
  );

  const categories = useMemo(
    () => Array.from(new Set(allKeys.map(categoryOf))).sort(),
    [allKeys],
  );

  const defaultText = useCallback(
    (key: string) => backendDefaults[key] ?? (editDefaults as Record<string, string>)[key] ?? '',
    [backendDefaults, editDefaults],
  );

  const categoryLabel = (value: string): string => {
    if (value === BACKEND_NOTIFY_CATEGORY) return t('uiText.categoryBackendNotify');
    if (value === BACKEND_BOT_CATEGORY) return t('uiText.categoryBackendBot');
    return value;
  };

  const draftKey = useCallback((key: string) => `${editLanguage}:${key}`, [editLanguage]);

  const rows = useMemo(() => {
    const lower = keyword.trim().toLowerCase();
    return allKeys.filter((key) => {
      if (category !== '*' && categoryOf(key) !== category) return false;
      if (!lower) return true;
      const current = editOverrides[key] ?? '';
      return (
        key.toLowerCase().includes(lower)
        || defaultText(key).toLowerCase().includes(lower)
        || current.toLowerCase().includes(lower)
      );
    });
  }, [allKeys, keyword, category, defaultText, editOverrides]);

  const pageCount = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  const safePage = Math.min(page, pageCount);
  const pageRows = rows.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE);

  const dirtyItems = useMemo(
    () =>
      Object.entries(drafts)
        .filter(([compoundKey]) => compoundKey.startsWith(`${editLanguage}:`))
        .map(([compoundKey, text]) => ({
          key: compoundKey.slice(editLanguage.length + 1),
          language: editLanguage,
          text,
        }))
        .filter((item) => (editOverrides[item.key] ?? '') !== item.text),
    [drafts, editLanguage, editOverrides],
  );

  const modifiedCount = Object.values(overrides.zh).length + Object.values(overrides.en).length;

  const handleDraftChange = (key: string, value: string) => {
    setDrafts((prev) => ({ ...prev, [draftKey(key)]: value }));
  };

  const handleResetOne = (key: string) => {
    setDrafts((prev) => ({ ...prev, [draftKey(key)]: '' }));
  };

  const handleSave = async () => {
    if (!dirtyItems.length || isSaving) return;
    setIsSaving(true);
    setStatus(null);
    try {
      const result = await uiTextApi.saveEntries(dirtyItems, `ui-text ${editLanguage} update`);
      await refreshUiTextOverrides(true);
      setDrafts({});
      setStatus({ type: 'success', text: `${t('uiText.saved')} · v${result.version}` });
    } catch (err) {
      setStatus({
        type: 'error',
        text: err instanceof Error && err.message ? err.message : t('uiText.saveFailed'),
      });
    } finally {
      setIsSaving(false);
    }
  };

  const loadVersions = useCallback(async () => {
    setVersionLoading(true);
    setVersionError('');
    try {
      const result = await uiTextApi.listVersions(50);
      setVersions(result.items ?? []);
    } catch {
      setVersionError(t('uiText.versionLoadFailed'));
    } finally {
      setVersionLoading(false);
    }
  }, [t]);

  const openVersions = () => {
    setIsVersionOpen(true);
    void loadVersions();
  };

  const handleRestore = async () => {
    if (!restoreTarget) return;
    try {
      await uiTextApi.restoreVersion(restoreTarget.id);
      await refreshUiTextOverrides(true);
      setDrafts({});
      setRestoreTarget(null);
      setStatus({ type: 'success', text: t('uiText.versionRestored') });
      void loadVersions();
    } catch {
      setRestoreTarget(null);
      setStatus({ type: 'error', text: t('uiText.saveFailed') });
    }
  };

  return (
    <SettingsSectionCard title={t('uiText.title')} description={t('uiText.description')}>
      <div className="flex flex-col gap-2">
        {/* ── 工具栏：语言 / 分类 / 检索 / 统计 / 版本历史 ── */}
        <div className="flex flex-wrap items-center gap-1.5">
          <div className="flex items-center gap-0.5 rounded-md border border-border/45 p-0.5">
            {(['zh', 'en'] as const).map((lang) => (
              <button
                key={lang}
                type="button"
                aria-pressed={editLanguage === lang}
                onClick={() => setEditLanguage(lang)}
                className={`rounded px-1.5 py-0.5 text-labelToken transition-colors ${
                  editLanguage === lang
                    ? 'bg-primary/15 font-semibold text-primary'
                    : 'text-muted-text hover:text-foreground'
                }`}
              >
                {t(lang === 'zh' ? 'uiText.languageZh' : 'uiText.languageEn')}
              </button>
            ))}
          </div>

          <select
            aria-label={t('uiText.categoryAll')}
            value={category}
            onChange={(event) => {
              setCategory(event.target.value);
              setPage(1);
            }}
            className="rounded-md border border-border/50 bg-background/40 px-1.5 py-1 text-labelToken text-foreground outline-none"
          >
            <option value="*">{t('uiText.categoryAll')}</option>
            {categories.map((item) => (
              <option key={item} value={item}>{categoryLabel(item)}</option>
            ))}
          </select>

          <input
            type="search"
            value={keyword}
            aria-label={t('uiText.searchPlaceholder')}
            placeholder={t('uiText.searchPlaceholder')}
            onChange={(event) => {
              setKeyword(event.target.value);
              setPage(1);
            }}
            className="min-w-[160px] flex-1 rounded-md border border-border/50 bg-background/40 px-2 py-1 text-labelToken text-foreground outline-none focus:border-primary/50"
          />

          <span className="font-mono text-caption text-muted-text">
            {t('uiText.total', { count: rows.length })}
            {modifiedCount > 0 ? ` · ${t('uiText.modifiedTotal', { count: modifiedCount })}` : ''}
          </span>

          <Button type="button" size="sm" variant="settings-secondary" onClick={openVersions}>
            {t('uiText.versionHistory')}
          </Button>
        </div>

        {status ? (
          <p className={`text-labelToken ${status.type === 'success' ? 'text-emerald-500' : 'text-danger'}`}>
            {status.text}
          </p>
        ) : null}

        {/* ── 文案列表 ── */}
        {pageRows.length === 0 ? (
          <p className="py-6 text-center text-labelToken text-muted-text">{t('uiText.noResult')}</p>
        ) : (
          <div className="flex flex-col divide-y divide-border/25 rounded-lg border border-border/30">
            {pageRows.map((key) => {
              const current = editOverrides[key] ?? '';
              const value = drafts[draftKey(key)] ?? current;
              const isDirty = value !== current;
              const isOverridden = Boolean(current);
              return (
                <div key={key} className="flex flex-col gap-1 px-2 py-1.5 sm:flex-row sm:items-center sm:gap-2">
                  <div className="flex min-w-0 flex-col gap-0.5 sm:w-[38%]">
                    <div className="flex items-center gap-1">
                      <span className="truncate font-mono text-caption text-muted-text/80">{key}</span>
                      {isOverridden ? (
                        <span className="shrink-0 rounded border border-amber-500/30 bg-amber-500/10 px-1 text-microToken text-amber-400">
                          {t('uiText.overrideBadge')}
                        </span>
                      ) : null}
                    </div>
                    <span className="truncate text-labelToken text-muted-text/70">
                      {t('uiText.defaultLabel')}：{defaultText(key)}
                    </span>
                  </div>

                  <div className="flex min-w-0 flex-1 items-center gap-1">
                    <input
                      value={value}
                      aria-label={t('uiText.editAria', { key })}
                      placeholder={defaultText(key)}
                      onChange={(event) => handleDraftChange(key, event.target.value)}
                      className={`min-w-0 flex-1 rounded-md border px-2 py-1 text-labelToken outline-none transition-colors ${
                        isDirty
                          ? 'border-primary/60 bg-primary/5 text-foreground'
                          : 'border-border/45 bg-background/40 text-foreground focus:border-primary/50'
                      }`}
                    />
                    <button
                      type="button"
                      onClick={() => handleResetOne(key)}
                      aria-label={t('uiText.resetOneAria', { key })}
                      className="shrink-0 rounded-md border border-border/45 px-1.5 py-1 text-caption text-muted-text transition-colors hover:border-primary/40 hover:text-foreground"
                    >
                      {t('uiText.resetOne')}
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {/* ── 分页与保存 ── */}
        <div className="flex flex-wrap items-center justify-between gap-1.5">
          <div className="flex items-center gap-1.5">
            <Button
              type="button"
              size="sm"
              variant="settings-secondary"
              disabled={safePage <= 1}
              onClick={() => setPage((prev) => Math.max(1, prev - 1))}
            >
              {t('uiText.pagePrev')}
            </Button>
            <span className="font-mono text-caption text-muted-text">
              {t('uiText.pageInfo', { page: safePage, pages: pageCount })}
            </span>
            <Button
              type="button"
              size="sm"
              variant="settings-secondary"
              disabled={safePage >= pageCount}
              onClick={() => setPage((prev) => Math.min(pageCount, prev + 1))}
            >
              {t('uiText.pageNext')}
            </Button>
          </div>

          <div className="flex items-center gap-2">
            {dirtyItems.length > 0 ? (
              <span className="text-labelToken text-amber-400">
                {t('uiText.unsavedCount', { count: dirtyItems.length })}
              </span>
            ) : null}
            <Button
              type="button"
              size="sm"
              variant="settings-primary"
              disabled={isSaving || dirtyItems.length === 0}
              onClick={() => void handleSave()}
            >
              {isSaving ? t('uiText.saving') : t('uiText.save')}
            </Button>
          </div>
        </div>

        {/* ── 版本历史 ── */}
        {isVersionOpen ? (
          <div className="rounded-lg border border-border/35 bg-surface/20 p-2">
            <div className="mb-1 flex items-center justify-between gap-2">
              <span className="text-labelToken font-semibold text-foreground">{t('uiText.versionHistory')}</span>
              <div className="flex items-center gap-1">
                <span className="font-mono text-caption text-muted-text">v{getUiTextOverrideVersion()}</span>
                <button
                  type="button"
                  onClick={() => setIsVersionOpen(false)}
                  aria-label={t('common.close')}
                  className="rounded px-1.5 py-0.5 text-caption text-muted-text hover:text-foreground"
                >
                  {t('common.close')}
                </button>
              </div>
            </div>

            {versionLoading ? (
              <p className="py-2 text-labelToken text-muted-text">{t('common.loading')}</p>
            ) : versionError ? (
              <p className="py-2 text-labelToken text-danger">{versionError}</p>
            ) : versions.length === 0 ? (
              <p className="py-2 text-labelToken text-muted-text">{t('uiText.versionEmpty')}</p>
            ) : (
              <div className="flex max-h-56 flex-col gap-1 overflow-y-auto">
                {versions.map((version) => (
                  <div
                    key={version.id}
                    className="flex items-center justify-between gap-2 rounded border border-border/30 px-2 py-1"
                  >
                    <div className="flex min-w-0 flex-col">
                      <span className="truncate text-labelToken text-foreground">
                        #{version.id} · {version.summary || t('uiText.versionChangedKeys', { count: version.changed_keys_count })}
                      </span>
                      <span className="truncate font-mono text-caption text-muted-text/80">
                        {version.created_at} · {version.operator || t('uiText.versionUnknownOperator')}
                      </span>
                    </div>
                    <button
                      type="button"
                      onClick={() => setRestoreTarget(version)}
                      className="shrink-0 rounded border border-border/45 px-1.5 py-0.5 text-caption text-muted-text transition-colors hover:border-primary/40 hover:text-foreground"
                    >
                      {t('uiText.versionRestore')}
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        ) : null}
      </div>

      <ConfirmDialog
        isOpen={Boolean(restoreTarget)}
        title={t('uiText.versionRestoreConfirmTitle')}
        message={`${t('uiText.versionRestoreConfirmMessage')}${restoreTarget ? ` (#${restoreTarget.id})` : ''}`}
        confirmText={t('uiText.versionRestore')}
        cancelText={t('common.cancel')}
        onConfirm={() => void handleRestore()}
        onCancel={() => setRestoreTarget(null)}
      />
    </SettingsSectionCard>
  );
};
