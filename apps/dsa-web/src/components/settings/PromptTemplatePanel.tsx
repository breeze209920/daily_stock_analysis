import React, { useCallback, useEffect, useMemo, useState } from 'react';

import {
  extractPromptErrors,
  isPromptAuthError,
  promptErrorMessage,
  promptTemplatesApi,
  type PromptCatalogItem,
  type PromptKind,
  type PromptPreviewResult,
  type PromptVersionSummary,
} from '../../api/promptTemplates';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { Button, Modal, notification } from '../common';
import { SettingsSectionCard } from './SettingsSectionCard';

type BusyAction = 'save' | 'reset' | 'preview' | 'restore';

/** 草稿只记录用户明确编辑过的那一条，未编辑时回落到条目自身的覆盖 / 默认内容。 */
type DraftState = { id: string | null; content: string };

/** group 与 kind 一一对应：`prompt` 为系统提示词，`template` 为报告模板。 */
const GROUP_ORDER: PromptKind[] = ['prompt', 'template'];

function groupRank(group: string): number {
  const index = GROUP_ORDER.indexOf(group as PromptKind);
  return index === -1 ? GROUP_ORDER.length : index;
}

/**
 * 「设置 → Prompt 与报告模板」：查看 / 覆盖 LLM 系统提示词与 Jinja 报告模板。
 *
 * - 服务端只保存覆盖值，`default_content` 始终是代码内置默认内容，恢复默认即回到它。
 * - 需要管理员权限：目录或写操作返回 401/403 时只在本面板内提示，不影响其它页签。
 * - 保存失败（HTTP 422）时保留当前草稿，并逐条展示后端返回的校验错误。
 */
export const PromptTemplatePanel: React.FC = () => {
  const { t } = useUiLanguage();

  const [items, setItems] = useState<PromptCatalogItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [draftState, setDraftState] = useState<DraftState>({ id: null, content: '' });
  const [keyword, setKeyword] = useState('');
  const [catalogLoading, setCatalogLoading] = useState(true);
  const [catalogError, setCatalogError] = useState('');
  const [authBlocked, setAuthBlocked] = useState(false);
  const [status, setStatus] = useState<{ type: 'success' | 'error'; text: string } | null>(null);
  const [validationErrors, setValidationErrors] = useState<string[]>([]);
  const [busy, setBusy] = useState<BusyAction | null>(null);

  const [previewOpen, setPreviewOpen] = useState(false);
  const [preview, setPreview] = useState<PromptPreviewResult | null>(null);

  const [versionsOpen, setVersionsOpen] = useState(false);
  const [versions, setVersions] = useState<PromptVersionSummary[]>([]);
  const [versionsLoading, setVersionsLoading] = useState(false);
  const [versionsError, setVersionsError] = useState('');

  const [confirmResetOpen, setConfirmResetOpen] = useState(false);

  const selected = useMemo(
    () => items.find((item) => item.id === selectedId) ?? null,
    [items, selectedId],
  );

  // 未编辑时展示条目的覆盖内容（无覆盖则展示默认内容）
  const activeContent = selected
    ? (draftState.id === selected.id ? draftState.content : selected.override_content ?? selected.default_content)
    : '';
  const savedContent = selected ? selected.override_content ?? selected.default_content : '';
  const isDirty = Boolean(selected) && activeContent !== savedContent;
  const isOverridden = Boolean(selected?.override_content);

  const loadCatalog = useCallback(async () => {
    setCatalogLoading(true);
    setCatalogError('');
    try {
      const result = await promptTemplatesApi.getCatalog();
      const nextItems = result.items ?? [];
      setItems(nextItems);
      setSelectedId((prevId) => (
        prevId && nextItems.some((item) => item.id === prevId) ? prevId : nextItems[0]?.id ?? null
      ));
      setAuthBlocked(false);
    } catch (error) {
      if (isPromptAuthError(error)) {
        setAuthBlocked(true);
        return;
      }
      setCatalogError(t('settings.prompt.loadFailed'));
    } finally {
      setCatalogLoading(false);
    }
  }, [t]);

  useEffect(() => {
    // 首次进入需要同步置为加载态，这里显式豁免 set-state-in-effect 规则
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadCatalog();
  }, [loadCatalog]);

  const listRows = useMemo(() => {
    const lower = keyword.trim().toLowerCase();
    if (!lower) return items;
    return items.filter((item) => {
      const content = item.override_content ?? item.default_content;
      return (
        item.title.toLowerCase().includes(lower)
        || item.id.toLowerCase().includes(lower)
        || item.description.toLowerCase().includes(lower)
        || item.source_path.toLowerCase().includes(lower)
        || content.toLowerCase().includes(lower)
      );
    });
  }, [items, keyword]);

  const grouped = useMemo(() => {
    const map = new Map<string, PromptCatalogItem[]>();
    listRows.forEach((item) => {
      const group = item.group || item.kind;
      const list = map.get(group) ?? [];
      list.push(item);
      map.set(group, list);
    });
    return Array.from(map.entries()).sort((a, b) => groupRank(a[0]) - groupRank(b[0]));
  }, [listRows]);

  const groupLabel = (group: string): string => {
    if (group === 'prompt') return t('settings.prompt.groupPrompt');
    if (group === 'template') return t('settings.prompt.groupTemplate');
    return group;
  };

  const kindLabel = (kind: PromptKind): string => (
    kind === 'template' ? t('settings.prompt.kindTemplate') : t('settings.prompt.kindPrompt')
  );

  const actionLabel = (action: string): string => {
    if (action === 'save') return t('settings.prompt.actionSave');
    if (action === 'reset') return t('settings.prompt.actionReset');
    if (action === 'restore') return t('settings.prompt.actionRestore');
    return action;
  };

  // 详情同步失败时保留本地已确认的覆盖内容，避免把「保存成功」回退成失败提示
  const syncItemDetail = useCallback(async (id: string) => {
    try {
      const fresh = await promptTemplatesApi.getPrompt(id);
      setItems((prev) => prev.map((item) => (item.id === id ? fresh : item)));
    } catch {
      // 覆盖内容已由保存 / 恢复接口确认，这里仅用于同步 updated_at 等元数据
    }
  }, []);

  const selectItem = (item: PromptCatalogItem) => {
    setSelectedId(item.id);
    setDraftState({ id: null, content: '' });
    setStatus(null);
    setValidationErrors([]);
  };

  const loadVersions = useCallback(async (id: string) => {
    setVersionsLoading(true);
    setVersionsError('');
    try {
      const result = await promptTemplatesApi.listVersions(id);
      setVersions(result.items ?? []);
    } catch (error) {
      if (isPromptAuthError(error)) {
        setVersionsOpen(false);
        setAuthBlocked(true);
        return;
      }
      setVersionsError(t('settings.prompt.versionLoadFailed'));
    } finally {
      setVersionsLoading(false);
    }
  }, [t]);

  const openVersions = () => {
    if (!selected) return;
    setVersionsOpen(true);
    void loadVersions(selected.id);
  };

  const handleSave = async () => {
    if (!selected || busy) return;
    const id = selected.id;
    const content = activeContent;
    setBusy('save');
    setStatus(null);
    setValidationErrors([]);
    try {
      const result = await promptTemplatesApi.updatePrompt(id, content);
      // 先乐观更新本地覆盖内容，保证保存成功立即可见
      setItems((prev) => prev.map((item) => (item.id === id ? { ...item, override_content: content } : item)));
      setDraftState({ id, content });
      await syncItemDetail(id);
      const warnings = result.warnings ?? [];
      notification.success({
        message: `${t('settings.prompt.saved')} · v${result.version}`,
        description: warnings.length > 0 ? warnings.join('；') : undefined,
      });
      setStatus({ type: 'success', text: `${t('settings.prompt.saved')} · v${result.version}` });
      if (versionsOpen) void loadVersions(id);
    } catch (error) {
      if (isPromptAuthError(error)) {
        setAuthBlocked(true);
        return;
      }
      const errors = extractPromptErrors(error);
      setValidationErrors(errors);
      // 校验错误统一由下方错误块展示，避免和状态行重复
      setStatus(errors.length > 0 ? null : { type: 'error', text: promptErrorMessage(error, t('settings.prompt.saveFailed')) });
    } finally {
      setBusy(null);
    }
  };

  const handleReset = async () => {
    if (!selected) return;
    const id = selected.id;
    setConfirmResetOpen(false);
    setBusy('reset');
    setStatus(null);
    setValidationErrors([]);
    try {
      await promptTemplatesApi.resetPrompt(id);
      setItems((prev) => prev.map((item) => (item.id === id ? { ...item, override_content: null } : item)));
      setDraftState({ id: null, content: '' });
      await syncItemDetail(id);
      notification.success({ message: t('settings.prompt.resetDone') });
      setStatus({ type: 'success', text: t('settings.prompt.resetDone') });
      if (versionsOpen) void loadVersions(id);
    } catch (error) {
      if (isPromptAuthError(error)) {
        setAuthBlocked(true);
        return;
      }
      notification.error({ message: promptErrorMessage(error, t('settings.prompt.resetFailed')) });
    } finally {
      setBusy(null);
    }
  };

  const handlePreview = async () => {
    if (!selected || busy) return;
    setBusy('preview');
    try {
      const result = await promptTemplatesApi.preview(selected.id, activeContent);
      setPreview(result);
      setPreviewOpen(true);
    } catch (error) {
      if (isPromptAuthError(error)) {
        setAuthBlocked(true);
        return;
      }
      notification.error({
        message: t('settings.prompt.previewFailed'),
        description: promptErrorMessage(error) || undefined,
      });
    } finally {
      setBusy(null);
    }
  };

  const handleRestoreVersion = async (versionId: number) => {
    if (!selected || busy) return;
    const id = selected.id;
    setBusy('restore');
    try {
      const result = await promptTemplatesApi.restoreVersion(id, versionId);
      // 版本恢复后覆盖内容回到快照值，清空本地草稿以重新读取条目
      setDraftState({ id: null, content: '' });
      await syncItemDetail(id);
      notification.success({ message: `${t('settings.prompt.versionRestored')} · v${result.version}` });
      setStatus({ type: 'success', text: t('settings.prompt.versionRestored') });
      void loadVersions(id);
    } catch (error) {
      if (isPromptAuthError(error)) {
        setVersionsOpen(false);
        setAuthBlocked(true);
        return;
      }
      notification.error({ message: promptErrorMessage(error, t('settings.prompt.versionRestoreFailed')) });
    } finally {
      setBusy(null);
    }
  };

  const closeFooter = (
    <Button type="button" size="sm" variant="settings-secondary" onClick={() => setPreviewOpen(false)}>
      {t('common.close')}
    </Button>
  );

  if (authBlocked) {
    return (
      <SettingsSectionCard title={t('settings.prompt.title')} description={t('settings.prompt.description')}>
        <p className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-2 text-labelToken text-amber-500">
          {t('settings.prompt.authRequired')}
        </p>
      </SettingsSectionCard>
    );
  }

  return (
    <SettingsSectionCard title={t('settings.prompt.title')} description={t('settings.prompt.description')}>
      <div className="flex flex-col gap-2">
        {/* ── 工具栏：检索 / 统计 / 重新加载 ── */}
        <div className="flex flex-wrap items-center gap-1.5">
          <input
            type="search"
            value={keyword}
            aria-label={t('settings.prompt.searchPlaceholder')}
            placeholder={t('settings.prompt.searchPlaceholder')}
            onChange={(event) => setKeyword(event.target.value)}
            className="min-w-[160px] flex-1 rounded-md border border-border/50 bg-background/40 px-2 py-1 text-labelToken text-foreground outline-none focus:border-primary/50"
          />
          <span className="font-mono text-caption text-muted-text">
            {t('settings.prompt.total', { count: listRows.length })}
          </span>
          <Button
            type="button"
            size="sm"
            variant="settings-secondary"
            disabled={catalogLoading || busy !== null}
            onClick={() => void loadCatalog()}
          >
            {t('settings.prompt.reload')}
          </Button>
        </div>

        {catalogLoading ? (
          <p className="py-6 text-center text-labelToken text-muted-text">{t('common.loading')}</p>
        ) : catalogError ? (
          <p className="py-6 text-center text-labelToken text-danger">{catalogError}</p>
        ) : (
          <div className="flex flex-col gap-2 lg:flex-row lg:items-start">
            {/* ── 左侧：按 group 分组的条目列表 ── */}
            <div className="flex max-h-96 w-full shrink-0 flex-col gap-1.5 overflow-y-auto rounded-lg border border-border/30 p-1.5 lg:w-64">
              {grouped.length === 0 ? (
                <p className="py-4 text-center text-labelToken text-muted-text">
                  {keyword.trim() ? t('settings.prompt.noResult') : t('settings.prompt.emptyCatalog')}
                </p>
              ) : grouped.map(([group, groupItems]) => (
                <div key={group} className="flex flex-col gap-0.5">
                  <span className="px-1 font-mono text-caption uppercase tracking-wider text-muted-text/70">
                    {groupLabel(group)}
                  </span>
                  {groupItems.map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      aria-pressed={item.id === selectedId}
                      onClick={() => selectItem(item)}
                      className={`flex flex-col gap-0.5 rounded-md px-1.5 py-1 text-left transition-colors ${
                        item.id === selectedId
                          ? 'bg-primary/10 ring-1 ring-primary/30'
                          : 'hover:bg-hover'
                      }`}
                    >
                      <span className="flex min-w-0 items-center gap-1">
                        <span className="shrink-0 rounded border border-border/45 px-1 text-microToken text-muted-text">
                          {kindLabel(item.kind)}
                        </span>
                        <span className="min-w-0 truncate text-labelToken text-foreground">{item.title}</span>
                      </span>
                      <span className="flex min-w-0 items-center gap-1">
                        {item.override_content ? (
                          <span className="shrink-0 rounded border border-amber-500/30 bg-amber-500/10 px-1 text-microToken text-amber-400">
                            {t('settings.prompt.overrideBadge')}
                          </span>
                        ) : null}
                        {item.freshness?.is_stale ? (
                          <span className="shrink-0 rounded border border-danger/30 bg-danger/10 px-1 text-microToken text-danger">
                            {t('settings.prompt.staleBadge')}
                          </span>
                        ) : null}
                        <span className="truncate font-mono text-microToken text-muted-text/70">{item.id}</span>
                      </span>
                    </button>
                  ))}
                </div>
              ))}
            </div>

            {/* ── 右侧：编辑器 ── */}
            <div className="flex min-w-0 flex-1 flex-col gap-1.5">
              {selected ? (
                <>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-xs font-semibold text-foreground">{selected.title}</span>
                    {isOverridden ? (
                      <span className="shrink-0 rounded border border-amber-500/30 bg-amber-500/10 px-1 text-microToken text-amber-400">
                        {t('settings.prompt.overrideBadge')}
                      </span>
                    ) : (
                      <span className="shrink-0 rounded border border-border/45 px-1 text-microToken text-muted-text">
                        {t('settings.prompt.defaultBadge')}
                      </span>
                    )}
                  </div>

                  {selected.description ? (
                    <p className="text-labelToken leading-5 text-muted-text">{selected.description}</p>
                  ) : null}

                  <span className="truncate font-mono text-caption text-muted-text/70">
                    {t('settings.prompt.sourcePath', { path: selected.source_path })}
                  </span>

                  {selected.freshness?.policy ? (
                    <p className={`text-caption leading-5 ${selected.freshness.is_stale ? 'text-danger' : 'text-muted-text/80'}`}>
                      {selected.freshness.is_stale
                        ? t('settings.prompt.staleNotice', {
                          latest: selected.freshness.latest_date ?? '',
                          days: selected.freshness.max_age_days ?? 0,
                        })
                        : t('settings.prompt.freshnessPolicy', {
                          days: selected.freshness.max_age_days ?? 0,
                        })}
                      {selected.freshness.expires_at && !selected.freshness.is_stale
                        ? ` · ${t('settings.prompt.freshnessExpires', { date: selected.freshness.expires_at })}`
                        : ''}
                    </p>
                  ) : null}

                  <div className="flex flex-wrap items-center gap-1">
                    <span className="text-caption text-muted-text">{t('settings.prompt.variables')}</span>
                    {(selected.variables ?? []).length > 0 ? (selected.variables ?? []).map((variable) => (
                      <code
                        key={variable}
                        className="rounded border border-border/45 bg-background/40 px-1 font-mono text-caption text-cyan"
                      >
                        {`{${variable}}`}
                      </code>
                    )) : (
                      <span className="text-caption text-muted-text/70">{t('settings.prompt.variablesEmpty')}</span>
                    )}
                  </div>

                  <textarea
                    value={activeContent}
                    aria-label={t('settings.prompt.editorAria', { title: selected.title })}
                    spellCheck={false}
                    onChange={(event) => setDraftState({ id: selected.id, content: event.target.value })}
                    className="min-h-[240px] w-full resize-y rounded-lg border border-border/45 bg-background/40 px-2 py-1.5 font-mono text-labelToken leading-5 text-foreground outline-none focus:border-primary/50"
                  />

                  {!isOverridden ? (
                    <p className="text-caption text-muted-text/70">{t('settings.prompt.defaultHint')}</p>
                  ) : null}

                  <div className="flex flex-wrap items-center justify-between gap-1.5">
                    <span className="font-mono text-caption text-muted-text/80">
                      {t('settings.prompt.charCount', { count: activeContent.length })}
                      {isDirty ? ` · ${t('settings.prompt.unsaved')}` : ''}
                    </span>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Button
                        type="button"
                        size="sm"
                        variant="settings-secondary"
                        disabled={busy !== null}
                        onClick={() => void handlePreview()}
                      >
                        {busy === 'preview' ? t('settings.prompt.previewing') : t('settings.prompt.preview')}
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="settings-secondary"
                        disabled={busy !== null}
                        onClick={openVersions}
                      >
                        {t('settings.prompt.versionHistory')}
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="danger-subtle"
                        disabled={!isOverridden || busy !== null}
                        onClick={() => setConfirmResetOpen(true)}
                      >
                        {t('settings.prompt.reset')}
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="settings-primary"
                        disabled={!isDirty || busy !== null}
                        onClick={() => void handleSave()}
                      >
                        {busy === 'save' ? t('settings.prompt.saving') : t('settings.prompt.save')}
                      </Button>
                    </div>
                  </div>

                  {status ? (
                    <p className={`text-labelToken ${status.type === 'success' ? 'text-emerald-500' : 'text-danger'}`}>
                      {status.text}
                    </p>
                  ) : null}

                  {validationErrors.length > 0 ? (
                    <div className="rounded-lg border border-danger/30 bg-danger/10 px-2 py-1.5 text-labelToken text-danger">
                      <p className="font-semibold">{t('settings.prompt.validationFailed')}</p>
                      <ul className="mt-0.5 list-inside list-disc">
                        {validationErrors.map((error) => <li key={error}>{error}</li>)}
                      </ul>
                    </div>
                  ) : null}
                </>
              ) : (
                <p className="py-6 text-center text-labelToken text-muted-text">{t('settings.prompt.emptyCatalog')}</p>
              )}
            </div>
          </div>
        )}
      </div>

      {/* ── 预览 ── */}
      <Modal
        open={previewOpen}
        title={t('settings.prompt.previewTitle')}
        onCancel={() => setPreviewOpen(false)}
        footer={closeFooter}
        size="large"
      >
        {preview ? (
          <div className="flex flex-col gap-2">
            {preview.errors.length > 0 ? (
              <div className="rounded-lg border border-danger/30 bg-danger/10 px-2 py-1.5 text-labelToken text-danger">
                <p className="font-semibold">{t('settings.prompt.previewErrors')}</p>
                <ul className="mt-0.5 list-inside list-disc">
                  {preview.errors.map((error) => <li key={error}>{error}</li>)}
                </ul>
              </div>
            ) : null}
            {preview.warnings.length > 0 ? (
              <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-2 py-1.5 text-labelToken text-amber-400">
                <p className="font-semibold">{t('settings.prompt.previewWarnings')}</p>
                <ul className="mt-0.5 list-inside list-disc">
                  {preview.warnings.map((warning) => <li key={warning}>{warning}</li>)}
                </ul>
              </div>
            ) : null}
            <pre className="max-h-[50vh] overflow-auto whitespace-pre-wrap break-words rounded-lg border border-border/30 bg-background/40 p-2 text-labelToken leading-5 text-foreground">
              {preview.rendered || t('settings.prompt.previewEmpty')}
            </pre>
          </div>
        ) : null}
      </Modal>

      {/* ── 版本历史 ── */}
      <Modal
        open={versionsOpen}
        title={t('settings.prompt.versionHistory')}
        onCancel={() => setVersionsOpen(false)}
        footer={(
          <Button type="button" size="sm" variant="settings-secondary" onClick={() => setVersionsOpen(false)}>
            {t('common.close')}
          </Button>
        )}
        size="large"
      >
        {versionsLoading ? (
          <p className="py-2 text-labelToken text-muted-text">{t('common.loading')}</p>
        ) : versionsError ? (
          <p className="py-2 text-labelToken text-danger">{versionsError}</p>
        ) : versions.length === 0 ? (
          <p className="py-2 text-labelToken text-muted-text">{t('settings.prompt.versionEmpty')}</p>
        ) : (
          <div className="flex flex-col gap-1">
            {versions.map((version) => (
              <div
                key={version.id}
                className="flex items-center justify-between gap-2 rounded border border-border/30 px-2 py-1"
              >
                <div className="flex min-w-0 flex-col">
                  <span className="truncate text-labelToken text-foreground">
                    #{version.id} · {actionLabel(version.action)}
                    {version.summary ? ` · ${version.summary}` : ''}
                    {typeof version.changed === 'number'
                      ? ` · ${t('settings.prompt.versionChangedCount', { count: version.changed })}`
                      : ''}
                  </span>
                  <span className="truncate font-mono text-caption text-muted-text/80">
                    {version.created_at} · {version.operator || t('settings.prompt.versionOperatorUnknown')}
                  </span>
                </div>
                <Button
                  type="button"
                  size="sm"
                  variant="settings-secondary"
                  disabled={busy !== null}
                  onClick={() => void handleRestoreVersion(version.id)}
                >
                  {t('settings.prompt.versionRestore')}
                </Button>
              </div>
            ))}
          </div>
        )}
      </Modal>

      {/* ── 恢复默认确认（复用主题化 Modal，替代 window.confirm） ── */}
      <Modal
        open={confirmResetOpen}
        title={t('settings.prompt.resetConfirmTitle')}
        onCancel={() => setConfirmResetOpen(false)}
        footer={(
          <>
            <Button type="button" size="sm" variant="settings-secondary" onClick={() => setConfirmResetOpen(false)}>
              {t('common.cancel')}
            </Button>
            <Button
              type="button"
              size="sm"
              variant="danger-subtle"
              disabled={busy !== null}
              onClick={() => void handleReset()}
            >
              {t('settings.prompt.reset')}
            </Button>
          </>
        )}
      >
        <p className="text-labelToken leading-5 text-muted-text">{t('settings.prompt.resetConfirmMessage')}</p>
      </Modal>
    </SettingsSectionCard>
  );
};
