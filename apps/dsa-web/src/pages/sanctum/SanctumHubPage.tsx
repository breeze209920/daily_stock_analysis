import type React from 'react';
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertCircle,
  Bell,
  MessageCircle,
  MessageSquare,
  Radio,
  Send,
  ShieldCheck,
  Sparkles,
  User,
  UserX,
  Users,
} from 'lucide-react';

import {
  sanctumHubApi,
  type ChatMessage,
  type Conversation,
  type OnlineUser,
} from '../../api/sanctum';
import {
  Button,
  EmptyState,
  PageHeader,
  Tag,
} from '../../components/common';
import { cn } from '../../utils/cn';
import { uiText } from '../../i18n/translate';

// --------------------------------------------------------------------------- #
// 常量                                                                          #
// --------------------------------------------------------------------------- #

const ZONE_LABELS: Record<string, string> = {
  zen: '禅静区',
  study: '自习区',
  booth: '研讨舱',
  lounge: '服务区',
  online: '线上',
  sanctum: '禅修',
};

const HEARTBEAT_INTERVAL_MS = 30_000; // 30s 一次

type LeftTab = 'presence' | 'conversations';

// --------------------------------------------------------------------------- #
// 工具函数                                                                      #
// --------------------------------------------------------------------------- #

function formatTime(iso: string | null | undefined): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const pad = (n: number) => n.toString().padStart(2, '0');
  return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function relTime(iso: string | null | undefined): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const diff = (Date.now() - d.getTime()) / 1000;
  if (diff < 60) return '刚刚';
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
  return `${Math.floor(diff / 86400)} 天前`;
}

// =========================================================================== #
// 主页面                                                                        #
// =========================================================================== #

export const SanctumHubPage: React.FC = () => {
  // 顶部状态
  const [allowContact, setAllowContact] = useState(true);
  const [allowContactLoading, setAllowContactLoading] = useState(false);
  const [presenceError, setPresenceError] = useState('');

  // 左侧 Tab
  const [leftTab, setLeftTab] = useState<LeftTab>('presence');
  const [zoneFilter, setZoneFilter] = useState<string | null>(null);

  // Presence
  const [onlineUsers, setOnlineUsers] = useState<OnlineUser[]>([]);
  const [presenceLoading, setPresenceLoading] = useState(true);

  // Conversations
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [convsLoading, setConvsLoading] = useState(true);
  const [unreadTotal, setUnreadTotal] = useState(0);

  // Chat
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [chatMessages, setChatMessages] = useState<ChatMessage[]>([]);
  const [chatLoading, setChatLoading] = useState(false);
  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  const chatEndRef = useRef<HTMLDivElement | null>(null);

  // Heartbeat ref（避免 effect 重跑时 clear 不掉）
  const hbTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  // ================================================================= #
  // Heartbeat 保活                                                      #
  // ================================================================= #

  const sendHeartbeat = useCallback(async () => {
    try {
      await sanctumHubApi.heartbeat({ zone: 'online', allow_contact: allowContact });
    } catch {
      // 静默失败（网络抖动不影响页面）
    }
  }, [allowContact]);

  useEffect(() => {
    void sendHeartbeat();
    hbTimerRef.current = setInterval(() => { void sendHeartbeat(); }, HEARTBEAT_INTERVAL_MS);
    return () => {
      if (hbTimerRef.current) {
        clearInterval(hbTimerRef.current);
        hbTimerRef.current = null;
      }
      // 离开页面时标记离线（best-effort）
      void sanctumHubApi.goOffline().catch(() => {});
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // ================================================================= #
  // 数据加载                                                            #
  // ================================================================= #

  const loadPresence = useCallback(async () => {
    try {
      setPresenceLoading(true);
      const users = await sanctumHubApi.listOnline({ zone: zoneFilter });
      setOnlineUsers(users);
      setPresenceError('');
    } catch (e) {
      setPresenceError(e instanceof Error ? e.message : '加载在线用户失败');
    } finally {
      setPresenceLoading(false);
    }
  }, [zoneFilter]);

  const loadConversations = useCallback(async () => {
    try {
      setConvsLoading(true);
      const [convs, unread] = await Promise.all([
        sanctumHubApi.listConversations(),
        sanctumHubApi.countUnread(),
      ]);
      setConversations(convs);
      setUnreadTotal(unread);
    } catch {
      // 静默
    } finally {
      setConvsLoading(false);
    }
  }, []);

  const loadChat = useCallback(async (sessionId: string) => {
    try {
      setChatLoading(true);
      const msgs = await sanctumHubApi.listSessionMessages(sessionId, 200);
      setChatMessages(msgs);
      // 标记已读
      await sanctumHubApi.markSessionRead(sessionId);
      setConversations((prev) =>
        prev.map((c) => (c.session_id === sessionId ? { ...c, unread_count: 0 } : c)),
      );
      setUnreadTotal((u) => Math.max(0, u - (conversations.find((c) => c.session_id === sessionId)?.unread_count ?? 0)));
    } catch (e) {
      console.error('loadChat failed', e);
    } finally {
      setChatLoading(false);
    }
  }, [conversations]);

  useEffect(() => { void loadPresence(); void loadConversations(); }, [loadPresence, loadConversations]);

  // 自动滚动到底部
  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [chatMessages]);

  // ================================================================= #
  // 事件                                                                #
  // ================================================================= #

  const toggleAllowContact = useCallback(async () => {
    const next = !allowContact;
    setAllowContactLoading(true);
    try {
      const r = await sanctumHubApi.setContactPreference(next);
      setAllowContact(r.allow_contact);
    } catch {
      setAllowContact(!next); // rollback
    } finally {
      setAllowContactLoading(false);
    }
  }, [allowContact]);

  const openChatWith = useCallback(async (user: OnlineUser | Conversation) => {
    try {
      let sessionId: string;
      if ('peer_id' in user) {
        // 来自会话列表
        sessionId = user.session_id;
      } else {
        // 来自在线用户列表：先 build session_id，再进入
        sessionId = await sanctumHubApi.buildSessionId(user.user_id);
      }
      setActiveSessionId(sessionId);
      await loadChat(sessionId);
      setLeftTab('conversations');
    } catch (e) {
      alert(e instanceof Error ? e.message : '打开会话失败');
    }
  }, [loadChat]);

  const sendChatMessage = useCallback(async () => {
    const text = draft.trim();
    if (!text || !activeSessionId || sending) return;
    // 从 session_id 里解析 peer_id（priv:{me}:{peer}）
    const parts = activeSessionId.split(':');
    if (parts.length < 3) {
      alert('会话格式异常');
      return;
    }
    // peer_id 是 parts 里不是自己的那个——简单起见用会话 owner
    // 实际上更稳妥的做法是从 conversations 里找，这里用第一个非开头 parts
    const peerId = parts.filter((p) => p !== 'priv')[0];
    if (!peerId) {
      alert('找不到对方用户');
      return;
    }

    setSending(true);
    try {
      const msg = await sanctumHubApi.sendMessage({
        receiver_id: peerId,
        content: text,
      });
      setChatMessages((prev) => [...prev, msg]);
      setDraft('');
      // 更新会话列表里的 last_message
      setConversations((prev) => prev.map((c) =>
        c.session_id === activeSessionId
          ? { ...c, last_message: text, last_message_at: msg.created_at ?? null }
          : c,
      ));
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      if (msg.includes('403')) {
        alert('对方暂不接受消息，或该会话需要重新建立');
      } else if (msg.includes('block') || msg.includes('风控')) {
        alert('消息被风控拦截：' + msg);
      } else {
        alert('发送失败：' + msg);
      }
    } finally {
      setSending(false);
    }
  }, [draft, activeSessionId, sending]);

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      void sendChatMessage();
    }
  };

  // ================================================================= #
  // 渲染                                                                #
  // ================================================================= #

  const activeConversation = conversations.find((c) => c.session_id === activeSessionId);
  const hasActiveChat = !!activeSessionId;

  return (
    <>
      <PageHeader
        title={uiText('auto.pages.742')}
        description={
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-muted-text">
            <span className="flex items-center gap-1">
              <Radio className="h-3.5 w-3.5 text-emerald-500" />
              <span className="font-medium text-foreground">{onlineUsers.length}</span> {uiText('auto.pages.743')}
            </span>
            <span className="flex items-center gap-1">
              <Bell className="h-3.5 w-3.5" />
              {uiText('auto.pages.744')} <span className="font-medium text-foreground">{unreadTotal}</span>
            </span>
            <label className="flex cursor-pointer items-center gap-1.5 select-none">
              <input
                type="checkbox"
                checked={allowContact}
                disabled={allowContactLoading}
                onChange={() => void toggleAllowContact()}
                className="h-3.5 w-3.5 accent-primary"
              />
              <span>{allowContact ? uiText('auto.pages.745') : uiText('auto.pages.746')}</span>
            </label>
          </div>
        }
      />

      {presenceError ? (
        <div className="mt-4 rounded-xl border border-amber-500/30 bg-amber-500/5 px-4 py-3 text-sm text-amber-700">
          {presenceError}
        </div>
      ) : null}

      {/* 风控声明 Banner */}
      <div className="mt-3 rounded-lg border border-border/50 bg-muted/30 px-3 py-2 text-[11px] text-muted-text">
        <ShieldCheck className="mr-1 inline h-3 w-3 text-primary" />
        {uiText('auto.pages.747')}
      </div>

      {/* 主面板：左栏 + 右聊天 */}
      <div className="mt-3 grid gap-3 lg:grid-cols-[280px_minmax(0,1fr)]">
        {/* ========================================================= #
            左栏                                                      #
            ========================================================= */}
        <div className="flex min-h-[520px] flex-col overflow-hidden rounded-2xl border border-border/50 bg-card/40">
          {/* Tabs */}
          <div className="flex border-b border-border/50 text-xs">
            <button
              type="button"
              onClick={() => setLeftTab('presence')}
              className={cn(
                'flex flex-1 items-center justify-center gap-1.5 border-b-2 px-3 py-2 transition-colors',
                leftTab === 'presence'
                  ? 'border-primary text-foreground font-medium'
                  : 'border-transparent text-muted-text hover:text-foreground',
              )}
            >
              <Users className="h-3.5 w-3.5" />
              {uiText('auto.pages.748')} <span className="rounded-full bg-muted px-1.5 text-[10px]">{onlineUsers.length}</span>
            </button>
            <button
              type="button"
              onClick={() => setLeftTab('conversations')}
              className={cn(
                'flex flex-1 items-center justify-center gap-1.5 border-b-2 px-3 py-2 transition-colors',
                leftTab === 'conversations'
                  ? 'border-primary text-foreground font-medium'
                  : 'border-transparent text-muted-text hover:text-foreground',
              )}
            >
              <MessageSquare className="h-3.5 w-3.5" />
              {uiText('auto.pages.749')} {unreadTotal > 0 ? <span className="rounded-full bg-red-500/15 px-1.5 text-[10px] text-red-500">{unreadTotal}</span> : null}
            </button>
          </div>

          {/* Zone filter（仅 presence Tab） */}
          {leftTab === 'presence' ? (
            <div className="flex flex-wrap items-center gap-1 border-b border-border/50 px-2 py-1.5">
              {[
                { v: null, l: '全部' },
                { v: 'zen', l: '禅静区' },
                { v: 'study', l: '自习区' },
                { v: 'booth', l: '研讨舱' },
                { v: 'online', l: '线上' },
              ].map((f) => {
                const active = zoneFilter === f.v;
                return (
                  <button
                    key={f.v ?? 'all'}
                    type="button"
                    onClick={() => setZoneFilter(f.v)}
                    className={cn(
                      'rounded-md px-2 py-0.5 text-[11px] transition-colors',
                      active
                        ? 'bg-primary/15 text-primary'
                        : 'text-muted-text hover:bg-hover',
                    )}
                  >
                    {f.l}
                  </button>
                );
              })}
            </div>
          ) : null}

          {/* 列表区 */}
          <div className="flex-1 overflow-y-auto">
            {leftTab === 'presence' ? (
              presenceLoading ? (
                <div className="py-10 text-center text-xs text-muted-text">{uiText('auto.components.333')}</div>
              ) : onlineUsers.length > 0 ? (
                <div className="flex flex-col">
                  {onlineUsers.map((u) => (
                    <button
                      key={u.user_id}
                      type="button"
                      onClick={() => openChatWith(u)}
                      disabled={!u.allow_contact}
                      className={cn(
                        'flex items-center gap-2 border-b border-border/30 px-3 py-2 text-left text-xs transition-colors',
                        u.allow_contact
                          ? 'hover:bg-hover'
                          : 'opacity-60 cursor-not-allowed',
                      )}
                      title={u.allow_contact ? uiText('auto.pages.750') : uiText('auto.pages.751')}
                    >
                      <div className="relative shrink-0">
                        <div className="flex h-7 w-7 items-center justify-center rounded-full bg-primary/15 text-xs font-semibold text-primary">
                          {u.user_name?.slice(0, 1)?.toUpperCase() ?? '?'}
                        </div>
                        <span className="absolute -right-0.5 -bottom-0.5 h-2 w-2 rounded-full border border-card bg-emerald-500" />
                      </div>
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1.5">
                          <span className="truncate font-medium text-foreground">{u.user_name}</span>
                          {u.zone ? <Tag color="blue" className="text-[9px] shrink-0">{ZONE_LABELS[u.zone] ?? u.zone}</Tag> : null}
                        </div>
                        {u.status_message ? (
                          <div className="mt-0.5 truncate text-[10px] text-muted-text">{u.status_message}</div>
                        ) : null}
                      </div>
                      {!u.allow_contact ? (
                        <UserX className="h-3.5 w-3.5 shrink-0 text-muted-text" aria-label={uiText('auto.pages.752')} />
                      ) : null}
                    </button>
                  ))}
                </div>
              ) : (
                <div className="py-12 text-center">
                  <EmptyState
                    icon={<Users className="h-6 w-6" />}
                    title={uiText('auto.pages.753')}
                    description={zoneFilter ? `${ZONE_LABELS[zoneFilter] ?? zoneFilter} 没人在` : uiText('auto.pages.754')}
                  />
                </div>
              )
            ) : (
              // Conversations Tab
              convsLoading ? (
                <div className="py-10 text-center text-xs text-muted-text">{uiText('auto.components.333')}</div>
              ) : conversations.length > 0 ? (
                <div className="flex flex-col">
                  {conversations.map((c) => (
                    <button
                      key={c.session_id}
                      type="button"
                      onClick={() => { setActiveSessionId(c.session_id); void loadChat(c.session_id); }}
                      className={cn(
                        'flex items-center gap-2 border-b border-border/30 px-3 py-2 text-left text-xs transition-colors',
                        activeSessionId === c.session_id
                          ? 'bg-primary/10'
                          : 'hover:bg-hover',
                      )}
                    >
                      <div className="relative shrink-0">
                        <div className="flex h-7 w-7 items-center justify-center rounded-full bg-primary/15 text-xs font-semibold text-primary">
                          {c.peer_name?.slice(0, 1)?.toUpperCase() ?? '?'}
                        </div>
                        {c.is_online ? (
                          <span className="absolute -right-0.5 -bottom-0.5 h-2 w-2 rounded-full border border-card bg-emerald-500" />
                        ) : null}
                      </div>
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center justify-between gap-1">
                          <span className="truncate font-medium text-foreground">{c.peer_name}</span>
                          {c.last_message_at ? (
                            <span className="shrink-0 text-[10px] text-muted-text">{relTime(c.last_message_at)}</span>
                          ) : null}
                        </div>
                        {c.last_message ? (
                          <div className="mt-0.5 truncate text-[10px] text-muted-text">{c.last_message}</div>
                        ) : null}
                      </div>
                      {c.unread_count > 0 ? (
                        <span className="shrink-0 rounded-full bg-red-500/15 px-1.5 text-[10px] text-red-500">
                          {c.unread_count}
                        </span>
                      ) : null}
                    </button>
                  ))}
                </div>
              ) : (
                <div className="py-12 text-center">
                  <EmptyState
                    icon={<MessageSquare className="h-6 w-6" />}
                    title={uiText('auto.pages.755')}
                    description={uiText('auto.pages.756')}
                  />
                </div>
              )
            )}
          </div>
        </div>

        {/* ========================================================= #
            右栏：消息气泡区 + 输入框                                #
            ========================================================= */}
        <div className="flex min-h-[520px] flex-col overflow-hidden rounded-2xl border border-border/50 bg-card/40">
          {hasActiveChat ? (
            <>
              {/* 会话标题 */}
              <div className="flex items-center gap-2 border-b border-border/50 px-4 py-2.5">
                <User className="h-4 w-4 text-primary" />
                <span className="font-medium text-foreground">
                  {activeConversation?.peer_name ?? uiText('auto.pages.749')}
                </span>
                {activeConversation?.is_online ? (
                  <span className="rounded-full bg-emerald-500/15 px-1.5 py-0.5 text-[10px] text-emerald-600">{uiText('auto.pages.748')}</span>
                ) : null}
                {activeConversation?.peer_allow_contact === false ? (
                  <span className="rounded-full bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-700">{uiText('auto.pages.757')}</span>
                ) : null}
                <span className="ml-auto font-mono text-[10px] text-muted-text">{activeSessionId?.slice(0, 32)}…</span>
              </div>

              {/* 消息气泡 */}
              <div className="flex-1 overflow-y-auto px-4 py-3">
                {chatLoading ? (
                  <div className="py-10 text-center text-xs text-muted-text">{uiText('auto.components.333')}</div>
                ) : chatMessages.length > 0 ? (
                  <div className="flex flex-col gap-2.5">
                    {chatMessages.map((m, idx) => {
                      // 通过 session_id 解析"我"的 id 和"对方"的 id
                      // session_id 格式：priv:{me_id}:{peer_id}（两端可能顺序不同）
                      const parts = activeSessionId?.split(':') ?? [];
                      const meId = parts.length >= 3 ? parts[1] : '';
                      const isMine = m.sender_id === meId;
                      const prev = chatMessages[idx - 1];
                      const showName = !prev || prev.sender_id !== m.sender_id;
                      const riskBlocked = m.risk_check === 'block';
                      const riskWarn = m.risk_check === 'warn';
                      return (
                        <div
                          key={m.id}
                          className={cn('flex items-start gap-2', isMine ? 'flex-row-reverse' : 'flex-row')}
                        >
                          <div className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-muted text-[10px] font-semibold text-muted-text">
                            {m.sender_name?.slice(0, 1)?.toUpperCase() ?? '?'}
                          </div>
                          <div className={cn('max-w-[72%]', isMine ? 'text-right' : 'text-left')}>
                            {showName ? (
                              <div className={cn('mb-0.5 text-[10px] text-muted-text', isMine && 'text-right')}>
                                {m.sender_name} · {formatTime(m.created_at)}
                              </div>
                            ) : null}
                            <div
                              className={cn(
                                'inline-block rounded-2xl px-3 py-1.5 text-xs leading-relaxed',
                                isMine
                                  ? 'bg-primary text-primary-foreground rounded-tr-sm'
                                  : 'bg-muted text-foreground rounded-tl-sm',
                                riskBlocked && 'bg-red-500/15 text-red-600 border border-red-500/30',
                              )}
                            >
                              {riskBlocked ? (
                                <span className="flex items-center gap-1">
                                  <ShieldCheck className="h-3 w-3" />
                                  {uiText('auto.pages.758')}
                                </span>
                              ) : (
                                m.content
                              )}
                            </div>
                            {riskWarn ? (
                              <div className={cn('mt-0.5 text-[9px] text-amber-600', isMine && 'text-right')}>
                                {uiText('auto.pages.759')}
                              </div>
                            ) : null}
                            {m.seat_booth_code ? (
                              <div className={cn('mt-0.5 text-[9px] text-muted-text', isMine && 'text-right')}>
                                {uiText('auto.pages.760')} {m.seat_booth_code}
                              </div>
                            ) : null}
                          </div>
                        </div>
                      );
                    })}
                    <div ref={chatEndRef} />
                  </div>
                ) : (
                  <div className="py-12 text-center">
                    <EmptyState
                      icon={<MessageCircle className="h-6 w-6" />}
                      title={uiText('auto.pages.761')}
                      description={uiText('auto.pages.762')}
                    />
                  </div>
                )}
              </div>
            </>
          ) : (
            // 未选会话：占位
            <div className="flex flex-1 flex-col items-center justify-center py-20">
              <Sparkles className="mb-3 h-8 w-8 text-primary opacity-50" aria-hidden="true" />
              <div className="text-sm font-medium text-foreground">{uiText('auto.pages.763')}</div>
              <div className="mt-1 text-xs text-muted-text">{uiText('auto.pages.764')}</div>
            </div>
          )}

          {/* 输入框 */}
          {hasActiveChat ? (
            <div className="border-t border-border/50 bg-muted/20 px-4 py-3">
              <div className="relative">
                <textarea
                  value={draft}
                  onChange={(e) => setDraft(e.target.value)}
                  onKeyDown={handleKeyDown}
                  placeholder={uiText('auto.pages.765')}
                  rows={2}
                  disabled={sending}
                  className="w-full resize-none rounded-xl border border-border/60 bg-background/60 p-3 pr-14 text-sm text-foreground placeholder:text-muted-text focus:border-primary/50 focus:outline-none disabled:opacity-60"
                />
                <Button
                  variant="primary"
                  size="xs"
                  disabled={!draft.trim() || sending}
                  onClick={() => void sendChatMessage()}
                  className="absolute bottom-2.5 right-2"
                >
                  <Send className="h-3.5 w-3.5" aria-hidden="true" />
                </Button>
              </div>
              <div className="mt-1 flex items-center gap-1 text-[10px] text-muted-text">
                <AlertCircle className="h-3 w-3" />
                {uiText('auto.pages.766')}
              </div>
            </div>
          ) : null}
        </div>
      </div>
    </>
  );
};

export default SanctumHubPage;
