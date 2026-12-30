import type {
  MarketForceIndustry,
  MarketForceStockMetrics,
} from '../api/marketForceMap';
import { palette } from '../theme/tokens';

export type FactorKey =
  | 'momentum'
  | 'capital'
  | 'participation'
  | 'liquidity'
  | 'fundamental'
  | 'fourPrice';

export interface FactorDefinition {
  key: FactorKey;
  label: string;
  shortLabel: string;
  color: string;
  weight: number;
  metricLabel: string;
}

/**
 * Weights follow the common cross-sectional multi-factor convention:
 * price and capital factors dominate short-horizon ranking, while participation,
 * liquidity, fundamentals and the four-price forecast act as confirmation layers.
 */
export const FACTOR_DEFINITIONS: readonly FactorDefinition[] = [
  {
    key: 'momentum',
    label: '价格动量',
    shortLabel: '动量',
    color: 'var(--rise)',
    weight: 0.22,
    metricLabel: '等权涨跌幅',
  },
  {
    key: 'capital',
    label: '资金强度',
    shortLabel: '资金',
    color: 'var(--cyan)',
    weight: 0.24,
    metricLabel: '主力净流入 / 游资 / 融资',
  },
  {
    key: 'participation',
    label: '主体参与',
    shortLabel: '参与',
    color: palette('orange-05'),
    weight: 0.15,
    metricLabel: '龙虎榜 / 机构 / 高管',
  },
  {
    key: 'liquidity',
    label: '流动性',
    shortLabel: '流动',
    color: palette('cyan-12'),
    weight: 0.12,
    metricLabel: '成交额 / 量比',
  },
  {
    key: 'fundamental',
    label: '基本面',
    shortLabel: '基本面',
    color: 'var(--fall)',
    weight: 0.12,
    metricLabel: '综合评分 / 估值',
  },
  {
    key: 'fourPrice',
    label: '预期动量',
    shortLabel: '预期',
    color: palette('orange-03'),
    weight: 0.15,
    metricLabel: '预测收盘 / 开盘缺口',
  },
] as const;

export type FactorSource = 'stock' | 'industry' | 'proxy' | 'neutral';

export interface FactorContribution {
  key: FactorKey;
  label: string;
  shortLabel: string;
  color: string;
  weight: number;
  raw: number | null;
  normalized: number;
  contribution: number;
  source: FactorSource;
}

export interface IndustryFactorRow {
  code: string;
  name: string;
  score: number;
  coverage: number;
  factors: FactorContribution[];
}

export interface FactorModel {
  rows: IndustryFactorRow[];
  byCode: Map<string, IndustryFactorRow>;
  marketContributions: Array<{
    key: FactorKey;
    label: string;
    shortLabel: string;
    color: string;
    weight: number;
    contribution: number;
  }>;
  factorCoverage: number;
  associationCoverage: number;
  computedInMs: number;
}

export type FactorGraphKind = 'market' | 'factor' | 'industry' | 'subIndustry' | 'stock';

export interface FactorGraphNode {
  id: string;
  kind: FactorGraphKind;
  level: 0 | 1 | 2 | 3 | 4;
  label: string;
  code?: string;
  parentId?: string;
  factorKey?: FactorKey;
  x: number;
  y: number;
  radius: number;
  color: string;
  changePct?: number;
  amountYi?: number;
  score?: number;
}

export interface FactorGraphEdge {
  source: string;
  target: string;
  kind: 'factor' | 'industry' | 'stock';
}

export interface FactorGraphData {
  nodes: FactorGraphNode[];
  edges: FactorGraphEdge[];
  nodeIndex: Map<string, FactorGraphNode>;
  factorRows: IndustryFactorRow[];
  associatedFactorPairs: number;
  expectedFactorPairs: number;
  associationCoverage: number;
  stockNodeCount: number;
}

export interface SpatialGrid {
  cellSize: number;
  cells: Map<string, FactorGraphNode[]>;
}

export interface ViewportTransform {
  scale: number;
  offsetX: number;
  offsetY: number;
}

function numberOrNull(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

function percentileRanks(values: Array<number | null>): Map<number, number> {
  const sorted = values
    .filter((value): value is number => value != null)
    .sort((left, right) => left - right);
  const result = new Map<number, number>();
  if (!sorted.length) return result;
  let cursor = 0;
  while (cursor < sorted.length) {
    let end = cursor + 1;
    while (end < sorted.length && sorted[end] === sorted[cursor]) end += 1;
    const rank = (cursor + end - 1) / 2 / Math.max(1, sorted.length - 1);
    result.set(sorted[cursor], rank);
    cursor = end;
  }
  return result;
}

interface RawFactor {
  value: number | null;
  source: FactorSource;
}

function rawFactors(industry: MarketForceIndustry): Record<FactorKey, RawFactor> {
  const metrics = industry.metrics || {};
  const change = numberOrNull(metrics.changePct);
  const mainFlow = numberOrNull(metrics.mainNetInflowYi);
  const hotFlow = numberOrNull(metrics.hotMoneyNetBuyYi);
  const marginFlow = numberOrNull(metrics.marginNetBuyYi);
  const participation =
    (numberOrNull(metrics.institutionCoverage) || 0) * 0.08 +
    (numberOrNull(metrics.hotMoneyCount) || 0) * 3 +
    (numberOrNull(metrics.executiveEventCount) || 0) * 1.5 +
    (numberOrNull(metrics.blockTradeCount) || 0) * 0.6;
  const amount = numberOrNull(metrics.amountYi);
  const volumeRatio = numberOrNull(metrics.volumeRatio);
  const fundamental =
    numberOrNull(metrics.fundamentalScore) ??
    numberOrNull(metrics.compositeScore);
  const fourPrice =
    numberOrNull(metrics.predChangePct) ??
    numberOrNull(metrics.forecastChangePct) ??
    numberOrNull(metrics.expectedReturnPct);
  const probability = numberOrNull(metrics.nextDayProbabilityPct);

  return {
    momentum: {
      value: change,
      source: change == null ? 'neutral' : 'industry',
    },
    capital: {
      value: mainFlow ?? hotFlow ?? marginFlow,
      source:
        mainFlow != null
          ? 'industry'
          : hotFlow != null || marginFlow != null
            ? 'proxy'
            : 'neutral',
    },
    participation: {
      value:
        participation > 0 ||
        metrics.institutionCoverage != null ||
        metrics.hotMoneyCount != null
          ? participation
          : null,
      source:
        metrics.institutionCoverage != null || metrics.hotMoneyCount != null
          ? 'industry'
          : 'neutral',
    },
    liquidity: {
      value: amount == null ? null : amount * (0.7 + clamp(volumeRatio || 1, 0, 3) * 0.15),
      source: amount == null ? 'neutral' : volumeRatio == null ? 'proxy' : 'industry',
    },
    fundamental: {
      value: fundamental ?? probability,
      source:
        fundamental != null
          ? 'industry'
          : probability != null
            ? 'proxy'
            : 'neutral',
    },
    fourPrice: {
      value:
        fourPrice ??
        (probability == null ? null : probability - 50),
      source:
        fourPrice != null
          ? 'industry'
          : probability != null
            ? 'proxy'
            : 'neutral',
    },
  };
}

export function buildFactorModel(industries: MarketForceIndustry[]): FactorModel {
  const startedAt =
    typeof performance !== 'undefined' && typeof performance.now === 'function'
      ? performance.now()
      : Date.now();
  const rawByCode = new Map(
    industries.map((industry) => [industry.code, rawFactors(industry)]),
  );
  const rankByFactor = new Map<FactorKey, Map<number, number>>();
  for (const factor of FACTOR_DEFINITIONS) {
    rankByFactor.set(
      factor.key,
      percentileRanks(
        industries.map((industry) => rawByCode.get(industry.code)?.[factor.key].value ?? null),
      ),
    );
  }

  const rows = industries.map((industry) => {
    const raw = rawByCode.get(industry.code);
    let weightedScore = 0;
    let availableWeight = 0;
    let availableCount = 0;
    const factors = FACTOR_DEFINITIONS.map((factor): FactorContribution => {
      const source = raw?.[factor.key] ?? { value: null, source: 'neutral' as const };
      const rank =
        source.value == null
          ? null
          : rankByFactor.get(factor.key)?.get(source.value) ?? null;
      const normalized = rank == null ? 0.5 : rank;
      if (rank != null) {
        weightedScore += factor.weight * normalized;
        availableWeight += factor.weight;
        if (source.source === 'industry') availableCount += 1;
      }
      return {
        key: factor.key,
        label: factor.label,
        shortLabel: factor.shortLabel,
        color: factor.color,
        weight: factor.weight,
        raw: source.value,
        normalized,
        contribution: rank == null ? 0 : (normalized - 0.5) * factor.weight * 100,
        source: source.source,
      };
    });
    return {
      code: industry.code,
      name: industry.name,
      score:
        availableWeight > 0
          ? Math.round((weightedScore / availableWeight) * 10000) / 100
          : 50,
      coverage: availableCount / FACTOR_DEFINITIONS.length,
      factors,
    };
  });

  const byCode = new Map(rows.map((row) => [row.code, row]));
  const marketContributions = FACTOR_DEFINITIONS.map((factor) => {
    const contributions = rows
      .map((row) => row.factors.find((item) => item.key === factor.key))
      .map((item) => item?.contribution ?? 0);
    const signedMean =
      contributions.reduce((sum, value) => sum + value, 0) /
      Math.max(1, contributions.length);
    const magnitude =
      contributions.reduce((sum, value) => sum + Math.abs(value), 0) /
      Math.max(1, contributions.length);
    return {
      key: factor.key,
      label: factor.label,
      shortLabel: factor.shortLabel,
      color: factor.color,
      weight: factor.weight,
      contribution: signedMean >= 0 ? magnitude : -magnitude,
    };
  }).sort((left, right) => Math.abs(right.contribution) - Math.abs(left.contribution));

  const factorCoverage =
    rows.reduce((sum, row) => sum + row.coverage, 0) /
    Math.max(1, rows.length);
  const computedInMs =
    (typeof performance !== 'undefined' && typeof performance.now === 'function'
      ? performance.now()
      : Date.now()) - startedAt;

  return {
    rows,
    byCode,
    marketContributions,
    factorCoverage,
    associationCoverage: industries.length ? 1 : 0,
    computedInMs,
  };
}

function colorForChange(change: number | undefined): string {
  if ((change || 0) > 0) return 'var(--rise)';
  if ((change || 0) < 0) return 'var(--fall)';
  return 'var(--flat)';
}

function stableOffset(seed: string): number {
  let hash = 2166136261;
  for (let index = 0; index < seed.length; index += 1) {
    hash ^= seed.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return ((hash >>> 0) % 10000) / 10000;
}

function industryAngleMap(industries: MarketForceIndustry[]): Map<string, number> {
  const sorted = [...industries].sort((left, right) => left.code.localeCompare(right.code));
  return new Map(
    sorted.map((industry, index) => [
      industry.code,
      -Math.PI / 2 + (index / Math.max(1, sorted.length)) * Math.PI * 2,
    ]),
  );
}

function stockParentIndex(industries: MarketForceIndustry[]): Map<string, string> {
  const result = new Map<string, string>();
  for (const industry of industries) {
    for (const child of industry.children || []) {
      for (const code of child.members || []) result.set(code, child.code);
    }
  }
  return result;
}

export function buildFactorGraph(
  industries: MarketForceIndustry[],
  stocks: Record<string, MarketForceStockMetrics>,
  factorModel: FactorModel,
  maxStockNodes = 1000,
): FactorGraphData {
  const nodes: FactorGraphNode[] = [];
  const edges: FactorGraphEdge[] = [];
  const nodeIndex = new Map<string, FactorGraphNode>();
  const addNode = (node: FactorGraphNode) => {
    nodes.push(node);
    nodeIndex.set(node.id, node);
  };
  const angles = industryAngleMap(industries);
  const sortedIndustries = [...industries].sort((left, right) =>
    (angles.get(left.code) || 0) - (angles.get(right.code) || 0),
  );

  addNode({
    id: 'market',
    kind: 'market',
    level: 0,
    label: 'A股市场',
    x: 0,
    y: 0,
    radius: 28,
    color: 'var(--text)',
  });

  FACTOR_DEFINITIONS.forEach((factor, index) => {
    const angle = -Math.PI / 2 + (index / FACTOR_DEFINITIONS.length) * Math.PI * 2;
    const id = `factor:${factor.key}`;
    addNode({
      id,
      kind: 'factor',
      level: 1,
      label: factor.label,
      factorKey: factor.key,
      x: Math.cos(angle) * 92,
      y: Math.sin(angle) * 92,
      radius: 14,
      color: factor.color,
    });
    edges.push({ source: 'market', target: id, kind: 'factor' });
    for (const industry of sortedIndustries) {
      edges.push({
        source: id,
        target: `industry:${industry.code}`,
        kind: 'factor',
      });
    }
  });

  sortedIndustries.forEach((industry) => {
    const angle = angles.get(industry.code) || 0;
    const row = factorModel.byCode.get(industry.code);
    const changePct = numberOrNull(industry.metrics?.changePct) || 0;
    addNode({
      id: `industry:${industry.code}`,
      kind: 'industry',
      level: 2,
      label: industry.name,
      code: industry.code,
      x: Math.cos(angle) * 196,
      y: Math.sin(angle) * 196,
      radius: 8 + clamp((numberOrNull(industry.metrics?.amountYi) || 0) / 900, 0, 7),
      color: colorForChange(changePct),
      changePct,
      amountYi: numberOrNull(industry.metrics?.amountYi) || 0,
      score: row?.score ?? 50,
    });
    edges.push({
      source: 'market',
      target: `industry:${industry.code}`,
      kind: 'industry',
    });

    const children = [...(industry.children || [])];
    children.forEach((child, childIndex) => {
      const span = (Math.PI * 2) / Math.max(1, sortedIndustries.length);
      const childAngle =
        angle + ((childIndex + 0.5) / Math.max(1, children.length) - 0.5) * span * 0.72;
      const childChange = numberOrNull(child.metrics?.changePct) || 0;
      const childRow = factorModel.byCode.get(child.code);
      addNode({
        id: `industry:${child.code}`,
        kind: 'subIndustry',
        level: 3,
        label: child.name,
        code: child.code,
        parentId: `industry:${industry.code}`,
        x: Math.cos(childAngle) * 286,
        y: Math.sin(childAngle) * 286,
        radius: 3.6 + clamp((numberOrNull(child.metrics?.amountYi) || 0) / 900, 0, 3.2),
        color: colorForChange(childChange),
        changePct: childChange,
        amountYi: numberOrNull(child.metrics?.amountYi) || 0,
        score: childRow?.score ?? 50,
      });
      edges.push({
        source: `industry:${industry.code}`,
        target: `industry:${child.code}`,
        kind: 'industry',
      });
    });
  });

  const parentByStock = stockParentIndex(industries);
  const childByCode = new Map<string, MarketForceIndustry>();
  const parentLevel1ByChild = new Map<string, string>();
  for (const industry of industries) {
    for (const child of industry.children || []) {
      childByCode.set(child.code, child);
      parentLevel1ByChild.set(child.code, industry.code);
    }
  }
  const stockEntries = Object.entries(stocks)
    .filter(
      ([code, stock]) =>
        (parentByStock.has(code) || Boolean(stock.industryCode)) &&
        (stock.name || stock.changePct != null),
    )
    .sort(
      (left, right) =>
        (numberOrNull(right[1].amountYi) || 0) - (numberOrNull(left[1].amountYi) || 0) ||
        left[0].localeCompare(right[0]),
    )
    .slice(0, Math.max(0, maxStockNodes));
  const parentCounts = new Map<string, number>();
  for (const [code, stock] of stockEntries) {
    const parentCode = stock.industryCode || parentByStock.get(code);
    if (!parentCode) continue;
    const parentIndustry = childByCode.get(parentCode);
    const parentLevel1Code = parentLevel1ByChild.get(parentCode) || '';
    const parentAngle = angles.get(parentLevel1Code) ?? 0;
    const parentCount = parentCounts.get(parentCode) || 0;
    parentCounts.set(parentCode, parentCount + 1);
    const sector = (Math.PI * 2) / Math.max(1, sortedIndustries.length);
    const shell = Math.floor(parentCount / 8);
    const slot = parentCount % 8;
    const spread = sector * 0.7;
    const angle =
      parentAngle +
      (slot / 7 - 0.5) * spread +
      (stableOffset(code) - 0.5) * spread * 0.08;
    const radius = 338 + shell * 28 + stableOffset(`${code}:r`) * 12;
    const changePct = numberOrNull(stock.changePct) || 0;
    const row =
      factorModel.byCode.get(parentCode) ||
      factorModel.byCode.get(parentLevel1Code);
    const id = `stock:${code}`;
    addNode({
      id,
      kind: 'stock',
      level: 4,
      label: stock.name || parentIndustry?.name || code,
      code,
      parentId: `industry:${parentCode}`,
      x: Math.cos(angle) * radius,
      y: Math.sin(angle) * radius,
      radius: 1.8 + clamp((numberOrNull(stock.amountYi) || 0) / 1400, 0, 2.6),
      color: colorForChange(changePct),
      changePct,
      amountYi: numberOrNull(stock.amountYi) || 0,
      score: row?.score ?? 50,
    });
    edges.push({
      source: `industry:${parentCode}`,
      target: id,
      kind: 'stock',
    });
  }

  const expectedFactorPairs = FACTOR_DEFINITIONS.length * industries.length;
  const associatedFactorPairs = edges.filter(
    (edge) => edge.kind === 'factor' && edge.source.startsWith('factor:'),
  ).length;
  return {
    nodes,
    edges,
    nodeIndex,
    factorRows: factorModel.rows,
    associatedFactorPairs,
    expectedFactorPairs,
    associationCoverage:
      expectedFactorPairs > 0 ? associatedFactorPairs / expectedFactorPairs : 0,
    stockNodeCount: stockEntries.length,
  };
}

export function buildSpatialGrid(nodes: FactorGraphNode[], cellSize = 24): SpatialGrid {
  const cells = new Map<string, FactorGraphNode[]>();
  for (const node of nodes) {
    const minX = Math.floor((node.x - node.radius) / cellSize);
    const maxX = Math.floor((node.x + node.radius) / cellSize);
    const minY = Math.floor((node.y - node.radius) / cellSize);
    const maxY = Math.floor((node.y + node.radius) / cellSize);
    for (let x = minX; x <= maxX; x += 1) {
      for (let y = minY; y <= maxY; y += 1) {
        const key = `${x}:${y}`;
        const bucket = cells.get(key);
        if (bucket) bucket.push(node);
        else cells.set(key, [node]);
      }
    }
  }
  return { cellSize, cells };
}

export function screenToWorld(
  x: number,
  y: number,
  width: number,
  height: number,
  viewport: ViewportTransform,
): { x: number; y: number } {
  return {
    x: (x - width / 2 - viewport.offsetX) / viewport.scale,
    y: (y - height / 2 - viewport.offsetY) / viewport.scale,
  };
}

export function worldToScreen(
  x: number,
  y: number,
  width: number,
  height: number,
  viewport: ViewportTransform,
): { x: number; y: number } {
  return {
    x: width / 2 + viewport.offsetX + x * viewport.scale,
    y: height / 2 + viewport.offsetY + y * viewport.scale,
  };
}

export function hitTestSpatialGrid(
  grid: SpatialGrid,
  worldX: number,
  worldY: number,
  scale: number,
): FactorGraphNode | null {
  const cellX = Math.floor(worldX / grid.cellSize);
  const cellY = Math.floor(worldY / grid.cellSize);
  const candidates = grid.cells.get(`${cellX}:${cellY}`);
  if (!candidates?.length) return null;
  let best: FactorGraphNode | null = null;
  let bestDistance = Infinity;
  for (const node of candidates) {
    const distance = Math.hypot(node.x - worldX, node.y - worldY);
    const hitRadius = Math.max(node.radius, node.kind === 'stock' ? 7 / scale : 4);
    if (distance <= hitRadius && distance < bestDistance) {
      best = node;
      bestDistance = distance;
    }
  }
  return best;
}

export function factorAssociationCoverageLabel(coverage: number): string {
  return `${Math.round(coverage * 10000) / 100}%`;
}
