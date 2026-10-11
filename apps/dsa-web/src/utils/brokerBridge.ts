/**
 * 交易通道桥接层（需求 5：预留与「同花顺」等第三方交易接口的对接能力）
 *
 * 目的：
 *   把「盯盘 / 信号 → 下单」这一步抽象成统一的通道接口，当前只有【模拟盘】可用；
 *   后续接入同花顺（或券商柜台）时，只需实现同一个 `TradeBridge` 接口并注册，
 *   资金管理模块与「自动盯盘 / 自动买卖」无需改动调用方逻辑。
 *
 * 现状：
 *   - `SimulatedTradeBridge`：模拟盘通道（由调用方注入执行器，走 /api/v1/sim，见组件内实现）；
 *   - `TonghuashunBridge`：**占位实现**，尚未对接，调用会返回 not_implemented；
 *   - 通过 `registerTradeBridge` / `getTradeBridge` 做通道注册与查询。
 *
 * 注意：本文件不发起任何网络请求，也不包含任何真实下单逻辑，仅提供契约与占位实现。
 */

export type TradeSide = 'buy' | 'sell';
export type TradeOrderType = 'market' | 'limit';

/** 统一的下单请求（与券商/同花顺字段解耦，具体通道自行做字段映射）。 */
export interface TradeOrderRequest {
  /** 股票代码（裸码或带市场前缀，由通道自行归一） */
  code: string;
  /** 股票名称（用于日志/提醒） */
  name?: string;
  side: TradeSide;
  quantity: number;
  orderType?: TradeOrderType;
  /** 限价单价格（市价单可省略） */
  limitPrice?: number;
  /** 触发/下单原因（信号来源说明） */
  reason?: string;
}

export type TradeOrderStatus =
  | 'accepted'    // 已受理（模拟盘：已落库待撮合）
  | 'filled'      // 已成交
  | 'rejected'    // 被拒
  | 'unsupported' // 通道不支持
  | 'failed';     // 调用失败

export interface TradeOrderResult {
  ok: boolean;
  status: TradeOrderStatus;
  /** 通道侧订单号（模拟盘为本地订单 id 的字符串） */
  channelOrderId?: string;
  /** 成交价（若已知） */
  filledPrice?: number;
  /** 成交数量（若已知） */
  filledQuantity?: number;
  message: string;
  raw?: unknown;
}

/** 通道能力声明：UI 据此决定是否展示「自动盯盘 / 自动买卖」入口。 */
export interface TradeBridgeCapabilities {
  /** 通道标识，如 'simulated' | 'tonghuashun' */
  channel: string;
  /** 展示名 */
  label: string;
  /** 是否支持自动盯盘（信号轮询） */
  supportsAutoWatch: boolean;
  /** 是否支持自动下单（无人值守买卖） */
  supportsAutoTrade: boolean;
  /** 是否需要人工确认后才真正下单 */
  requiresManualConfirm: boolean;
}

/**
 * 交易通道契约。后续对接同花顺时，实现该接口即可。
 * 所有方法均为异步，便于真实通道做 HTTP/SDK 调用。
 */
export interface TradeBridge {
  readonly capabilities: TradeBridgeCapabilities;
  /** 连接/鉴权（模拟盘可空实现） */
  connect(): Promise<boolean>;
  /** 断开连接 */
  disconnect(): Promise<void>;
  /** 下单 */
  placeOrder(request: TradeOrderRequest): Promise<TradeOrderResult>;
  /** 撤单 */
  cancelOrder(channelOrderId: string): Promise<TradeOrderResult>;
  /** 查询单笔委托状态 */
  queryOrder(channelOrderId: string): Promise<TradeOrderResult>;
}

const NOT_IMPLEMENTED_CAPABILITIES: TradeBridgeCapabilities = {
  channel: 'tonghuashun',
  label: '同花顺（预留，未接入）',
  supportsAutoWatch: false,
  supportsAutoTrade: false,
  requiresManualConfirm: true,
};

/**
 * 同花顺通道【占位实现】。
 *
 * 预留说明：真实对接时需在此实现——
 *   1) 连接/登录（同花顺下单接口或券商柜台 API，注意密钥与风控）；
 *   2) `placeOrder` 做字段映射（代码格式、买卖方向、价格类型、数量单位）；
 *   3) `cancelOrder / queryOrder` 复用同一个会话；
 *   4) 断线重连与幂等（用 reason/客户端订单号去重，避免重复下单）。
 * 目前全部返回 `unsupported`，不会产生任何真实交易。
 */
export class TonghuashunBridge implements TradeBridge {
  readonly capabilities: TradeBridgeCapabilities = NOT_IMPLEMENTED_CAPABILITIES;

  async connect(): Promise<boolean> {
    return false;
  }

  async disconnect(): Promise<void> {
    // 预留：关闭会话
  }

  private unsupported(action: string): TradeOrderResult {
    return {
      ok: false,
      status: 'unsupported',
      message: `同花顺通道尚未接入（${action}）——当前请使用模拟盘通道`,
    };
  }

  async placeOrder(): Promise<TradeOrderResult> {
    return this.unsupported('下单');
  }

  async cancelOrder(): Promise<TradeOrderResult> {
    return this.unsupported('撤单');
  }

  async queryOrder(): Promise<TradeOrderResult> {
    return this.unsupported('查单');
  }
}

/** 通道注册表：key = capabilities.channel */
const registry = new Map<string, TradeBridge>();

/** 注册一个交易通道（后续接入同花顺时调用）。 */
export function registerTradeBridge(bridge: TradeBridge): void {
  registry.set(bridge.capabilities.channel, bridge);
}

/** 取得通道；未注册时回退到「同花顺占位通道」，保证 UI 有稳定的能力声明。 */
export function getTradeBridge(channel: string): TradeBridge {
  return registry.get(channel) ?? new TonghuashunBridge();
}

/** 列出已注册通道（用于设置页/调试展示）。 */
export function listTradeBridges(): TradeBridgeCapabilities[] {
  return Array.from(registry.values()).map((bridge) => bridge.capabilities);
}

// 预注册同花顺占位通道，便于 UI 提前展示「预留未接入」状态。
registerTradeBridge(new TonghuashunBridge());

/** 预留通道标识常量，避免调用方硬编码字符串。 */
export const TRADE_CHANNEL_TONGHUASHUN = 'tonghuashun';
export const TRADE_CHANNEL_SIMULATED = 'simulated';
