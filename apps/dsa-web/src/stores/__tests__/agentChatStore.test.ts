import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useAgentChatStore } from '../agentChatStore';

vi.mock('../../api/agent', () => ({
  agentApi: {
    getChatSessions: vi.fn(async () => []),
    getChatSessionMessages: vi.fn(async () => []),
    chatStream: vi.fn(),
  },
}));

const { agentApi } = await import('../../api/agent');

const encoder = new TextEncoder();

function createStreamResponse(lines: string[]) {
  return new Response(
    new ReadableStream({
      start(controller) {
        controller.enqueue(encoder.encode(lines.join('\n')));
        controller.close();
      },
    }),
    {
      status: 200,
      headers: { 'Content-Type': 'text/event-stream' },
    },
  );
}

function createDeferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

beforeEach(() => {
  localStorage.clear();
  useAgentChatStore.setState({
    messages: [],
    loading: false,
    progressSteps: [],
    sessionId: 'session-test',
    sessions: [],
    sessionsLoading: false,
    chatError: null,
    currentRoute: '/chat',
    completionBadge: false,
    hasInitialLoad: true,
    abortController: null,
  });
  vi.clearAllMocks();
});

describe('agentChatStore.startStream', () => {
  it('appends the user message and final assistant message from the SSE stream', async () => {
    vi.mocked(agentApi.chatStream).mockResolvedValue(
      createStreamResponse([
        'data: {"type":"thinking","step":1,"message":"分析中"}',
        'data: {"type":"tool_done","tool":"quote","display_name":"行情","success":true,"duration":0.3}',
        'data: {"type":"done","success":true,"content":"最终分析结果"}',
      ]),
    );

    await useAgentChatStore
      .getState()
      .startStream({ message: '分析茅台', session_id: 'session-test' }, { skillName: '趋势技能' });

    const state = useAgentChatStore.getState();
    expect(state.loading).toBe(false);
    expect(state.chatError).toBeNull();
    expect(state.messages).toHaveLength(2);
    expect(state.messages[0]).toMatchObject({
      role: 'user',
      content: '分析茅台',
      skillName: '趋势技能',
    });
    expect(state.messages[1]).toMatchObject({
      role: 'assistant',
      content: '最终分析结果',
      skillName: '趋势技能',
    });
    expect(state.messages[1].thinkingSteps).toHaveLength(2);
    expect(state.progressSteps).toEqual([]);
  });

  it('preserves multiple selected skills on streamed user and assistant messages', async () => {
    vi.mocked(agentApi.chatStream).mockResolvedValue(
      createStreamResponse([
        'data: {"type":"done","success":true,"content":"多策略分析结果"}',
      ]),
    );

    await useAgentChatStore
      .getState()
      .startStream(
        {
          message: '分析茅台',
          session_id: 'session-test',
          skills: ['bull_trend', 'ma_golden_cross'],
        },
        {
          skillNames: ['趋势分析', '均线金叉'],
        },
      );

    const state = useAgentChatStore.getState();
    expect(state.messages).toHaveLength(2);
    expect(state.messages[0]).toMatchObject({
      role: 'user',
      skills: ['bull_trend', 'ma_golden_cross'],
      skill: 'bull_trend',
      skillNames: ['趋势分析', '均线金叉'],
      skillName: '趋势分析、均线金叉',
    });
    expect(state.messages[1]).toMatchObject({
      role: 'assistant',
      content: '多策略分析结果',
      skills: ['bull_trend', 'ma_golden_cross'],
      skill: 'bull_trend',
      skillNames: ['趋势分析', '均线金叉'],
      skillName: '趋势分析、均线金叉',
    });
  });

  it('reports an interrupted stream instead of appending an empty assistant message', async () => {
    vi.mocked(agentApi.chatStream).mockResolvedValue(
      createStreamResponse([
        'data: {"type":"thinking","step":1,"message":"分析中"}',
      ]),
    );

    await useAgentChatStore
      .getState()
      .startStream({ message: '分析茅台', session_id: 'session-test' }, { skillName: '趋势技能' });

    const state = useAgentChatStore.getState();
    expect(state.loading).toBe(false);
    expect(state.messages).toHaveLength(1);
    expect(state.messages[0]).toMatchObject({
      role: 'user',
      content: '分析茅台',
    });
    expect(state.chatError).toMatchObject({
      title: '回复未完整返回',
      message: 'Agent 流式响应在完成前中断，请重试。',
      category: 'upstream_network',
      rawMessage: 'Agent stream ended before a done event was received.',
    });
  });

  it('preserves parsed error details when done.success is false', async () => {
    vi.mocked(agentApi.chatStream).mockResolvedValue(
      createStreamResponse([
        'data: {"type":"done","success":false,"error":"Agent LLM: no effective primary model configured"}',
      ]),
    );

    await useAgentChatStore
      .getState()
      .startStream({ message: '分析茅台', session_id: 'session-test' }, { skillName: '趋势技能' });

    const state = useAgentChatStore.getState();
    expect(state.loading).toBe(false);
    expect(state.messages).toHaveLength(1);
    expect(state.chatError).toMatchObject({
      title: '系统没有配置可用的 LLM 模型',
      message: '请先在系统设置中配置主模型、可用渠道或相关 API Key 后再重试。',
      category: 'llm_not_configured',
      rawMessage: 'Agent LLM: no effective primary model configured',
    });
  });

  it('uses the same parser for SSE error events', async () => {
    vi.mocked(agentApi.chatStream).mockResolvedValue(
      createStreamResponse([
        'data: {"type":"error","message":"connect timeout while calling upstream provider"}',
      ]),
    );

    await useAgentChatStore
      .getState()
      .startStream({ message: '分析茅台', session_id: 'session-test' }, { skillName: '趋势技能' });

    const state = useAgentChatStore.getState();
    expect(state.loading).toBe(false);
    expect(state.messages).toHaveLength(1);
    expect(state.chatError).toMatchObject({
      title: '连接上游服务超时',
      message: '服务端访问外部依赖时超时，请稍后重试，或检查当前网络与代理设置。',
      category: 'upstream_timeout',
      rawMessage: 'connect timeout while calling upstream provider',
    });
  });

  it('falls back when SSE error fields are empty strings', async () => {
    vi.mocked(agentApi.chatStream).mockResolvedValue(
      createStreamResponse([
        'data: {"type":"error","error":"","message":"   ","content":""}',
      ]),
    );

    await useAgentChatStore
      .getState()
      .startStream({ message: '分析茅台', session_id: 'session-test' }, { skillName: '趋势技能' });

    const state = useAgentChatStore.getState();
    expect(state.loading).toBe(false);
    expect(state.messages).toHaveLength(1);
    expect(state.chatError).toMatchObject({
      title: '请求失败',
      message: '分析出错',
      category: 'unknown',
      rawMessage: '分析出错',
    });
  });
});

describe('agentChatStore.switchSession', () => {

  it('clears transient loading state when switching sessions during a stream', async () => {
    const ac = new AbortController();
    vi.mocked(agentApi.getChatSessionMessages).mockResolvedValue([
      { id: 'msg-2', role: 'assistant', content: '历史回复', created_at: null },
    ]);
    useAgentChatStore.setState({
      loading: true,
      progressSteps: [{ type: 'thinking', message: '正在制定分析路径...' }],
      abortController: ac,
      chatError: {
        title: '请求失败',
        message: '旧错误',
        category: 'unknown',
        rawMessage: '旧错误',
      },
    });

    await useAgentChatStore.getState().switchSession('session-2');

    const state = useAgentChatStore.getState();
    expect(ac.signal.aborted).toBe(true);
    expect(state.sessionId).toBe('session-2');
    expect(state.loading).toBe(false);
    expect(state.progressSteps).toEqual([]);
    expect(state.abortController).toBeNull();
    expect(state.chatError).toBeNull();
    expect(state.messages).toEqual([
      { id: 'msg-2', role: 'assistant', content: '历史回复' },
    ]);
  });

  it('does not let a late session history response overwrite the current session', async () => {
    const sessionA = createDeferred<
      Array<{ id: string; role: 'user' | 'assistant'; content: string; created_at: string | null }>
    >();
    const sessionB = createDeferred<
      Array<{ id: string; role: 'user' | 'assistant'; content: string; created_at: string | null }>
    >();
    vi.mocked(agentApi.getChatSessionMessages).mockImplementation((targetSessionId: string) => {
      if (targetSessionId === 'session-a') return sessionA.promise;
      if (targetSessionId === 'session-b') return sessionB.promise;
      return Promise.resolve([]);
    });

    const switchToA = useAgentChatStore.getState().switchSession('session-a');
    const switchToB = useAgentChatStore.getState().switchSession('session-b');

    sessionB.resolve([{ id: 'msg-b', role: 'assistant', content: 'B 回复', created_at: null }]);
    await switchToB;

    sessionA.resolve([{ id: 'msg-a', role: 'assistant', content: 'A 回复', created_at: null }]);
    await switchToA;

    const state = useAgentChatStore.getState();
    expect(state.sessionId).toBe('session-b');
    expect(state.messages).toEqual([
      { id: 'msg-b', role: 'assistant', content: 'B 回复' },
    ]);
  });
});

describe('agentChatStore session management', () => {
  it('loads sessions and ignores load errors', async () => {
    vi.mocked(agentApi.getChatSessions).mockResolvedValueOnce([{ session_id: 's1', title: 't', message_count: 1, created_at: 'x', last_active: 'x' }] as never);
    await useAgentChatStore.getState().loadSessions();
    expect(useAgentChatStore.getState().sessions).toHaveLength(1);

    vi.mocked(agentApi.getChatSessions).mockRejectedValueOnce(new Error('boom'));
    await useAgentChatStore.getState().loadSessions();
    expect(useAgentChatStore.getState().sessionsLoading).toBe(false);
  });

  it('loadInitialSession persists a new session id when none is saved', async () => {
    vi.mocked(agentApi.getChatSessions).mockResolvedValueOnce([] as never);
    useAgentChatStore.setState({ hasInitialLoad: false, sessionId: 'fresh-id' });
    await useAgentChatStore.getState().loadInitialSession();
    expect(localStorage.getItem('dsa_chat_session_id')).toBe('fresh-id');
    expect(useAgentChatStore.getState().hasInitialLoad).toBe(true);
  });

  it('loadInitialSession loads messages for an existing saved session', async () => {
    vi.mocked(agentApi.getChatSessions).mockResolvedValueOnce([{ session_id: 'saved-1', title: 't', message_count: 2, created_at: 'x', last_active: 'x' }] as never);
    vi.mocked(agentApi.getChatSessionMessages).mockResolvedValueOnce([
      { id: 'm1', role: 'user', content: '你好' },
      { id: 'm2', role: 'assistant', content: '好的' },
    ] as never);
    localStorage.setItem('dsa_chat_session_id', 'saved-1');
    useAgentChatStore.setState({ hasInitialLoad: false, sessionId: 'other' });
    await useAgentChatStore.getState().loadInitialSession();
    expect(useAgentChatStore.getState().messages.map((m) => m.content)).toEqual(['你好', '好的']);
    // 已存在会话时 sessionId 保持不变（仅加载消息）
    expect(useAgentChatStore.getState().sessionId).toBe('other');
  });

  it('loadInitialSession regenerates id when the saved session no longer exists', async () => {
    vi.mocked(agentApi.getChatSessions).mockResolvedValueOnce([{ session_id: 'other-1', title: 't', message_count: 1, created_at: 'x', last_active: 'x' }] as never);
    localStorage.setItem('dsa_chat_session_id', 'gone-1');
    useAgentChatStore.setState({ hasInitialLoad: false, sessionId: 'old' });
    await useAgentChatStore.getState().loadInitialSession();
    const newId = useAgentChatStore.getState().sessionId;
    expect(newId).not.toBe('gone-1');
    expect(localStorage.getItem('dsa_chat_session_id')).toBe(newId);
  });

  it('loadInitialSession early-returns once loaded and survives errors', async () => {
    useAgentChatStore.setState({ hasInitialLoad: true });
    await useAgentChatStore.getState().loadInitialSession();
    expect(agentApi.getChatSessions).not.toHaveBeenCalled();

    vi.mocked(agentApi.getChatSessions).mockRejectedValueOnce(new Error('net'));
    useAgentChatStore.setState({ hasInitialLoad: false });
    await useAgentChatStore.getState().loadInitialSession();
    expect(useAgentChatStore.getState().sessionsLoading).toBe(false);
  });

  it('switchSession aborts in-flight stream and loads target messages', async () => {
    const abort = vi.fn();
    useAgentChatStore.setState({ abortController: { abort } as unknown as AbortController, sessionId: 'a', messages: [{ id: '1', role: 'user', content: 'x' }] });
    vi.mocked(agentApi.getChatSessionMessages).mockResolvedValueOnce([{ id: 'm9', role: 'assistant', content: '目标会话内容' }] as never);

    await useAgentChatStore.getState().switchSession('b');

    expect(abort).toHaveBeenCalled();
    expect(useAgentChatStore.getState().sessionId).toBe('b');
    expect(localStorage.getItem('dsa_chat_session_id')).toBe('b');
    expect(useAgentChatStore.getState().messages[0].content).toBe('目标会话内容');
  });

  it('switchSession ignores stale results after the session changed again', async () => {
    useAgentChatStore.setState({ sessionId: 'a', messages: [] });
    const deferred = createDeferred<never[]>();
    vi.mocked(agentApi.getChatSessionMessages).mockReturnValueOnce(deferred.promise as never);

    const pending = useAgentChatStore.getState().switchSession('b');
    // 等待期间用户又切换到 c
    useAgentChatStore.setState({ sessionId: 'c' });
    deferred.resolve([]);
    await pending;
    expect(useAgentChatStore.getState().sessionId).toBe('c');
  });

  it('switchSession early-returns for the same session with existing messages', async () => {
    useAgentChatStore.setState({ sessionId: 'same', messages: [{ id: '1', role: 'user', content: 'x' }] });
    await useAgentChatStore.getState().switchSession('same');
    expect(agentApi.getChatSessionMessages).not.toHaveBeenCalled();
  });

  it('startNewChat resets state and aborts the previous controller', async () => {
    const abort = vi.fn();
    useAgentChatStore.setState({ abortController: { abort } as unknown as AbortController, messages: [{ id: '1', role: 'user', content: 'x' }], loading: true, completionBadge: true });
    useAgentChatStore.getState().startNewChat();
    const state = useAgentChatStore.getState();
    expect(abort).toHaveBeenCalled();
    expect(state.messages).toEqual([]);
    expect(state.loading).toBe(false);
    expect(localStorage.getItem('dsa_chat_session_id')).toBe(state.sessionId);
  });

  it('startStream skips when already loading', async () => {
    useAgentChatStore.setState({ loading: true });
    await useAgentChatStore.getState().startStream({ message: 'x' }, {});
    expect(agentApi.chatStream).not.toHaveBeenCalled();
  });

  it('startStream sets completion badge off the chat route', async () => {
    useAgentChatStore.setState({ currentRoute: '/elsewhere' });
    vi.mocked(agentApi.chatStream).mockResolvedValue(
      createStreamResponse(['data: {"type":"done","success":true,"content":"结果"}']),
    );
    await useAgentChatStore.getState().startStream({ message: 'hi', session_id: 'session-test' }, {});
    expect(useAgentChatStore.getState().completionBadge).toBe(true);
  });

  it('startStream silently swallows AbortError', async () => {
    vi.mocked(agentApi.chatStream).mockRejectedValueOnce(Object.assign(new Error('aborted'), { name: 'AbortError' }));
    useAgentChatStore.setState({ currentRoute: '/elsewhere' });
    await useAgentChatStore.getState().startStream({ message: 'hi', session_id: 'session-test' }, {});
    const state = useAgentChatStore.getState();
    expect(state.chatError).toBeNull();
    expect(state.completionBadge).toBe(false);
    expect(state.loading).toBe(false);
  });
});
