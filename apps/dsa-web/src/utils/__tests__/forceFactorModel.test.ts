import { describe, expect, it } from 'vitest';

import type {
  MarketForceIndustry,
  MarketForceStockMetrics,
} from '../../api/marketForceMap';
import {
  FACTOR_DEFINITIONS,
  buildFactorGraph,
  buildFactorModel,
  buildSpatialGrid,
  hitTestSpatialGrid,
} from '../forceFactorModel';

function industry(code: string, name: string, changePct: number): MarketForceIndustry {
  return {
    code,
    name,
    level: 1,
    metrics: {
      memberCount: 20,
      changePct,
      amountYi: 1200 + changePct * 40,
      volumeRatio: 1.2,
      mainNetInflowYi: changePct * 12,
      hotMoneyCount: 2,
      institutionCoverage: 8,
      fundamentalScore: 62 + changePct,
      nextDayProbabilityPct: 55 + changePct,
      predChangePct: changePct * 0.4,
    },
    children: [
      {
        code: `${code}-1`,
        name: `${name}子行业`,
        level: 2,
        parentCode: code,
        metrics: {
          memberCount: 20,
          changePct,
          amountYi: 800,
          mainNetInflowYi: changePct * 8,
        },
        members: Array.from({ length: 600 }, (_, index) => `${code}${String(index).padStart(3, '0')}`),
      },
    ],
  };
}

function fixture(): {
  industries: MarketForceIndustry[];
  stocks: Record<string, MarketForceStockMetrics>;
} {
  const industries = [
    industry('801010.SI', '农林牧渔', 1.4),
    industry('801080.SI', '电子', -0.6),
  ];
  const stocks: Record<string, MarketForceStockMetrics> = {};
  for (const parent of industries) {
    for (const code of parent.children?.[0]?.members || []) {
      stocks[code] = {
        code,
        name: `标的${code.slice(-3)}`,
        changePct: code.endsWith('0') ? 1.8 : -1.1,
        amountYi: 30 + Number(code.slice(-2)),
        compositeScore: 56,
      };
    }
  }
  return { industries, stocks };
}

describe('force factor model', () => {
  it('keeps factor weights normalized and decomposes the score', () => {
    const { industries } = fixture();
    const model = buildFactorModel(industries);
    const weightSum = FACTOR_DEFINITIONS.reduce((sum, factor) => sum + factor.weight, 0);

    expect(weightSum).toBeCloseTo(1, 8);
    expect(model.associationCoverage).toBe(1);
    for (const row of model.rows) {
      const contribution = row.factors.reduce(
        (sum, factor) => sum + factor.contribution,
        0,
      );
      expect(contribution).toBeCloseTo(row.score - 50, 5);
    }
  });

  it('covers every factor-to-industry association', () => {
    const { industries, stocks } = fixture();
    const model = buildFactorModel(industries);
    const graph = buildFactorGraph(industries, stocks, model, 1000);

    expect(graph.nodes.length).toBeGreaterThanOrEqual(1000);
    expect(graph.associatedFactorPairs).toBe(
      FACTOR_DEFINITIONS.length * industries.length,
    );
    expect(graph.expectedFactorPairs).toBe(
      FACTOR_DEFINITIONS.length * industries.length,
    );
    expect(graph.associationCoverage).toBe(1);
  });

  it('uses a spatial grid for constant-time hover lookup on large graphs', () => {
    const { industries, stocks } = fixture();
    const model = buildFactorModel(industries);
    const graph = buildFactorGraph(industries, stocks, model, 1000);
    const grid = buildSpatialGrid(graph.nodes);
    const target = graph.nodes.find((node) => node.kind === 'stock');

    expect(target).toBeTruthy();
    const hit = hitTestSpatialGrid(grid, target!.x, target!.y, 1);
    expect(hit?.id).toBe(target!.id);
  });

  it('builds the 1000+ node factor graph inside the interaction budget', () => {
    const { industries, stocks } = fixture();
    const model = buildFactorModel(industries);
    const started = performance.now();
    const graph = buildFactorGraph(industries, stocks, model, 1000);
    const elapsed = performance.now() - started;
    console.info(`FACTOR_GRAPH_BUILD_MS=${elapsed.toFixed(2)} NODES=${graph.nodes.length}`);
    expect(graph.nodes.length).toBeGreaterThanOrEqual(1000);
    expect(elapsed).toBeLessThan(300);
  });
});
