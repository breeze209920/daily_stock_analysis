import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { MarketReviewDashboard } from '../MarketReviewDashboard';

/**
 * 市场情绪仪表盘的指针几何回归。
 *
 * 几何约定：画布 112×72、圆心 (56,56)、半径 40，弧从 210°（左下）沿角度递增方向
 * 经顶部画到 330°（右下），共 120°。
 *
 * 修复前的 bug：角度按 240° 量表算（`210 - score/100*240`），而实际只画 120° 弧，
 * score=47 会得到 97.2°（指向正下方）→ 指针 (51.7, 89.7) 超出 72 的画布高度，
 * 表现就是「指针不在圈中」，进度弧端点 (51.0, 95.7) 也被裁掉。
 */
const CX = 56;
const CY = 56;
const R = 40;
const W = 112;
const H = 72;

const readGauge = (score?: number) => {
  const { container, unmount } = render(<MarketReviewDashboard sentimentScore={score} />);
  const marker = container.querySelector('[data-testid="sentiment-gauge-marker"]');
  expect(marker).not.toBeNull();
  // 只取仪表盘这个 svg 内的 path，避免把图标（lucide 也渲染 path）算进来
  const svg = marker!.parentElement as unknown as HTMLElement;
  const paths = Array.from(svg.querySelectorAll('path')).map((p) => p.getAttribute('d') ?? '');
  const x = Number(marker!.getAttribute('cx'));
  const y = Number(marker!.getAttribute('cy'));
  unmount();
  return { x, y, track: paths[0] ?? '', progress: paths[1] ?? '' };
};

const angleOf = (x: number, y: number) => {
  const deg = (Math.atan2(y - CY, x - CX) * 180) / Math.PI;
  return ((deg % 360) + 360) % 360;
};

const ends = (d: string) => {
  const n = (d.match(/-?\d+(?:\.\d+)?/g) ?? []).map(Number);
  return {
    first: [n[0], n[1]] as const,
    last: [n[n.length - 2], n[n.length - 1]] as const,
  };
};

describe('MarketReviewDashboard 市场情绪仪表盘指针', () => {
  it('47 分时指针在环线上（到圆心距离 = 半径 40），且落在 112×72 画布内', () => {
    const { x, y } = readGauge(47);
    expect(Math.hypot(x - CX, y - CY)).toBeCloseTo(R, 1);
    expect(x).toBeGreaterThanOrEqual(0);
    expect(x).toBeLessThanOrEqual(W);
    expect(y).toBeGreaterThanOrEqual(0);
    expect(y).toBeLessThanOrEqual(H);
  });

  it('分数映射到 210°→330°：0 分在左下、47 分越过顶部、100 分在右下', () => {
    const a0 = readGauge(0);
    const a47 = readGauge(47);
    const a100 = readGauge(100);
    expect(angleOf(a0.x, a0.y)).toBeCloseTo(210, 0);
    expect(angleOf(a47.x, a47.y)).toBeCloseTo(266.4, 0);
    expect(angleOf(a100.x, a100.y)).toBeCloseTo(330, 0);
  });

  it('背景环与进度弧端点都在画布内，且圆弧标志一致（A 40 40 0 0 1）', () => {
    const { track, progress } = readGauge(47);
    for (const d of [track, progress]) {
      expect(d).toContain('A 40 40 0 0 1');
      const { first, last } = ends(d);
      for (const [x, y] of [first, last]) {
        expect(x).toBeGreaterThanOrEqual(0);
        expect(x).toBeLessThanOrEqual(W);
        expect(y).toBeGreaterThanOrEqual(0);
        expect(y).toBeLessThanOrEqual(H);
      }
    }
  });

  it('全球市场联动：列宽自适应（auto-fit），不再写死列数留空档', () => {
    const { container } = render(
      <MarketReviewDashboard
        indexGroups={[
          { region: 'us', label: '隔夜美股', avg_change_pct: -1.03, indices: [{ code: 'SPX', name: '标普500指数', change_pct: 0.08 }] },
          { region: 'kr', label: '韩国股市', avg_change_pct: 1.38, indices: [{ code: 'KOSPI', name: 'KOSPI', change_pct: 1.65 }] },
          { region: 'hk', label: '港股', avg_change_pct: 0.97, indices: [{ code: 'HSI', name: '恒生指数', change_pct: 1.18 }] },
          { region: 'jp', label: '日股', avg_change_pct: 1.38, indices: [{ code: 'N225', name: '日经225', change_pct: 1.38 }] },
          { region: 'eu', label: '欧洲股市', avg_change_pct: -0.06, indices: [{ code: 'DAX', name: '德国DAX', change_pct: 0.02 }] },
        ] as unknown as never}
      />,
    );

    const row = container.querySelector('[data-testid="global-market-row"]');
    expect(row).not.toBeNull();
    const cls = (row as HTMLElement).className;

    // 自适应：按容器宽度决定列数，每列至少 9rem、再等分剩余宽度
    expect(cls).toContain('auto-fit');
    expect(cls).toContain('minmax(9rem,1fr)');
    // 不再写死列数（写死 6 列时 5 个市场会空出一列并被压窄）
    expect(cls).not.toContain('grid-cols-6');
    expect(cls).not.toContain('sm:grid-cols-3');
    // 五个市场各一张卡
    expect((row as HTMLElement).children.length).toBe(5);
  });

  it('指数名截断生效：所有 truncate 的文本节点都必须同时带 min-w-0（行内 flex 不收缩会让长名撑破窄卡）', () => {
    const indexReview = {
      title: '大盘复盘（技术面）',
      summary: '测试摘要',
      indices: [
        {
          code: 'sh000001',
          name: '上证指数',
          close: 3842.2,
          change_pct: 0.31,
          trend: '震荡整理',
          trend_label: '震荡整理',
          ma_alignment: 'MA5>MA10',
          ma5: 1, ma10: 1, ma20: 1,
          macd_dif: 0, macd_dea: 0, macd_bar: 0,
          support_levels: [3800], resistance_levels: [3900],
          signal_score: 40,
          summary: '测试',
        },
      ],
      sector_rotation: {},
    };

    const { container } = render(
      <MarketReviewDashboard
        indexReview={indexReview as unknown as never}
        indexGroups={[
          {
            region: 'us',
            label: '隔夜美股',
            avg_change_pct: -1.03,
            indices: [
              { code: 'SPX', name: '标普500指数', change_pct: 0.08 },
              { code: 'IXIC', name: '纳斯达克综合指数', change_pct: -0.6 },
            ],
          },
        ] as unknown as never}
      />,
    );

    const truncated = Array.from(container.querySelectorAll('span')).filter(
      (s) => String(s.className).indexOf('truncate') >= 0,
    );
    // 至少覆盖「全球市场联动」的组名/指数名与「A股三大指数」的指数名
    expect(truncated.length).toBeGreaterThanOrEqual(3);
    // flex 子项默认 min-width:auto 不会收缩，只写 truncate 是无效的，必须再配 min-w-0
    truncated.forEach((s) => {
      expect(String(s.className)).toContain('min-w-0');
    });
  });
});
