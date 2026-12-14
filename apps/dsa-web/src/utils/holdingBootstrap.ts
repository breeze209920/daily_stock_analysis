/**
 * 「标记买入 / 新增持仓」后的盯盘数据初始化。
 *
 * 目标：一次 lockStock，持仓卡、盯盘信号池、止盈止损预警、真实账户记账四处
 * 读到的是同一份数据，不再需要用户手动「导入标记买入」或单独设置阈值。
 *
 * 设计约束：
 * - 幂等：规则按名称精确匹配、记账按备注标记匹配，重复调用不会重复建规则/重复记账；
 * - 只预警不交易：止盈止损写 AlertService 的 price_cross 规则，绝不自动卖出；
 * - 全部 best-effort：任何子步骤失败只收集 warning，不抛出，不阻断锁定主流程；
 * - 用户优先：已存在的阈值规则一律保留，不用默认值覆盖用户手工设置。
 */
import { alertsApi } from '../api/alerts';
import { portfolioApi } from '../api/portfolio';
import type { AlertDirection, AlertRuleCreateRequest, AlertRuleItem } from '../types/alerts';
import { formatLocalToday } from './format';

/** 持仓止损/止盈规则的名称前缀（同时作为 upsert 识别键，与 useHoldingsOverview 共用） */
export const HOLDING_STOP_PREFIX = '持仓止损-';
export const HOLDING_TAKE_PREFIX = '持仓止盈-';

/** 锁定后自动建立的默认阈值：止损 -5%、止盈 +10%（用户可随后在卡片上改写） */
export const AUTO_STOP_RATIO = -0.05;
export const AUTO_TAKE_RATIO = 0.10;

/** 自动记账备注标记：用于幂等识别，避免重复 lockStock 时重复记账 */
export const AUTO_TRADE_NOTE_TAG = '[标记买入自动记账]';

export interface HoldingBootstrapResult {
  /** 是否新建了止损规则（已存在用户规则时为 false） */
  stopRuleCreated: boolean;
  takeRuleCreated: boolean;
  /** 是否写入了一笔真实账户买入记账 */
  portfolioTraded: boolean;
  /** 非阻断性的降级说明，供 UI 提示或日志使用 */
  warnings: string[];
}

function rulePrice(base: number, ratio: number): number {
  return Number((base * (1 + ratio)).toFixed(2));
}

function buildRule(code: string, price: number, direction: AlertDirection): AlertRuleCreateRequest {
  return {
    name: `${direction === 'below' ? HOLDING_STOP_PREFIX : HOLDING_TAKE_PREFIX}${code}`,
    targetScope: 'single_symbol',
    target: code,
    alertType: 'price_cross',
    severity: 'critical',
    enabled: true,
    parameters: { direction, price },
  };
}

/**
 * 幂等建立一条持仓预警规则：同名规则已存在（含用户手工设置）则保留，不覆盖。
 */
export async function ensureHoldingRule(
  code: string,
  price: number,
  direction: AlertDirection,
  existing: AlertRuleItem[],
): Promise<boolean> {
  const name = `${direction === 'below' ? HOLDING_STOP_PREFIX : HOLDING_TAKE_PREFIX}${code}`;
  if (existing.some((rule) => rule.name === name)) return false;
  await alertsApi.createRule(buildRule(code, price, direction));
  return true;
}

export interface BootstrapHoldingWatchParams {
  code: string;
  name: string;
  buyPrice: number;
  volume: number;
}

/**
 * 锁定成功后的统一初始化。全部子步骤独立吞错，保证锁定主流程永远成功。
 */
export async function bootstrapHoldingWatch(
  params: BootstrapHoldingWatchParams,
): Promise<HoldingBootstrapResult> {
  const { code, name, buyPrice, volume } = params;
  const result: HoldingBootstrapResult = {
    stopRuleCreated: false,
    takeRuleCreated: false,
    portfolioTraded: false,
    warnings: [],
  };
  if (!code || !(buyPrice > 0) || !(volume > 0)) return result;

  // ---- 1) 止盈止损规则：先读一次已有规则，按名称幂等 ----
  try {
    const listed = await alertsApi.listRules({
      alertType: 'price_cross',
      targetScope: 'single_symbol',
      pageSize: 100,
    });
    const existing = Array.isArray(listed?.items) ? listed.items : [];
    const stopPrice = rulePrice(buyPrice, AUTO_STOP_RATIO);
    const takePrice = rulePrice(buyPrice, AUTO_TAKE_RATIO);
    const [stop, take] = await Promise.all([
      ensureHoldingRule(code, stopPrice, 'below', existing),
      ensureHoldingRule(code, takePrice, 'above', existing),
    ]);
    result.stopRuleCreated = stop;
    result.takeRuleCreated = take;
  } catch (error) {
    result.warnings.push(`止盈止损规则未建立：${error instanceof Error ? error.message : '未知错误'}`);
  }

  // ---- 2) 真实账户记账：active 账户存在则记一笔，按备注幂等 ----
  try {
    const accounts = await portfolioApi.getAccounts(false);
    const account = accounts?.accounts?.find((item) => item.isActive);
    if (!account) {
      result.warnings.push('尚无 active 真实账户，已保留「待导入」，创建账户后可手动导入');
    } else {
      const trades = await portfolioApi.listTrades({
        accountId: account.id,
        symbol: code,
        side: 'buy',
        pageSize: 50,
      });
      const alreadyTracked = (trades?.items ?? []).some(
        (item) => String(item.note ?? '').startsWith(AUTO_TRADE_NOTE_TAG)
          && String(item.symbol ?? '').includes(code),
      );
      if (alreadyTracked) {
        result.warnings.push('真实账户已有该笔自动记账，跳过以免重复');
      } else {
        await portfolioApi.createTrade({
          accountId: account.id,
          symbol: code,
          tradeDate: formatLocalToday(),
          side: 'buy',
          quantity: volume,
          price: buyPrice,
          market: account.market ?? 'cn',
          note: `${AUTO_TRADE_NOTE_TAG} ${name || code}`,
        });
        result.portfolioTraded = true;
      }
    }
  } catch (error) {
    result.warnings.push(`真实账户自动记账未成功：${error instanceof Error ? error.message : '未知错误'}`);
  }

  return result;
}
