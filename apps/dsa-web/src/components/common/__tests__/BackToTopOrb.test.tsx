import { act, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { BackToTopOrb } from '../BackToTopOrb';

const flushRaf = () =>
  act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 32));
  });

const hosts: HTMLDivElement[] = [];

const setup = (threshold = 400) => {
  const host = document.createElement('div');
  const scrollTo = vi.fn();
  host.scrollTo = scrollTo as unknown as typeof host.scrollTo;
  document.body.appendChild(host);
  hosts.push(host);
  const ref = { current: host };

  render(<BackToTopOrb scrollRef={ref} threshold={threshold} testId="orb" />);

  return { host, scrollTo };
};

afterEach(() => {
  hosts.forEach((host) => host.remove());
  hosts.length = 0;
});

describe('BackToTopOrb', () => {
  it('初始在顶部时保持隐藏', () => {
    setup();
    const orb = screen.getByTestId('orb');
    expect(orb.getAttribute('aria-hidden')).toBe('true');
    expect(orb.getAttribute('tabindex')).toBe('-1');
  });

  it('滚动超过阈值后从左侧滑入显示', async () => {
    const { host } = setup();
    host.scrollTop = 600;
    act(() => {
      host.dispatchEvent(new Event('scroll'));
    });
    await flushRaf();

    const orb = screen.getByTestId('orb');
    expect(orb.getAttribute('aria-hidden')).toBe('false');
    expect(orb.className).toContain('translate-x-0');
    expect(orb.className).not.toContain('pointer-events-none');
  });

  it('阈值以内的滚动不会显示', async () => {
    const { host } = setup();
    host.scrollTop = 200;
    act(() => {
      host.dispatchEvent(new Event('scroll'));
    });
    await flushRaf();

    expect(screen.getByTestId('orb').getAttribute('aria-hidden')).toBe('true');
  });

  it('点击后平滑滚动回顶部', async () => {
    const { host, scrollTo } = setup();
    host.scrollTop = 1200;
    act(() => {
      host.dispatchEvent(new Event('scroll'));
    });
    await flushRaf();

    act(() => {
      screen.getByTestId('orb').click();
    });

    expect(scrollTo).toHaveBeenCalledWith({ top: 0, behavior: 'smooth' });
  });

  it('滚动回顶部区域后自动滑出隐藏', async () => {
    const { host } = setup();
    host.scrollTop = 900;
    act(() => {
      host.dispatchEvent(new Event('scroll'));
    });
    await flushRaf();
    expect(screen.getByTestId('orb').getAttribute('aria-hidden')).toBe('false');

    host.scrollTop = 0;
    act(() => {
      host.dispatchEvent(new Event('scroll'));
    });
    await flushRaf();

    const orb = screen.getByTestId('orb');
    expect(orb.getAttribute('aria-hidden')).toBe('true');
    expect(orb.className).toContain('-translate-x-[150%]');
  });
});
