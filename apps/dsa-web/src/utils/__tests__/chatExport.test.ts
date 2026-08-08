import { afterEach, describe, expect, it, vi } from 'vitest';
import { downloadSession, formatSessionAsMarkdown } from '../chatExport';
import type { Message } from '../../stores/agentChatStore';

const baseMsg = (partial: Partial<Message>): Message => ({
  id: 'm1',
  role: 'user',
  content: '你好',
  createdAt: Date.now(),
  ...partial,
}) as Message;

describe('chatExport', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('formats user and assistant messages as markdown', () => {
    const md = formatSessionAsMarkdown([
      baseMsg({ role: 'user', content: '问股：茅台' }),
      baseMsg({ role: 'assistant', content: '建议持有' }),
    ]);

    expect(md).toContain('# 问股会话');
    expect(md).toContain('## 用户');
    expect(md).toContain('问股：茅台');
    expect(md).toContain('## AI');
    expect(md).toContain('建议持有');
  });

  it('appends skill name to assistant heading', () => {
    const md = formatSessionAsMarkdown([
      baseMsg({ role: 'assistant', content: '做T建议', skillName: 'T0 做T策略' }),
    ]);

    expect(md).toContain('## AI (T0 做T策略)');
  });

  it('downloads session as a markdown file', () => {
    const createUrl = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:mock');
    const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

    downloadSession([baseMsg({ role: 'user', content: '内容' })]);

    expect(createUrl).toHaveBeenCalled();
    expect(revoke).toHaveBeenCalled();
    expect(clickSpy).toHaveBeenCalled();
  });
});
