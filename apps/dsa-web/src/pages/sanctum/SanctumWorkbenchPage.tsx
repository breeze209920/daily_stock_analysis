import type React from 'react';
import { useCallback, useEffect, useState } from 'react';
import {
  ArrowRightLeft,
  BookOpen,
  BookmarkPlus,
  Code2,
  Hash,
  NotebookPen,
  Plus,
  RefreshCw,
  Tag as TagIcon,
  Trash2,
  Wallet,
} from 'lucide-react';

import {
  sanctumWorkbenchApi,
  type HoldingItem,
  type StockNote,
  type WorkspaceItem,
} from '../../api/sanctum';
import {
  Badge,
  Button,
  EmptyState,
  Modal,
  PageHeader,
  SectionCard,
  Tag,
} from '../../components/common';
import { cn } from '../../utils/cn';
import { uiText } from '../../i18n/translate';

// --------------------------------------------------------------------------- #
// 常量                                                                          #
// --------------------------------------------------------------------------- #

const NOTE_CATEGORIES = ['研报摘要', '财报阅读', 'K线推演', '基本面要点', '交易复盘', '其它'];

type TabKey = 'workspace' | 'holdings' | 'notes';

const TABS: { key: TabKey; label: string; icon: React.ReactNode; desc: string }[] = [
  {
    key: 'workspace',
    label: '自选股池',
    icon: <BookmarkPlus className="h-4 w-4" aria-hidden="true" />,
    desc: '按分组管理观察仓、重点跟踪、行业板块；可一键同步系统 watchlist',
  },
  {
    key: 'holdings',
    label: '持仓索引',
    icon: <Wallet className="h-4 w-4" aria-hidden="true" />,
    desc: '持仓引用（合规：仅存个股+标签+笔记，不存成本/盈亏明文）',
  },
  {
    key: 'notes',
    label: '研报笔记',
    icon: <BookOpen className="h-4 w-4" aria-hidden="true" />,
    desc: '个股档案：粘贴财报摘要、K线推演、基本面要点',
  },
];

// --------------------------------------------------------------------------- #
// 工具函数                                                                      #
// --------------------------------------------------------------------------- #

function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return new Intl.DateTimeFormat('zh-CN', {
    month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit',
    hour12: false,
  }).format(d);
}

function parseTags(raw: string | null | undefined): string[] {
  if (!raw) return [];
  return raw.split(',').map((t) => t.trim()).filter(Boolean);
}

// =========================================================================== #
// 主页面                                                                        #
// =========================================================================== #

export const SanctumWorkbenchPage: React.FC = () => {
  const [activeTab, setActiveTab] = useState<TabKey>('workspace');
  const [loadError, setLoadError] = useState('');
  const [refreshing, setRefreshing] = useState(false);

  // --- Workspace state ---
  const [groups, setGroups] = useState<string[]>([]);
  const [activeGroup, setActiveGroup] = useState<string>('默认池');
  const [workspaceItems, setWorkspaceItems] = useState<WorkspaceItem[]>([]);
  const [workspaceLoading, setWorkspaceLoading] = useState(true);

  // --- Holdings state ---
  const [holdings, setHoldings] = useState<HoldingItem[]>([]);
  const [holdingsLoading, setHoldingsLoading] = useState(true);

  // --- Notes state ---
  const [notes, setNotes] = useState<StockNote[]>([]);
  const [selectedNoteId, setSelectedNoteId] = useState<number | null>(null);
  const [noteDraft, setNoteDraft] = useState({ title: '', content: '' });
  const [notesLoading, setNotesLoading] = useState(true);
  const [noteCategory, setNoteCategory] = useState('研报摘要');

  // --- Modals ---
  const [wsAddOpen, setWsAddOpen] = useState(false);
  const [noteFormOpen, setNoteFormOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState<{ type: string; label: string; action: () => void } | null>(null);
  const [syncing, setSyncing] = useState(false);

  // ================================================================= #
  // 数据加载                                                            #
  // ================================================================= #

  const loadWorkspace = useCallback(async (groupName?: string) => {
    try {
      setWorkspaceLoading(true);
      const [gs, items] = await Promise.all([
        sanctumWorkbenchApi.listGroups(),
        sanctumWorkbenchApi.listWorkspace({ group_name: groupName ?? activeGroup }),
      ]);
      setGroups(gs.length > 0 ? gs : ['默认池']);
      if (gs.length > 0 && !gs.includes(activeGroup)) {
        setActiveGroup(gs[0]);
      }
      setWorkspaceItems(items);
      setLoadError('');
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : '加载失败');
    } finally {
      setWorkspaceLoading(false);
    }
  }, [activeGroup]);

  const loadHoldings = useCallback(async () => {
    try {
      setHoldingsLoading(true);
      const items = await sanctumWorkbenchApi.listHoldings();
      setHoldings(items);
      setLoadError('');
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : '加载失败');
    } finally {
      setHoldingsLoading(false);
    }
  }, []);

  const loadNotes = useCallback(async () => {
    try {
      setNotesLoading(true);
      const items = await sanctumWorkbenchApi.listNotes({ limit: 100 });
      setNotes(items);
      if (items.length > 0 && !items.some((n) => n.id === selectedNoteId)) {
        setSelectedNoteId(items[0].id);
        setNoteDraft({ title: items[0].title, content: items[0].content });
      }
      setLoadError('');
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : '加载失败');
    } finally {
      setNotesLoading(false);
    }
  }, [selectedNoteId]);

  const reloadAll = useCallback(async () => {
    setRefreshing(true);
    try {
      await Promise.all([loadWorkspace(), loadHoldings(), loadNotes()]);
    } finally {
      setRefreshing(false);
    }
  }, [loadWorkspace, loadHoldings, loadNotes]);

  useEffect(() => {
    // 挂载时拉取远端数据：这里只触发一次网络 IO，不依赖渲染期状态推导，
    // 对 set-state-in-effect 做局部豁免；后续刷新都走按钮/操作回调。
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void reloadAll();
  }, [reloadAll]);

  // ================================================================= #
  // Workspace 操作                                                      #
  // ================================================================= #

  const submitAddWorkspace = useCallback(async (body: { code: string; name: string; tags: string; notes: string }) => {
    try {
      await sanctumWorkbenchApi.upsertWorkspace({
        group_name: activeGroup,
        code: body.code.toUpperCase(),
        name: body.name || undefined,
        tags: body.tags || undefined,
        notes: body.notes || undefined,
      });
      setWsAddOpen(false);
      await loadWorkspace();
    } catch (e) {
      alert(e instanceof Error ? e.message : '添加失败');
    }
  }, [activeGroup, loadWorkspace]);

  const handleRemoveWorkspace = useCallback(
    async (item: WorkspaceItem) => {
      setConfirmDelete({
        type: '自选',
        label: `${item.code} · ${item.name || ''}`,
        action: async () => {
          await sanctumWorkbenchApi.removeWorkspace(item.group_name, item.code);
          await loadWorkspace();
        },
      });
    },
    [loadWorkspace],
  );

  const handleSyncFromSystem = useCallback(async () => {
    setSyncing(true);
    try {
      const result = await sanctumWorkbenchApi.syncFromSystem('系统自选');
      // 自动切到系统自选分组
      if (result.count > 0) {
        setActiveGroup(result.group_name);
      }
      await loadWorkspace(result.group_name);
      alert(`已同步 ${result.count} 只股票到「${result.group_name}」`);
    } catch (e) {
      alert(e instanceof Error ? e.message : '同步失败');
    } finally {
      setSyncing(false);
    }
  }, [loadWorkspace]);

  // ================================================================= #
  // Holdings 操作                                                       #
  // ================================================================= #

  const handleRemoveHolding = useCallback(
    async (item: HoldingItem) => {
      setConfirmDelete({
        type: '持仓',
        label: `${item.code} · ${item.name || ''}`,
        action: async () => {
          await sanctumWorkbenchApi.removeHolding(item.code);
          await loadHoldings();
        },
      });
    },
    [loadHoldings],
  );

  // ================================================================= #
  // Notes 操作                                                          #
  // ================================================================= #

  const handleSelectNote = useCallback((note: StockNote) => {
    setSelectedNoteId(note.id);
    setNoteDraft({ title: note.title, content: note.content });
    setNoteCategory(note.category);
  }, []);

  const handleSaveNote = useCallback(async (body: { title: string; content: string; category: string; code?: string; name?: string }) => {
    if (!body.title.trim()) {
      alert('标题不能为空');
      return;
    }
    try {
      if (selectedNoteId) {
        await sanctumWorkbenchApi.updateNote(selectedNoteId, {
          title: body.title,
          content: body.content,
          category: body.category,
        });
      } else {
        const code = body.code?.trim().toUpperCase() || '';
        if (!code) {
          alert('新建笔记请填写股票代码');
          return;
        }
        const created = await sanctumWorkbenchApi.createNote({
          code,
          name: body.name || undefined,
          title: body.title,
          content: body.content,
          category: body.category,
        });
        setSelectedNoteId(created.id);
      }
      setNoteFormOpen(false);
      await loadNotes();
    } catch (e) {
      alert(e instanceof Error ? e.message : '保存失败');
    }
  }, [selectedNoteId, loadNotes]);

  const handleDeleteNote = useCallback(
    async (note: StockNote) => {
      setConfirmDelete({
        type: '笔记',
        label: `${note.code} · ${note.title}`,
        action: async () => {
          await sanctumWorkbenchApi.deleteNote(note.id);
          const remaining = notes.filter((n) => n.id !== note.id);
          setNotes(remaining);
          if (selectedNoteId === note.id) {
            setSelectedNoteId(remaining[0]?.id ?? null);
            setNoteDraft({ title: remaining[0]?.title ?? '', content: remaining[0]?.content ?? '' });
          }
        },
      });
    },
    [notes, selectedNoteId],
  );

  const confirmDeleteAction = useCallback(async () => {
    const action = confirmDelete?.action;
    setConfirmDelete(null);
    if (action) await action();
  }, [confirmDelete]);

  // ================================================================= #
  // 渲染                                                                #
  // ================================================================= #

  return (
    <>
      <PageHeader
        title={uiText('auto.pages.792')}
        description={uiText('auto.pages.793')}
        actions={
          <div className="flex items-center gap-2">
            <Button variant="secondary" size="sm" onClick={() => void handleSyncFromSystem()} disabled={syncing}>
              <ArrowRightLeft className={cn('mr-1.5 h-4 w-4', syncing && 'animate-spin')} aria-hidden="true" />
              从系统同步
            </Button>
            <Button variant="secondary" size="sm" onClick={() => void reloadAll()} disabled={refreshing}>
              <RefreshCw className={cn('mr-1.5 h-4 w-4', refreshing && 'animate-spin')} aria-hidden="true" />
              刷新
            </Button>
          </div>
        }
      />

      {loadError ? (
        <div className="mt-4 rounded-xl border border-amber-500/30 bg-amber-500/5 px-4 py-3 text-sm text-amber-700">
          {loadError}
        </div>
      ) : null}

      {/* Tabs */}
      <div className="mt-4 flex gap-1 rounded-xl border border-border/50 bg-muted/30 p-1">
        {TABS.map((tab) => (
          <button
            key={tab.key}
            type="button"
            onClick={() => setActiveTab(tab.key)}
            className={cn(
              'flex flex-1 items-center justify-center gap-1.5 rounded-lg px-3 py-2 text-xs font-medium transition-colors',
              activeTab === tab.key
                ? 'bg-card text-foreground shadow-sm'
                : 'text-muted-text hover:text-foreground',
            )}
          >
            {tab.icon}
            {tab.label}
          </button>
        ))}
      </div>

      {/* Tab description */}
      <p className="mt-2 text-[11px] text-muted-text">{TABS.find((t) => t.key === activeTab)?.desc}</p>

      {/* ================================================================ #
          Tab 1: 自选股池                                                  #
          ================================================================ */}

      {activeTab === 'workspace' ? (
        <div className="mt-3 grid gap-3 lg:grid-cols-[200px_minmax(0,1fr)]">
          {/* 左侧分组 */}
          <SectionCard title={uiText('auto.components.2096')} className="min-h-[360px]">
            <button
              type="button"
              onClick={() => setWsAddOpen(true)}
              className="mb-2 flex w-full items-center justify-center gap-1 rounded-lg border border-dashed border-border/60 py-1.5 text-[11px] text-muted-text hover:border-primary/40 hover:text-primary"
            >
              <Plus className="h-3 w-3" aria-hidden="true" />
              {uiText('auto.pages.794')}
            </button>
            <div className="space-y-1">
              {groups.map((g) => (
                <button
                  key={g}
                  type="button"
                  onClick={() => setActiveGroup(g)}
                  className={cn(
                    'w-full rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors',
                    g === activeGroup
                      ? 'bg-primary/15 text-primary font-medium'
                      : 'text-muted-text hover:bg-hover',
                  )}
                >
                  {g}
                </button>
              ))}
            </div>
          </SectionCard>

          {/* 右侧条目 */}
          <SectionCard title={`${activeGroup} · 自选股 (${workspaceItems.length})`} className="min-h-[360px]">
            {workspaceLoading ? (
              <div className="py-10 text-center text-xs text-muted-text">{uiText('auto.components.333')}</div>
            ) : workspaceItems.length > 0 ? (
              <div className="flex flex-col gap-2">
                {workspaceItems.map((item) => (
                  <div
                    key={item.id}
                    className="flex flex-wrap items-center gap-x-3 gap-y-1.5 rounded-xl border border-border/50 bg-background/40 px-3 py-2 text-xs"
                  >
                    <span className="font-mono font-semibold text-foreground">{item.code}</span>
                    {item.name ? <span className="text-secondary-text">{item.name}</span> : null}
                    {parseTags(item.tags).length > 0 ? (
                      <div className="flex flex-wrap gap-1">
                        {parseTags(item.tags).map((t) => (
                          <Tag key={t} color="default" className="text-[10px]">#{t}</Tag>
                        ))}
                      </div>
                    ) : null}
                    {item.notes ? (
                      <span className="max-w-[260px] truncate text-muted-text">{item.notes}</span>
                    ) : null}
                    {item.source ? (
                      <Badge variant="secondary" className="text-[10px]">{item.source}</Badge>
                    ) : null}
                    <span className="ml-auto text-[10px] text-muted-text">{formatDateTime(item.updated_at)}</span>
                    <button
                      type="button"
                      onClick={() => handleRemoveWorkspace(item)}
                      className="rounded-lg p-1 text-muted-text transition-colors hover:bg-red-500/10 hover:text-red-500"
                      aria-label={uiText('auto.components.1284')}
                    >
                      <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  </div>
                ))}
              </div>
            ) : (
              <EmptyState
                icon={<BookmarkPlus className="h-6 w-6" aria-hidden="true" />}
                title={`「${activeGroup}」暂无股票`}
                description={uiText('auto.pages.795')}
              />
            )}
          </SectionCard>
        </div>
      ) : null}

      {/* ================================================================ #
          Tab 2: 持仓索引                                                  #
          ================================================================ */}

      {activeTab === 'holdings' ? (
        <SectionCard
          title={`我的持仓引用 (${holdings.length})`}
          className="mt-3"
          actions={
            <Button variant="primary" size="xs" onClick={() => alert('持仓编辑请通过「从系统同步」或后端 API')}>
              <Plus className="mr-1 h-3 w-3" aria-hidden="true" />
              新增持仓
            </Button>
          }
        >
          <div className="mb-3 rounded-lg border border-amber-500/20 bg-amber-500/5 px-3 py-2 text-[11px] leading-relaxed text-amber-700">
            {uiText('auto.pages.796')}
          </div>

          {holdingsLoading ? (
            <div className="py-10 text-center text-xs text-muted-text">{uiText('auto.components.333')}</div>
          ) : holdings.length > 0 ? (
            <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {holdings.map((h) => (
                <div
                  key={h.id}
                  className="flex items-start justify-between gap-2 rounded-xl border border-border/50 bg-background/40 px-3 py-2.5"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5 text-xs">
                      <span className="font-mono font-semibold text-foreground">{h.code}</span>
                      {h.market ? <Badge variant="secondary" className="text-[10px]">{h.market}</Badge> : null}
                    </div>
                    {h.name ? <div className="mt-0.5 text-secondary-text">{h.name}</div> : null}
                    {parseTags(h.tags).length > 0 ? (
                      <div className="mt-1 flex flex-wrap gap-1">
                        {parseTags(h.tags).map((t) => (
                          <Tag key={t} color="default" className="text-[10px]">#{t}</Tag>
                        ))}
                      </div>
                    ) : null}
                    {h.notes ? (
                      <div className="mt-1 max-w-[220px] truncate text-[11px] text-muted-text">{h.notes}</div>
                    ) : null}
                  </div>
                  <button
                    type="button"
                    onClick={() => handleRemoveHolding(h)}
                    className="shrink-0 rounded-lg p-1 text-muted-text transition-colors hover:bg-red-500/10 hover:text-red-500"
                    aria-label={uiText('auto.pages.797')}
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </div>
              ))}
            </div>
          ) : (
            <EmptyState
              icon={<Wallet className="h-6 w-6" aria-hidden="true" />}
              title={uiText('auto.pages.798')}
              description={uiText('auto.pages.799')}
            />
          )}
        </SectionCard>
      ) : null}

      {/* ================================================================ #
          Tab 3: 研报笔记                                                  #
          ================================================================ */}

      {activeTab === 'notes' ? (
        <div className="mt-3 grid gap-3 lg:grid-cols-[280px_minmax(0,1fr)]">
          {/* 左列表 */}
          <SectionCard title={`笔记 (${notes.length})`} className="min-h-[360px]">
            <Button variant="primary" size="xs" className="mb-2 w-full" onClick={() => {
              setSelectedNoteId(null);
              setNoteDraft({ title: '', content: '' });
              setNoteCategory('研报摘要');
              setNoteFormOpen(true);
            }}>
              <Plus className="mr-1 h-3 w-3" aria-hidden="true" />
              {uiText('auto.pages.800')}
            </Button>
            <div className="space-y-1">
              {notesLoading ? (
                <div className="py-6 text-center text-[11px] text-muted-text">{uiText('auto.components.333')}</div>
              ) : notes.length > 0 ? (
                notes.map((n) => (
                  <button
                    key={n.id}
                    type="button"
                    onClick={() => handleSelectNote(n)}
                    className={cn(
                      'w-full rounded-lg border px-2.5 py-2 text-left text-xs transition-colors',
                      n.id === selectedNoteId
                        ? 'border-primary/50 bg-hover'
                        : 'border-transparent hover:bg-hover',
                    )}
                  >
                    <div className="flex items-center gap-1">
                      <span className="font-mono text-[10px] text-primary">{n.code}</span>
                      <span className="min-w-0 flex-1 truncate font-medium text-foreground">
                        {n.title}
                      </span>
                    </div>
                    <div className="mt-0.5 truncate text-[10px] text-muted-text">
                      {n.content.slice(0, 40) || uiText('auto.pages.801')}
                    </div>
                    <div className="mt-0.5 flex items-center justify-between">
                      <Tag color="blue" className="text-[9px]">{n.category}</Tag>
                      <span className="text-[10px] text-muted-text">{formatDateTime(n.updated_at)}</span>
                    </div>
                  </button>
                ))
              ) : (
                <div className="py-6 text-center text-[11px] text-muted-text">{uiText('auto.pages.802')}</div>
              )}
            </div>
          </SectionCard>

          {/* 右编辑器 */}
          <SectionCard
            title={selectedNoteId ? uiText('auto.pages.803') : uiText('auto.pages.804')}
            className="min-h-[360px]"
            actions={
              selectedNoteId ? (
                <Button variant="danger" size="xs" onClick={() => {
                  const n = notes.find((x) => x.id === selectedNoteId);
                  if (n) handleDeleteNote(n);
                }}>
                  <Trash2 className="mr-1 h-3 w-3" aria-hidden="true" />
                  删除
                </Button>
              ) : null
            }
          >
            {selectedNoteId ? (
              <div className="space-y-3">
                <div className="flex gap-2">
                  <span className="rounded-md bg-primary/10 px-2 py-0.5 font-mono text-xs text-primary">
                    {notes.find((n) => n.id === selectedNoteId)?.code}
                  </span>
                  <Tag color="blue">{notes.find((n) => n.id === selectedNoteId)?.category}</Tag>
                </div>
                <input
                  value={noteDraft.title}
                  onChange={(e) => setNoteDraft({ ...noteDraft, title: e.target.value })}
                  placeholder={uiText('auto.pages.805')}
                  className="w-full border-b border-border/60 bg-transparent pb-2 text-base font-semibold text-foreground focus:border-primary/50 focus:outline-none"
                />
                <textarea
                  value={noteDraft.content}
                  onChange={(e) => setNoteDraft({ ...noteDraft, content: e.target.value })}
                  placeholder={uiText('auto.pages.806')}
                  className="min-h-[220px] w-full rounded-lg border border-border/50 bg-background/50 p-3 text-sm leading-relaxed text-foreground placeholder:text-muted-text focus:border-primary/50 focus:outline-none"
                />
                <div className="flex justify-end gap-2">
                  <Button variant="secondary" size="sm" onClick={() => {
                    const n = notes.find((x) => x.id === selectedNoteId);
                    if (n) handleSelectNote(n);
                  }}>
                    {uiText('auto.pages.807')}
                  </Button>
                  <Button variant="primary" size="sm" onClick={() => handleSaveNote({
                    ...noteDraft,
                    category: notes.find((x) => x.id === selectedNoteId)?.category ?? '研报摘要',
                  })}>
                    {uiText('auto.components.1862')}
                  </Button>
                </div>
              </div>
            ) : (
              <EmptyState
                icon={<NotebookPen className="h-6 w-6" aria-hidden="true" />}
                title={uiText('auto.pages.804')}
                description={uiText('auto.pages.808')}
                action={
                  <Button variant="primary" size="sm" onClick={() => {
                    setSelectedNoteId(null);
                    setNoteDraft({ title: '', content: '' });
                    setNoteFormOpen(true);
                  }}>
                    <Plus className="mr-1 h-3 w-3" aria-hidden="true" />
                    新建笔记
                  </Button>
                }
              />
            )}
          </SectionCard>
        </div>
      ) : null}

      {/* ================================================================ #
          Modal: 添加自选股                                                #
          ================================================================ */}

      {wsAddOpen ? <AddWorkspaceModal
        groupName={activeGroup}
        onCancel={() => setWsAddOpen(false)}
        onSubmit={submitAddWorkspace}
      /> : null}

      {/* ================================================================ #
          Modal: 新建笔记                                                  #
          ================================================================ */}

      {noteFormOpen ? <NewNoteModal
        onCancel={() => setNoteFormOpen(false)}
        initial={selectedNoteId ? {
          code: notes.find((n) => n.id === selectedNoteId)?.code ?? '',
          name: notes.find((n) => n.id === selectedNoteId)?.name ?? '',
          title: noteDraft.title,
          content: noteDraft.content,
          category: noteCategory,
        } : { code: '', name: '', title: '', content: '', category: noteCategory }}
        onSubmit={handleSaveNote}
      /> : null}

      {/* ================================================================ #
          Confirm Dialog                                                  #
          ================================================================ */}

      {confirmDelete ? (
        <Modal
          open
          title={`确认删除${confirmDelete.type}？`}
          width={360}
          onOk={confirmDeleteAction}
          onCancel={() => setConfirmDelete(null)}
          okText="确认删除"
          cancelText={uiText('auto.pages.789')}
        >
          <p className="py-2 text-sm text-muted-text">
            {uiText('auto.pages.809')} <span className="text-foreground">{confirmDelete.label}</span>{uiText('auto.pages.810')}
          </p>
        </Modal>
      ) : null}
    </>
  );
};

export default SanctumWorkbenchPage;

// =========================================================================== #
// 子组件：添加自选股 Modal                                                      #
// =========================================================================== #

interface AddWorkspaceModalProps {
  groupName: string;
  onCancel: () => void;
  onSubmit: (body: { code: string; name: string; tags: string; notes: string }) => Promise<void>;
}

const AddWorkspaceModal: React.FC<AddWorkspaceModalProps> = ({ groupName, onCancel, onSubmit }) => {
  const [code, setCode] = useState('');
  const [name, setName] = useState('');
  const [tags, setTags] = useState('');
  const [notes, setNotes] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const submit = useCallback(async () => {
    if (!code.trim()) return;
    setSubmitting(true);
    try {
      await onSubmit({ code: code.trim(), name: name.trim(), tags: tags.trim(), notes: notes.trim() });
    } finally {
      setSubmitting(false);
    }
  }, [code, name, tags, notes, onSubmit]);

  return (
    <Modal
      open
      title={`添加自选股 · ${groupName}`}
      width={420}
      onOk={submit}
      onCancel={onCancel}
      confirmLoading={submitting}
      okText="添加"
      cancelText={uiText('auto.components.295')}
    >
      <div className="space-y-3 py-1">
        <label className="block text-xs">
          <span className="mb-1 flex items-center gap-1 font-medium text-muted-text">
            <Code2 className="h-3 w-3" /> {uiText('auto.components.1225')} <span className="text-red-500">*</span>
          </span>
          <input
            value={code}
            onChange={(e) => setCode(e.target.value)}
            placeholder="600519 / AAPL / 00700"
            className="w-full rounded-lg border border-border/60 bg-background px-3 py-2 font-mono text-sm text-foreground focus:border-primary/50 focus:outline-none"
            autoFocus
          />
        </label>
        <label className="block text-xs">
          <span className="mb-1 block font-medium text-muted-text">{uiText('auto.pages.811')}</span>
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder={uiText('auto.pages.812')}
            className="w-full rounded-lg border border-border/60 bg-background px-3 py-2 text-sm text-foreground focus:border-primary/50 focus:outline-none"
          />
        </label>
        <label className="block text-xs">
          <span className="mb-1 flex items-center gap-1 font-medium text-muted-text">
            <TagIcon className="h-3 w-3" /> {uiText('auto.pages.813')}
          </span>
          <input
            value={tags}
            onChange={(e) => setTags(e.target.value)}
            placeholder={uiText('auto.pages.814')}
            className="w-full rounded-lg border border-border/60 bg-background px-3 py-2 text-sm text-foreground focus:border-primary/50 focus:outline-none"
          />
        </label>
        <label className="block text-xs">
          <span className="mb-1 block font-medium text-muted-text">{uiText('auto.pages.815')}</span>
          <textarea
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder={uiText('auto.pages.816')}
            rows={2}
            className="w-full rounded-lg border border-border/60 bg-background p-2 text-sm text-foreground focus:border-primary/50 focus:outline-none"
          />
        </label>
      </div>
    </Modal>
  );
};

// =========================================================================== #
// 子组件：新建笔记 Modal                                                        #
// =========================================================================== #

interface NewNoteModalProps {
  initial: { code: string; name: string; title: string; content: string; category: string };
  onCancel: () => void;
  onSubmit: (body: { code: string; name?: string; title: string; content: string; category: string }) => Promise<void>;
}

const NewNoteModal: React.FC<NewNoteModalProps> = ({ initial, onCancel, onSubmit }) => {
  const [code, setCode] = useState(initial.code);
  const [name, setName] = useState(initial.name);
  const [title, setTitle] = useState(initial.title);
  const [content, setContent] = useState(initial.content);
  const [category, setCategory] = useState(initial.category);
  const [submitting, setSubmitting] = useState(false);

  const submit = useCallback(async () => {
    if (!code.trim() || !title.trim()) return;
    setSubmitting(true);
    try {
      await onSubmit({
        code: code.trim().toUpperCase(),
        name: name.trim() || undefined,
        title: title.trim(),
        content: content.trim(),
        category,
      });
    } finally {
      setSubmitting(false);
    }
  }, [code, name, title, content, category, onSubmit]);

  return (
    <Modal
      open
      title={initial.code ? uiText('auto.pages.803') : uiText('auto.pages.800')}
      width={520}
      onOk={submit}
      onCancel={onCancel}
      confirmLoading={submitting}
      okText="保存"
      cancelText={uiText('auto.components.295')}
    >
      <div className="space-y-3 py-1">
        <div className="grid gap-3 sm:grid-cols-3">
          <label className="block text-xs">
            <span className="mb-1 flex items-center gap-1 font-medium text-muted-text">
              <Code2 className="h-3 w-3" /> {uiText('auto.components.1845')} <span className="text-red-500">*</span>
            </span>
            <input
              value={code}
              onChange={(e) => setCode(e.target.value)}
              disabled={!!initial.code}
              className={cn(
                'w-full rounded-lg border border-border/60 bg-background px-3 py-2 font-mono text-sm text-foreground focus:border-primary/50 focus:outline-none',
                initial.code && 'opacity-60',
              )}
              autoFocus
            />
          </label>
          <label className="block text-xs">
            <span className="mb-1 flex items-center gap-1 font-medium text-muted-text">
              <Hash className="h-3 w-3" /> {uiText('auto.pages.817')}
            </span>
            <select
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              className="w-full rounded-lg border border-border/60 bg-background px-3 py-2 text-sm text-foreground focus:border-primary/50 focus:outline-none"
            >
              {NOTE_CATEGORIES.map((c) => (
                <option key={c} value={c}>{c}</option>
              ))}
            </select>
          </label>
          <label className="block text-xs">
            <span className="mb-1 block font-medium text-muted-text">{uiText('auto.pages.811')}</span>
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="w-full rounded-lg border border-border/60 bg-background px-3 py-2 text-sm text-foreground focus:border-primary/50 focus:outline-none"
            />
          </label>
        </div>
        <label className="block text-xs">
          <span className="mb-1 block font-medium text-muted-text">{uiText('auto.pages.818')} <span className="text-red-500">*</span></span>
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder={uiText('auto.pages.819')}
            className="w-full rounded-lg border border-border/60 bg-background px-3 py-2 text-sm text-foreground focus:border-primary/50 focus:outline-none"
          />
        </label>
        <label className="block text-xs">
          <span className="mb-1 block font-medium text-muted-text">{uiText('auto.pages.820')}</span>
          <textarea
            value={content}
            onChange={(e) => setContent(e.target.value)}
            placeholder={uiText('auto.pages.821')}
            rows={6}
            className="w-full rounded-lg border border-border/60 bg-background p-2 text-sm leading-relaxed text-foreground focus:border-primary/50 focus:outline-none"
          />
        </label>
      </div>
    </Modal>
  );
};
