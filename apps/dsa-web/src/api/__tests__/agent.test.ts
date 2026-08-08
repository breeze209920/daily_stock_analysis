import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { agentApi } from '../agent';

const { get, post, deleteRequest } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  deleteRequest: vi.fn(),
}));

vi.mock('../index', () => ({
  default: { get, post, delete: deleteRequest },
}));

describe('agentApi', () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    get.mockReset();
    post.mockReset();
    deleteRequest.mockReset();
    vi.stubGlobal('fetch', fetchMock);
    fetchMock.mockReset();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('sends chat with 120s timeout', async () => {
    post.mockResolvedValueOnce({ data: { success: true, content: 'hi', session_id: 's1' } });

    const result = await agentApi.chat({ message: '你好', skills: ['t0'] });

    expect(post).toHaveBeenCalledWith('/api/v1/agent/chat', { message: '你好', skills: ['t0'] }, { timeout: 120000 });
    expect(result.content).toBe('hi');
  });

  it('gets skills and chat sessions', async () => {
    get
      .mockResolvedValueOnce({ data: { skills: [{ id: 't0', name: '做T' }], default_skill_id: 't0' } })
      .mockResolvedValueOnce({ data: { sessions: [{ session_id: 's1', title: '会话1', message_count: 2, created_at: null, last_active: null }] } });

    const skills = await agentApi.getSkills();
    const sessions = await agentApi.getChatSessions(10);

    expect(get).toHaveBeenNthCalledWith(1, '/api/v1/agent/skills');
    expect(get).toHaveBeenNthCalledWith(2, '/api/v1/agent/chat/sessions', { params: { limit: 10 } });
    expect(skills.skills[0].name).toBe('做T');
    expect(sessions[0].session_id).toBe('s1');
  });

  it('gets messages and deletes session', async () => {
    get.mockResolvedValueOnce({ data: { messages: [{ id: 'm1', role: 'user', content: 'x', created_at: null }] } });
    deleteRequest.mockResolvedValueOnce({ data: {} });

    const messages = await agentApi.getChatSessionMessages('s1');
    await agentApi.deleteChatSession('s1');

    expect(get).toHaveBeenCalledWith('/api/v1/agent/chat/sessions/s1');
    expect(deleteRequest).toHaveBeenCalledWith('/api/v1/agent/chat/sessions/s1');
    expect(messages[0].role).toBe('user');
  });

  it('sendChat succeeds and throws on failure', async () => {
    post
      .mockResolvedValueOnce({ data: { success: true } })
      .mockResolvedValueOnce({ data: { success: false, message: '额度不足' } });

    const ok = await agentApi.sendChat('消息');
    expect(ok).toEqual({ success: true });
    await expect(agentApi.sendChat('消息')).rejects.toThrow('额度不足');
  });

  it('chatStream returns response on ok', async () => {
    const response = new Response('ok', { status: 200 });
    fetchMock.mockResolvedValueOnce(response);

    const result = await agentApi.chatStream({ message: 'hi' });

    expect(result).toBe(response);
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/agent/chat/stream',
      expect.objectContaining({ method: 'POST', body: JSON.stringify({ message: 'hi' }) }),
    );
  });

  it('chatStream throws api error for non-ok json response', async () => {
    const response = new Response(JSON.stringify({ message: 'boom' }), {
      status: 500,
      headers: { 'Content-Type': 'application/json' },
    });
    fetchMock.mockResolvedValueOnce(response);

    await expect(agentApi.chatStream({ message: 'hi' })).rejects.toThrow();
  });

  it('chatStream throws api error for non-ok text response', async () => {
    const response = new Response('server error', { status: 502 });
    fetchMock.mockResolvedValueOnce(response);

    await expect(agentApi.chatStream({ message: 'hi' })).rejects.toThrow();
  });

  it('chatStream wraps network errors as api error', async () => {
    fetchMock.mockRejectedValueOnce(new TypeError('Failed to fetch'));

    await expect(agentApi.chatStream({ message: 'hi' })).rejects.toThrow();
  });

  it('chatStream rethrows AbortError', async () => {
    const abortError = Object.assign(new Error('aborted'), { name: 'AbortError' });
    fetchMock.mockRejectedValueOnce(abortError);

    await expect(agentApi.chatStream({ message: 'hi' })).rejects.toMatchObject({ name: 'AbortError' });
  });

  it('startWorkflowStream returns response on ok and throws on failure', async () => {
    const response = new Response('ok', { status: 200 });
    fetchMock.mockResolvedValueOnce(response);
    const ok = await agentApi.startWorkflowStream({ workflow_name: 'screening' });
    expect(ok).toBe(response);

    fetchMock.mockResolvedValueOnce(new Response('nope', { status: 400 }));
    await expect(agentApi.startWorkflowStream({ workflow_name: 'screening' })).rejects.toThrow();
  });
});
