import type React from 'react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { NotepadText, Pin, PinOff, Plus, Search, Trash2 } from 'lucide-react';
import { notepadApi, type NoteItem } from '../api/notepad';
import { AppPage, Button, ConfirmDialog, EmptyState, PageHeader } from '../components/common';
import { useUiLanguage } from '../contexts/UiLanguageContext';
import type { UiLanguage } from '../i18n/uiText';
import { cn } from '../utils/cn';

/** 停在键盘上的停顿有多久才落库；切换笔记 / 离开页面会立即冲刷，不会丢字。 */
const AUTOSAVE_DELAY_MS = 700;

type SaveStatus = 'idle' | 'dirty' | 'saving' | 'saved' | 'error';

const sortNotes = (notes: NoteItem[]): NoteItem[] =>
  [...notes].sort((a, b) => {
    if (a.pinned !== b.pinned) return a.pinned ? -1 : 1;
    return (b.updated_at || '').localeCompare(a.updated_at || '');
  });

const formatUpdatedAt = (iso: string | null, language: UiLanguage): string => {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return new Intl.DateTimeFormat(language === 'en' ? 'en-US' : 'zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(date);
};

/**
 * 记事本：左边列表 + 右边编辑器，边写边存。
 *
 * 与「资讯速记」分工不同——速记负责把网页 / 截图抓进来，记事本只负责写：
 * 纯文字、随账号走、跨设备同步，入口在侧边栏。
 */
export const NotepadPage: React.FC = () => {
  const { t, language } = useUiLanguage();

  const [notes, setNotes] = useState<NoteItem[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [draft, setDraft] = useState({ title: '', content: '' });
  const [keyword, setKeyword] = useState('');
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [saveStatus, setSaveStatus] = useState<SaveStatus>('idle');
  const [pendingDelete, setPendingDelete] = useState<NoteItem | null>(null);

  const selectedIdRef = useRef<number | null>(null);
  const saveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pendingRef = useRef<{ id: number; title: string; content: string } | null>(null);

  const selected = useMemo(
    () => notes.find((note) => note.id === selectedId) ?? null,
    [notes, selectedId],
  );

  const filtered = useMemo(() => {
    const needle = keyword.trim().toLowerCase();
    if (!needle) return notes;
    return notes.filter(
      (note) =>
        (note.title || '').toLowerCase().includes(needle)
        || (note.content || '').toLowerCase().includes(needle),
    );
  }, [notes, keyword]);

  /** 把挂起的编辑立刻写回服务器（切换笔记 / 删除 / 离开页面时调用）。 */
  const flushSave = useCallback(async () => {
    if (saveTimerRef.current) {
      clearTimeout(saveTimerRef.current);
      saveTimerRef.current = null;
    }
    const pending = pendingRef.current;
    pendingRef.current = null;
    if (!pending) return;

    setSaveStatus('saving');
    try {
      const saved = await notepadApi.update(pending.id, {
        title: pending.title,
        content: pending.content,
      });
      setNotes((prev) =>
        sortNotes(prev.map((note) => (note.id === saved.id ? saved : note))),
      );
      setSaveStatus('saved');
    } catch {
      setSaveStatus('error');
    }
  }, []);

  const applyNote = useCallback((note: NoteItem) => {
    selectedIdRef.current = note.id;
    setSelectedId(note.id);
    setDraft({ title: note.title, content: note.content });
    setSaveStatus('idle');
  }, []);

  useEffect(() => {
    let active = true;
    notepadApi
      .list()
      .then((items) => {
        if (!active) return;
        const sorted = sortNotes(items);
        setNotes(sorted);
        setLoadError('');
        if (sorted.length > 0) {
          applyNote(sorted[0]);
        }
      })
      .catch(() => {
        if (active) setLoadError(t('notepad.loadFailed'));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [applyNote, t]);

  // 离开页面时把还没落库的编辑补上，避免「写完就走」丢字。
  useEffect(
    () => () => {
      void flushSave();
    },
    [flushSave],
  );

  const queueSave = useCallback(
    (id: number, title: string, content: string) => {
      pendingRef.current = { id, title, content };
      setSaveStatus('dirty');
      if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
      saveTimerRef.current = setTimeout(() => {
        void flushSave();
      }, AUTOSAVE_DELAY_MS);
    },
    [flushSave],
  );

  const editDraft = useCallback(
    (patch: Partial<{ title: string; content: string }>) => {
      const id = selectedIdRef.current;
      if (id === null) return;
      const next = { ...draft, ...patch };
      setDraft(next);
      setNotes((prev) =>
        prev.map((note) => (note.id === id ? { ...note, ...next } : note)),
      );
      queueSave(id, next.title, next.content);
    },
    [draft, queueSave],
  );

  const selectNote = useCallback(
    (note: NoteItem) => {
      if (note.id === selectedIdRef.current) return;
      void flushSave();
      applyNote(note);
    },
    [applyNote, flushSave],
  );

  const createNote = useCallback(async () => {
    await flushSave();
    try {
      const created = await notepadApi.create({});
      setNotes((prev) => sortNotes([created, ...prev]));
      applyNote(created);
      setKeyword('');
    } catch {
      setLoadError(t('notepad.saveFailed'));
    }
  }, [applyNote, flushSave, t]);

  const togglePin = useCallback(async (note: NoteItem) => {
    try {
      const saved = await notepadApi.update(note.id, { pinned: !note.pinned });
      setNotes((prev) => sortNotes(prev.map((item) => (item.id === saved.id ? saved : item))));
    } catch {
      setSaveStatus('error');
    }
  }, []);

  const confirmDelete = useCallback(async () => {
    const target = pendingDelete;
    setPendingDelete(null);
    if (!target) return;
    if (pendingRef.current?.id === target.id) {
      pendingRef.current = null;
    }
    try {
      await notepadApi.remove(target.id);
      const remaining = sortNotes(notes.filter((note) => note.id !== target.id));
      setNotes(remaining);
      if (selectedIdRef.current === target.id) {
        if (remaining.length > 0) {
          applyNote(remaining[0]);
        } else {
          selectedIdRef.current = null;
          setSelectedId(null);
          setDraft({ title: '', content: '' });
          setSaveStatus('idle');
        }
      }
    } catch {
      setLoadError(t('notepad.saveFailed'));
    }
  }, [applyNote, notes, pendingDelete, t]);

  const saveLabel =
    saveStatus === 'saving'
      ? t('notepad.saving')
      : saveStatus === 'dirty'
        ? t('notepad.dirty')
        : saveStatus === 'error'
          ? t('notepad.saveFailed')
          : saveStatus === 'saved'
            ? t('notepad.saved')
            : '';

  return (
    <AppPage>
      <PageHeader
        title={t('notepad.title')}
        description={t('notepad.description')}
        actions={
          <Button variant="secondary" size="sm" onClick={() => void createNote()} data-testid="notepad-new">
            <Plus className="mr-1.5 h-4 w-4" aria-hidden="true" />
            {t('notepad.new')}
          </Button>
        }
      />

      <div className="mt-4 grid gap-3 lg:grid-cols-[minmax(240px,320px)_minmax(0,1fr)]">
        <section
          aria-label={t('notepad.listLabel')}
          className="flex min-h-[420px] flex-col rounded-2xl border border-border/60 bg-card/60 p-3"
        >
          <label className="relative block">
            <Search
              className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-text"
              aria-hidden="true"
            />
            <input
              value={keyword}
              onChange={(event) => setKeyword(event.target.value)}
              placeholder={t('notepad.searchPlaceholder')}
              aria-label={t('notepad.searchPlaceholder')}
              className="w-full rounded-lg border border-border/60 bg-background/60 py-1.5 pl-8 pr-2 text-xs text-foreground placeholder:text-muted-text focus:border-primary/50 focus:outline-none"
            />
          </label>
          <p className="mt-2 px-1 text-[10px] text-muted-text">
            {t('notepad.count', { count: filtered.length })}
          </p>

          <div className="mt-1.5 min-h-0 flex-1 space-y-1 overflow-y-auto" data-testid="notepad-list">
            {filtered.map((note) => (
              <button
                key={note.id}
                type="button"
                onClick={() => selectNote(note)}
                aria-current={note.id === selectedId ? 'true' : undefined}
                className={cn(
                  'w-full rounded-lg border px-2.5 py-2 text-left transition-colors',
                  note.id === selectedId
                    ? 'border-primary/50 bg-hover'
                    : 'border-transparent hover:bg-hover',
                )}
              >
                <span className="flex items-center gap-1.5">
                  {note.pinned ? (
                    <Pin className="h-3 w-3 shrink-0 text-primary" aria-hidden="true" />
                  ) : null}
                  <span className="min-w-0 flex-1 truncate text-xs font-medium text-foreground">
                    {note.title || t('notepad.untitled')}
                  </span>
                </span>
                <span className="mt-1 block truncate text-[10px] text-muted-text">
                  {(note.content || '').replace(/\s+/g, ' ').slice(0, 60) || t('notepad.blankNote')}
                </span>
                <span className="mt-0.5 block text-[10px] text-muted-text">
                  {formatUpdatedAt(note.updated_at, language)}
                </span>
              </button>
            ))}

            {!loading && filtered.length === 0 ? (
              <p className="px-1 py-6 text-center text-[11px] text-muted-text">
                {loadError || (keyword.trim() ? t('notepad.searchEmpty') : t('notepad.listEmpty'))}
              </p>
            ) : null}
            {loading ? (
              <p className="px-1 py-6 text-center text-[11px] text-muted-text">{t('common.loading')}</p>
            ) : null}
          </div>
        </section>

        <section className="flex min-h-[420px] flex-col rounded-2xl border border-border/60 bg-card/60 p-4">
          {selected ? (
            <>
              <input
                value={draft.title}
                onChange={(event) => editDraft({ title: event.target.value })}
                placeholder={t('notepad.titlePlaceholder')}
                aria-label={t('notepad.titlePlaceholder')}
                className="w-full border-b border-border/60 bg-transparent pb-2 text-lg font-semibold text-foreground placeholder:text-muted-text focus:border-primary/50 focus:outline-none"
              />
              <div className="mt-2 flex flex-wrap items-center gap-2 text-[10px] text-muted-text">
                <span>{formatUpdatedAt(selected.updated_at, language)}</span>
                <span aria-live="polite" data-testid="notepad-save-status">
                  {saveLabel}
                </span>
                <span className="ml-auto flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() => void togglePin(selected)}
                    aria-label={selected.pinned ? t('notepad.unpin') : t('notepad.pin')}
                    aria-pressed={selected.pinned}
                    className="rounded-lg p-1.5 text-muted-text transition-colors hover:bg-hover hover:text-foreground"
                  >
                    {selected.pinned ? (
                      <PinOff className="h-3.5 w-3.5" aria-hidden="true" />
                    ) : (
                      <Pin className="h-3.5 w-3.5" aria-hidden="true" />
                    )}
                  </button>
                  <button
                    type="button"
                    onClick={() => setPendingDelete(selected)}
                    aria-label={t('notepad.delete')}
                    className="rounded-lg p-1.5 text-muted-text transition-colors hover:bg-hover hover:text-danger"
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </span>
              </div>
              <textarea
                value={draft.content}
                onChange={(event) => editDraft({ content: event.target.value })}
                placeholder={t('notepad.contentPlaceholder')}
                aria-label={t('notepad.contentPlaceholder')}
                className="mt-3 min-h-[280px] flex-1 resize-none rounded-lg border border-border/50 bg-background/50 p-3 text-sm leading-relaxed text-foreground placeholder:text-muted-text focus:border-primary/50 focus:outline-none"
              />
            </>
          ) : (
            <div className="flex flex-1 items-center justify-center">
              <EmptyState
                icon={<NotepadText className="h-8 w-8" aria-hidden="true" />}
                title={t('notepad.emptyTitle')}
                description={t('notepad.emptyDescription')}
                action={
                  <Button variant="secondary" size="sm" onClick={() => void createNote()}>
                    {t('notepad.new')}
                  </Button>
                }
              />
            </div>
          )}
        </section>
      </div>

      <ConfirmDialog
        isOpen={pendingDelete !== null}
        title={t('notepad.deleteConfirmTitle')}
        message={t('notepad.deleteConfirmMessage')}
        confirmText={t('notepad.delete')}
        cancelText={t('common.cancel')}
        isDanger
        onConfirm={() => void confirmDelete()}
        onCancel={() => setPendingDelete(null)}
      />
    </AppPage>
  );
};

export default NotepadPage;
