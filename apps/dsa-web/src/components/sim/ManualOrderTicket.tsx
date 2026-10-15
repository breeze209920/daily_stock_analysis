/**
 * 人工下单票（Order Ticket）
 *
 * 相比旧的内联表单，补齐了：
 *  - 标的：代码/名称模糊匹配与自动补全（复用全局 StockAutocomplete）
 *  - 委托类型：市价/限价 + **后端同源的智能推荐**（可一键采用）
 *  - 数量：手动输入 + 100/200/500/1000 快选 + **全仓/半仓**（按可用资金或持仓折算，自动对齐整手）
 *  - 限价：仅限价单显示且必填
 *  - 理由：可选
 *  - 校验与提示：本地校验 + 后端 advice（合法性错误/风险提示分开呈现）
 *
 * 提交仍走面板既有的「二次确认 → createOrder」链路：本组件只负责把表单变成
 * 合法 payload 并交给 onSubmit，不直接落单（避免与人工撤销/留痕链路分叉）。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, Check, Info, Loader2, Sparkles } from 'lucide-react';

import { StockAutocomplete } from '../StockAutocomplete/StockAutocomplete';
import { Button } from '../common/Button';
import { Input } from '../common/Input';
import { Select } from '../common/Select';
import { simApi, type SimOrderAdvice } from '../../api/sim';
import type { SimPosition } from '../../types/sim';

export const QUANTITY_PRESETS = [100, 200, 500, 1000];
const DEFAULT_LOT_SIZE = 100;
/** 输入停顿多久后请求建议（避免逐字符打接口） */
const ADVICE_DEBOUNCE_MS = 350;

export interface ManualOrderTicketProps {
  accountId: number;
  symbol: string;
  onSymbolChange: (value: string) => void;
  side: 'buy' | 'sell';
  onSideChange: (value: 'buy' | 'sell') => void;
  orderType: 'market' | 'limit';
  onOrderTypeChange: (value: 'market' | 'limit') => void;
  quantity: string;
  onQuantityChange: (value: string) => void;
  limitPrice: string;
  onLimitPriceChange: (value: string) => void;
  reason: string;
  onReasonChange: (value: string) => void;
  positions: SimPosition[];
  /** 账户可用资金（缺省时组件自行拉取账户） */
  availableCash?: number;
  /** 提交（由父组件弹二次确认并落单） */
  onSubmit: () => void;
  /** 父组件保留的其余操作（如「撮合挂单」、账户与说明文案） */
  children?: React.ReactNode;
}

const money = (value: number | null | undefined): string =>
  value === null || value === undefined || Number.isNaN(value)
    ? '--'
    : value.toLocaleString('zh-CN', { maximumFractionDigits: 2 });

export const ManualOrderTicket: React.FC<ManualOrderTicketProps> = ({
  accountId,
  symbol,
  onSymbolChange,
  side,
  onSideChange,
  orderType,
  onOrderTypeChange,
  quantity,
  onQuantityChange,
  limitPrice,
  onLimitPriceChange,
  reason,
  onReasonChange,
  positions,
  availableCash,
  onSubmit,
  children,
}) => {
  const [advice, setAdvice] = useState<SimOrderAdvice | null>(null);
  const [adviceLoading, setAdviceLoading] = useState(false);
  const [fetchedCash, setFetchedCash] = useState<number>(0);
  const [localError, setLocalError] = useState<string | null>(null);
  const requestSeq = useRef(0);

  const quantityNumber = Number(quantity);
  const limitNumber = Number(limitPrice);

  const positionQuantity = useMemo(() => {
    const key = String(symbol || '').trim();
    const hit = positions.find((item) => String(item.symbol) === key);
    return hit ? Number(hit.quantity) : 0;
  }, [positions, symbol]);

  // 账户可用资金：优先用父组件注入值；未注入时自行拉取（失败保持 0，不臆造）
  const cash = availableCash !== undefined ? availableCash : fetchedCash;
  useEffect(() => {
    if (availableCash !== undefined) return;
    let cancelled = false;
    void (async () => {
      try {
        const account = await simApi.getAccount();
        if (!cancelled) setFetchedCash(Number(account.cashAvailable ?? 0));
      } catch {
        if (!cancelled) setFetchedCash(0);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [availableCash, accountId]);

  const fetchAdvice = useCallback(async (): Promise<SimOrderAdvice | null> => {
    if (!symbol || !quantityNumber || quantityNumber <= 0) {
      setAdvice(null);
      return null;
    }
    const seq = requestSeq.current + 1;
    requestSeq.current = seq;
    setAdviceLoading(true);
    try {
      const result = await simApi.orderAdvice(accountId, {
        symbol,
        side,
        quantity: quantityNumber,
        orderType,
        limitPrice: orderType === 'limit' && Number.isFinite(limitNumber) ? limitNumber : null,
      });
      if (requestSeq.current === seq) setAdvice(result);
      return result;
    } catch {
      if (requestSeq.current === seq) setAdvice(null);
      return null;
    } finally {
      if (requestSeq.current === seq) setAdviceLoading(false);
    }
  }, [accountId, symbol, side, quantityNumber, orderType, limitNumber]);

  useEffect(() => {
    const timer = setTimeout(() => {
      void fetchAdvice();
    }, ADVICE_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [fetchAdvice]);

  /** 按「可用资金 / 持仓」折算整手数量：买入用现价（advice 参考价，未就绪则即时拉一次），卖出用持仓。 */
  const applyPositionSizedQuantity = useCallback(
    async (ratio: number) => {
      const fresh = advice ?? (await fetchAdvice());
      const reference = fresh?.referencePrice ?? null;
      const cashNow = fresh?.availableCash && fresh.availableCash > 0 ? fresh.availableCash : cash;
      if (side === 'sell') {
        const lots = Math.floor((positionQuantity * ratio) / DEFAULT_LOT_SIZE);
        const sized = Math.max(0, lots * DEFAULT_LOT_SIZE);
        onQuantityChange(sized > 0 ? String(sized) : String(Math.floor(positionQuantity)));
        return;
      }
      if (!reference || reference <= 0 || cashNow <= 0) {
        setLocalError('缺少现价或可用资金，无法按仓位折算数量');
        return;
      }
      const budget = cashNow * ratio;
      const lots = Math.floor(budget / reference / DEFAULT_LOT_SIZE);
      onQuantityChange(String(Math.max(0, lots * DEFAULT_LOT_SIZE)));
    },
    [advice, cash, fetchAdvice, onQuantityChange, positionQuantity, side],
  );

  const handleSubmit = useCallback(() => {
    if (!symbol) {
      setLocalError('请填写或选择标的');
      return;
    }
    if (!Number.isFinite(quantityNumber) || quantityNumber <= 0) {
      setLocalError('数量必须大于 0');
      return;
    }
    if (orderType === 'limit' && (!Number.isFinite(limitNumber) || limitNumber <= 0)) {
      setLocalError('限价单必须填写委托价');
      return;
    }
    if (advice && !advice.ok) {
      setLocalError(advice.errors[0] ?? '当前参数不合法，请按提示调整');
      return;
    }
    setLocalError(null);
    onSubmit();
  }, [advice, limitNumber, onSubmit, orderType, quantityNumber, symbol]);

  const recommendationMismatch =
    advice !== null && advice.recommendedOrderType !== orderType && advice.recommendedOrderType !== '';
  const adviceError = localError ?? (advice && !advice.ok ? advice.errors[0] : null);

  return (
    <div className="flex flex-col gap-3">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-6">
        <div className="col-span-2 lg:col-span-1">
          <label className="mb-1 block text-caption text-muted-text">标的（代码/名称）</label>
          <StockAutocomplete
            value={symbol}
            onChange={(value) => onSymbolChange(value.trim().toUpperCase())}
            onSubmit={(code) => onSymbolChange(code.trim().toUpperCase())}
            placeholder="600519 / 贵州茅台"
          />
        </div>
        <Select
          label="方向"
          value={side}
          onChange={(value) => onSideChange(value as 'buy' | 'sell')}
          options={[
            { value: 'buy', label: '买入' },
            { value: 'sell', label: '卖出' },
          ]}
        />
        <div className="flex flex-col">
          <Select
            label="委托类型"
            value={orderType}
            onChange={(value) => onOrderTypeChange(value as 'market' | 'limit')}
            options={[
              { value: 'market', label: '市价' },
              { value: 'limit', label: '限价' },
            ]}
          />
          {recommendationMismatch && (
            <button
              type="button"
              onClick={() => onOrderTypeChange(advice.recommendedOrderType as 'market' | 'limit')}
              className="mt-1 flex items-center gap-1 self-start rounded-md border border-primary/30 bg-primary/10 px-1.5 py-0.5 text-caption text-primary transition-colors hover:bg-primary/20"
              title={(advice.reasons ?? []).join('；')}
            >
              <Sparkles className="h-3 w-3" />
              建议改{advice.recommendedOrderType === 'limit' ? '限价' : '市价'}
            </button>
          )}
        </div>
        <Input
          label="数量（股）"
          type="number"
          min="1"
          step="100"
          value={quantity}
          onChange={(event) => onQuantityChange(event.target.value)}
        />
        {orderType === 'limit' ? (
          <Input
            label="限价（必填）"
            type="number"
            min="0"
            step="0.01"
            value={limitPrice}
            onChange={(event) => onLimitPriceChange(event.target.value)}
          />
        ) : (
          <div className="hidden lg:block" aria-hidden="true" />
        )}
        <Input label="理由（可选）" value={reason} onChange={(event) => onReasonChange(event.target.value)} />
      </div>

      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-caption text-muted-text">快捷数量</span>
        {QUANTITY_PRESETS.map((item) => (
          <Button key={item} size="xsm" variant="ghost" onClick={() => onQuantityChange(String(item))}>
            {item} 股
          </Button>
        ))}
        <Button size="xsm" variant="secondary" onClick={() => void applyPositionSizedQuantity(1)}>
          全仓
        </Button>
        <Button size="xsm" variant="secondary" onClick={() => void applyPositionSizedQuantity(0.5)}>
          半仓
        </Button>
        {side === 'sell' && (
          <span className="text-caption text-muted-text">持仓 {money(positionQuantity)} 股</span>
        )}
        {side === 'buy' && <span className="text-caption text-muted-text">可用 {money(cash)} 元</span>}
        {adviceLoading && <Loader2 className="h-3 w-3 animate-spin text-muted-text" aria-hidden="true" />}
      </div>

      {adviceError && (
        <div
          role="alert"
          className="flex items-start gap-1.5 rounded-md border border-danger/30 bg-danger/10 px-2 py-1.5 text-caption text-danger"
        >
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 flex-shrink-0" />
          <span>{adviceError}</span>
        </div>
      )}

      {advice && advice.warnings.length > 0 && (
        <div className="flex flex-col gap-1 rounded-md border border-warning/30 bg-warning/10 px-2 py-1.5 text-caption text-warning">
          {advice.warnings.map((warning) => (
            <span key={warning} className="flex items-start gap-1.5">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 flex-shrink-0" />
              <span>{warning}</span>
            </span>
          ))}
        </div>
      )}

      {advice && advice.reasons.length > 0 && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-caption text-muted-text">
          {advice.ok && advice.recommendedOrderType === orderType && (
            <span className="flex items-center gap-1 text-success">
              <Check className="h-3 w-3" />
              当前委托类型与建议一致
            </span>
          )}
          {advice.reasons.map((item) => (
            <span key={item} className="flex items-center gap-1">
              <Info className="h-3 w-3" />
              {item}
            </span>
          ))}
          {advice.estimatedNotional > 0 && (
            <span className="font-mono">
              预估 {money(advice.estimatedNotional)} 元 / 费用 {money(advice.estimatedFee)} 元
              {advice.limitBand?.upper ? `（涨跌停 ${money(advice.limitBand.lower)}~${money(advice.limitBand.upper)}）` : ''}
            </span>
          )}
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <Button onClick={handleSubmit}>
          提交{side === 'buy' ? '买入' : '卖出'}委托
        </Button>
        {children}
      </div>
    </div>
  );
};

export default ManualOrderTicket;

