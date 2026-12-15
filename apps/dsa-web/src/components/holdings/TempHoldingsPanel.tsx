/**
 * 每日强度前5 · 临时待确认持仓面板（选股决策版）
 *
 * 定位：主打「选股」——每只候选一眼看清：
 *   1) 预测 HLC（高/低/收，来自强度榜台账同口径，随候选落库，零额外请求）；
 *   2) T+2 情景四价 + 入手价值结论（复用 /jiayi-score/decision-assist）；
 *   3) 主力吸筹位置（复用 /capital-accumulation/{code}/zones）；
 *   4) 入手信号：上涨概率 / 低→收可捕获空间 / 挂单成交概率 / 振幅。
 *
 * 交互闭环：候选每日自动生成，填金额/股数确认（仅标记不下单），未确认次日失效重生成。
 *
 * 数据源与容错：
 *   · 选股基础字段来自候选本身（后端 ensure_today 从 rank 落库）——无额外请求、瞬时展示；
 *   · T+2 / 吸筹为独立低频 hook（60s + allSettled），任一失败静默降级，不影响确认主流程。
 */
import { useMemo, useState } from 'react';
import useSWR from 'swr';
import {
  Activity,
  Check,
  Clock3,
  History,
  RotateCcw,
  Sparkles,
  TrendingUp,
  X,
} from 'lucide-react';
import { cn } from '../../utils/cn';
import {
  tempHoldingsApi,
  type TempCandidate,
  type TodayCandidates,
} from '../../api/tempHoldings';
import { useTempHoldingsT2 } from '../../hooks/useTempHoldingsT2';
import { useMonitorAccumulation } from '../../hooks/useMonitorAccumulation';
import type { DecisionAssist } from '../../api/jiayiScore';
import type { CapitalAccumulationAnalysis } from '../../api/capitalAccumulation';
import { fmtPct, fmtPrice, pctToneClass } from './formatters';

const TODAY_KEY = 'temp-holdings:today';

function fmtNum(value: number | null | undefined, digits = 2): string {
  return typeof value === 'number' && Number.isFinite(value) ? value.toFixed(digits) : '--';
}

function money(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value)
    ? `¥${value.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
    : '--';
}

const TIER_LABEL: Record<string, string> = {
  engine: '引擎', kronos: 'Kronos', random: '随机', fallback: '兜底',
};

/** T+2 可行性 → 徽标色调（与 NextDayLiveMonitor 口径一致） */
function feasibilityTone(feasibility?: string | null): string {
  if (feasibility === 'watch') return 'border-amber-500/50 bg-amber-500/10 text-amber-400';
  if (feasibility === 'neutral') return 'border-border/60 bg-background/40 text-muted-text';
  return 'border-border/40 bg-background/30 text-muted-text';
}

function accumGrade(grade?: string | null): { text: string; tone: string } {
  if (grade === 'strong') return { text: '强', tone: 'text-fuchsia-400' };
  if (grade === 'medium') return { text: '中', tone: 'text-amber-400' };
  if (grade === 'weak') return { text: '弱', tone: 'text-muted-text' };
  return { text: '', tone: 'text-muted-text' };
}

/** 纯展示：T+2 决策辅助一行；无数据不渲染。 */
function T2Line({ assist }: { assist?: DecisionAssist }) {
  if (!assist?.available) return null;
  const t = assist.target;
  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-microToken">
      <span className="inline-flex shrink-0 items-center gap-0.5 font-semibold text-sky-400" data-tooltip="短线 T+2：把 T+1 预测喂回模型再迭代一日，情景区间非收益承诺">
        <TrendingUp className="h-2.5 w-2.5" /> T+2
      </span>
      {t?.close != null ? (
        <span className="text-muted-text">
          收 <b className={cn('font-mono font-semibold', pctToneClass(t.changePct))}>{fmtPrice(t.close)}</b>
          <b className={cn('ml-1 font-mono', pctToneClass(t.changePct))}>{fmtPct(t.changePct)}</b>
        </span>
      ) : null}
      {t?.high != null && t?.low != null ? (
        <span className="text-muted-text">区间 <b className="font-mono text-foreground/85">{fmtPrice(t.low)}~{fmtPrice(t.high)}</b></span>
      ) : null}
      <span className={cn('shrink-0 rounded border px-1 font-semibold', feasibilityTone(assist.feasibility))} data-tooltip={assist.feasibilityCn}>
        {assist.feasibility === 'watch' ? '可关注' : assist.feasibility === 'neutral' ? '中性' : '数据不足'}
      </span>
      {assist.upsidePct != null ? (
        <span className="text-muted-text">空间 <b className="font-mono text-danger">{fmtPct(assist.upsidePct)}</b></span>
      ) : null}
      {assist.rewardRiskRatio != null ? (
        <span className="text-muted-text" data-tooltip="参考情景盈亏比，非收益承诺">盈亏比 <b className="font-mono text-foreground/85">{assist.rewardRiskRatio.toFixed(2)}</b></span>
      ) : null}
    </div>
  );
}

/** 纯展示：吸筹提醒一行；无数据不渲染。 */
function AccumLine({ accumulation }: { accumulation?: CapitalAccumulationAnalysis }) {
  const zone = accumulation?.activeZone ?? accumulation?.zones?.[accumulation.zones.length - 1] ?? null;
  const signal = accumulation?.earlySignal;
  if (!zone && !signal) return null;
  const closed = Boolean(zone && zone.status !== 'active');
  const grade = accumGrade(zone?.grade ?? signal?.zonePreview?.grade);
  const signalText = signal?.message || signal?.signal || '';
  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-microToken">
      <span className="inline-flex shrink-0 items-center gap-0.5 text-fuchsia-400" data-tooltip="主力资金行为：由日线 OHLCV 推导的吸筹区间与早期信号">
        <Activity className="h-2.5 w-2.5" /> 吸筹
      </span>
      {grade.text ? <span className={cn('shrink-0 rounded bg-fuchsia-500/10 px-1 font-semibold', grade.tone)}>{grade.text}</span> : null}
      {zone ? (
        <>
          <span className={cn('shrink-0', closed ? 'text-muted-text' : 'text-fuchsia-400')}>{closed ? '近段' : '活跃'}</span>
          <span className="text-muted-text"><b className="font-mono text-foreground/85">{fmtPrice(zone.priceLow)}~{fmtPrice(zone.priceHigh)}</b></span>
          {zone.durationDays > 0 ? <span className="text-muted-text">{zone.durationDays}天</span> : null}
        </>
      ) : null}
      {signalText ? (
        <span className="min-w-0 text-muted-text" data-tooltip={signalText}>
          信号 <b className="inline-block max-w-[10rem] truncate font-semibold text-fuchsia-400 align-bottom">{signalText}</b>
        </span>
      ) : null}
    </div>
  );
}

/** 单张候选卡（待确认 / 已确认） */
function CandidateCard({
  item,
  busy,
  assist,
  accumulation,
  onConfirm,
  onUndo,
  onIgnore,
}: {
  item: TempCandidate;
  busy: boolean;
  assist?: DecisionAssist;
  accumulation?: CapitalAccumulationAnalysis;
  onConfirm: (code: string, amount: number, quantity: number) => void;
  onUndo: (code: string) => void;
  onIgnore: (code: string) => void;
}) {
  const [amount, setAmount] = useState('');
  const [quantity, setQuantity] = useState('');
  const confirmed = item.status === 'confirmed';
  const up = (item.expectedPct ?? item.lowToClosePct ?? 0) >= 0;

  return (
    <div
      className={cn(
        'relative rounded-lg border bg-card/60 px-3 py-2 pl-4 transition-colors',
        confirmed ? 'border-emerald-500/40' : 'border-border/50 hover:border-primary/40',
      )}
    >
      <span
        className={cn(
          'absolute bottom-2 left-0 top-2 w-[3px] rounded-full',
          confirmed ? 'bg-emerald-500' : 'bg-amber-400',
        )}
      />

      {/* 第 1 行：名次 + 名称代码 + 档位 + 状态 */}
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="rounded bg-primary/15 px-1.5 py-0.5 font-mono text-caption font-bold text-primary">#{item.rank}</span>
        <span className="font-semibold text-foreground">{item.name}</span>
        <span className="rounded bg-muted/20 px-1.5 py-0.5 font-mono text-caption text-muted-text">{item.code}</span>
        {item.engineTier ? (
          <span className="rounded border border-border/50 px-1.5 py-0.5 font-mono text-caption text-muted-text">
            {TIER_LABEL[item.engineTier] ?? item.engineTier}
          </span>
        ) : null}
        {item.accuracyLabel ? (
          <span className="rounded border border-border/50 px-1.5 py-0.5 font-mono text-caption text-muted-text" data-tooltip="近3期精度标签">{item.accuracyLabel}</span>
        ) : null}
        <span
          className={cn(
            'ml-auto flex items-center gap-1 rounded px-2 py-0.5 text-caption font-semibold',
            confirmed ? 'bg-emerald-500/15 text-emerald-400' : 'bg-amber-400/15 text-amber-400',
          )}
        >
          {confirmed ? <Check className="h-3 w-3" /> : <Clock3 className="h-3 w-3" />}
          {confirmed ? '已确认' : '待确认'}
        </span>
      </div>

      {/* 第 2 行：预测 HLC 三价（主视觉）+ 预期涨幅 —— 选股核心 */}
      <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="text-microToken text-muted-text" data-tooltip="强度榜台账预测的高/低/收，与榜单同口径">预测 HLC</span>
        {([
          ['高', item.predHigh, 'text-danger'],
          ['低', item.predLow, 'text-success'],
          ['收', item.predClose, pctToneClass(item.expectedPct)],
        ] as const).map(([label, value, tone]) => (
          <span key={label} className="inline-flex items-baseline gap-1">
            <span className="text-caption text-muted-text">{label}</span>
            <b className={cn('font-mono text-sm font-bold', value != null ? tone : 'text-muted-text')}>{fmtPrice(value)}</b>
          </span>
        ))}
        <span
          className={cn(
            'ml-auto rounded px-1.5 py-0.5 font-mono text-caption font-bold',
            up ? 'bg-danger/10 text-danger' : 'bg-success/10 text-success',
          )}
          data-tooltip="预期收盘相对锚定前收涨幅"
        >
          {up ? '+' : ''}{fmtNum(item.expectedPct ?? item.lowToClosePct)}%
        </span>
      </div>

      {/* 第 3 行：入手信号（上涨概率 / 可捕获空间 / 成交概率 / 振幅） */}
      <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 border-t border-border/40 pt-1.5 text-microToken">
        <span className="text-muted-text">上涨概率 <b className={cn('font-mono font-semibold', (item.probUp ?? 0) >= 55 ? 'text-danger' : (item.probUp ?? 50) < 45 ? 'text-success' : 'text-foreground/85')}>{item.probUp != null ? `${fmtNum(item.probUp, 0)}%` : '--'}</b></span>
        <span className="text-muted-text" data-tooltip="低→收调整后可捕获空间">可捕获 <b className="font-mono font-semibold text-foreground/85">{item.lowToCloseAdjPct != null ? `${fmtNum(item.lowToCloseAdjPct)}%` : item.lowToClosePct != null ? `${fmtNum(item.lowToClosePct)}%` : '--'}</b></span>
        <span className="text-muted-text" data-tooltip="预测低点挂单的成交概率">挂单成交 <b className="font-mono font-semibold text-foreground/85">{item.fillProb != null ? `${fmtNum(item.fillProb * 100, 0)}%` : '--'}</b></span>
        <span className="text-muted-text" data-tooltip="预测振幅">振幅 <b className="font-mono font-semibold text-foreground/85">{item.amplitudePct != null ? `${fmtNum(item.amplitudePct)}%` : '--'}</b></span>
        <span className="ml-auto text-muted-text">强度 <b className="font-mono font-semibold text-primary">{fmtNum(item.compositeScore, 1)}</b></span>
      </div>

      {/* 第 4 行：T+2 决策辅助 */}
      <div className="mt-1"><T2Line assist={assist} /></div>

      {/* 第 5 行：吸筹提醒 */}
      <div className="mt-1"><AccumLine accumulation={accumulation} /></div>

      {/* 第 6 行：确认输入 或 已确认明细 */}
      {confirmed ? (
        <div className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-border/40 pt-1.5 text-caption">
          <span className="text-muted-text">投入 <b className="font-mono text-emerald-400">{money(item.amount)}</b></span>
          <span className="text-muted-text">数量 <b className="font-mono text-emerald-400">{item.quantity} 股</b></span>
          <span className="text-muted-text">均价 <b className="font-mono text-foreground">{item.amount && item.quantity ? fmtNum(item.amount / item.quantity, 3) : '--'}</b></span>
          <button
            type="button"
            disabled={busy}
            onClick={() => onUndo(item.code)}
            className="ml-auto flex items-center gap-1 rounded border border-border/50 px-2 py-0.5 text-muted-text transition-colors hover:text-foreground disabled:opacity-50"
          >
            <RotateCcw className="h-3 w-3" /> 撤销
          </button>
        </div>
      ) : (
        <div className="mt-1.5 flex flex-wrap items-end gap-2 border-t border-border/40 pt-1.5">
          <label className="flex flex-col gap-1">
            <span className="text-caption text-muted-text">计划金额（元）</span>
            <input type="number" min="0" step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} placeholder="输入金额"
              className="w-24 rounded border border-border/60 bg-background/50 px-2 py-1 font-mono text-caption text-foreground outline-none focus:border-primary" />
          </label>
          <label className="flex flex-col gap-1">
            <span className="text-caption text-muted-text">计划股数</span>
            <input type="number" min="0" step="100" value={quantity} onChange={(e) => setQuantity(e.target.value)} placeholder="100 的倍数"
              className="w-24 rounded border border-border/60 bg-background/50 px-2 py-1 font-mono text-caption text-foreground outline-none focus:border-primary" />
          </label>
          <button type="button" disabled={busy}
            onClick={() => {
              const a = Number(amount);
              const q = Number(quantity);
              if (!Number.isFinite(a) || a <= 0 || !Number.isFinite(q) || q <= 0) return;
              onConfirm(item.code, a, q);
            }}
            className="flex items-center gap-1 rounded border border-primary/50 bg-primary/10 px-3 py-1.5 text-caption font-semibold text-primary transition-colors hover:bg-primary/20 disabled:opacity-50">
            <Check className="h-3 w-3" /> 确认
          </button>
          <button type="button" disabled={busy} onClick={() => onIgnore(item.code)}
            className="flex items-center gap-1 rounded border border-border/50 px-2 py-1.5 text-caption text-muted-text transition-colors hover:text-foreground disabled:opacity-50">
            <X className="h-3 w-3" /> 忽略
          </button>
        </div>
      )}
    </div>
  );
}

export function TempHoldingsPanel() {
  const { data, error, isLoading, isValidating, mutate } = useSWR<TodayCandidates>(
    TODAY_KEY,
    () => tempHoldingsApi.today(),
    { revalidateOnFocus: false, keepPreviousData: true },
  );
  const [busyCode, setBusyCode] = useState<string | null>(null);
  const [tab, setTab] = useState<'today' | 'confirmed' | 'history'>('today');

  const confirmedList = useSWR(
    tab === 'confirmed' ? 'temp-holdings:confirmed' : null,
    () => tempHoldingsApi.confirmed(),
    { revalidateOnFocus: false },
  );
  const historyList = useSWR(
    tab === 'history' ? 'temp-holdings:history' : null,
    () => tempHoldingsApi.history(),
    { revalidateOnFocus: false },
  );

  const items = data?.items ?? [];
  // 稳定 codes 引用：两个低频 hook 内部再做去重+排序生成稳定 SWR key，空列表零请求。
  const codes = useMemo(() => Array.from(new Set(items.map((i) => i.code).filter(Boolean))), [items]);
  const t2 = useTempHoldingsT2(codes);
  const accumulation = useMonitorAccumulation(codes);

  const pending = useMemo(() => items.filter((i) => i.status === 'pending'), [items]);
  const confirmedCount = items.filter((i) => i.status === 'confirmed').length;

  const doAction = async (code: string, action: () => Promise<unknown>) => {
    setBusyCode(code);
    try {
      await action();
      await Promise.all([mutate(), confirmedList.mutate(), historyList.mutate()]);
    } finally {
      setBusyCode(null);
    }
  };

  const onConfirm = (code: string, amount: number, quantity: number) =>
    doAction(code, () => tempHoldingsApi.confirm(code, amount, quantity));
  const onUndo = (code: string) => doAction(code, () => tempHoldingsApi.undo(code));
  const onIgnore = (code: string) => doAction(code, () => tempHoldingsApi.ignore(code));

  const listForTab =
    tab === 'confirmed' ? confirmedList.data ?? []
      : tab === 'history' ? historyList.data ?? [] : [];

  return (
    <section className="mt-3 rounded-xl border border-border/60 bg-card/40">
      {/* 标题栏 */}
      <div className="flex flex-wrap items-center gap-2 border-b border-border/50 px-3 py-2">
        <Sparkles className="h-4 w-4 text-primary" />
        <span className="text-sm font-bold text-foreground">每日强度前5 · 临时持仓</span>
        <span className="rounded bg-primary/15 px-1.5 py-0.5 font-mono text-caption text-primary">{items.length} 只</span>
        <div className="ml-auto flex items-center gap-3 text-caption text-muted-text">
          <span>交易日 <b className="font-mono text-foreground">{data?.tradeDate ?? '--'}</b></span>
          <button type="button" onClick={() => void mutate()} disabled={isValidating} data-tooltip="刷新（后端自动处理跨日失效与重新生成）"
            className="rounded border border-border/50 px-1.5 py-0.5 transition-colors hover:text-foreground disabled:opacity-50">
            {isValidating ? '刷新中…' : '刷新'}
          </button>
        </div>
      </div>

      {/* Tab 切换 */}
      <div className="flex gap-1 border-b border-border/40 px-3 py-1.5">
        {([
          ['today', `今日候选 · 待确认 ${pending.length}`],
          ['confirmed', `已确认 ${confirmedCount}`],
          ['history', '失效/忽略'],
        ] as const).map(([key, label]) => (
          <button key={key} type="button" onClick={() => setTab(key)}
            className={cn('rounded px-2.5 py-1 text-caption transition-colors',
              tab === key ? 'bg-primary/15 font-semibold text-primary' : 'text-muted-text hover:text-foreground')}>
            {label}
          </button>
        ))}
      </div>

      {/* 内容 */}
      <div className="p-3">
        {tab === 'today' ? (
          data?.error ? (
            <div className="rounded border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-caption text-amber-400">{data.error}（{data.errorCode ?? 'unknown'}）</div>
          ) : isLoading ? (
            <div className="py-6 text-center text-caption text-muted-text">加载中…</div>
          ) : error ? (
            <div className="py-6 text-center text-caption text-danger">加载失败，请刷新重试</div>
          ) : items.length === 0 ? (
            <div className="py-6 text-center text-caption text-muted-text">当日无临时持仓候选</div>
          ) : (
            <>
              <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-caption text-muted-text">
                <span>强度榜目标日 <b className="font-mono text-foreground">{items[0]?.targetDate || '--'}</b></span>
                <span>·</span>
                <span>来源：高精度综合强度前5（全量百分位均值）</span>
                <span className="ml-auto text-amber-400">未确认的次日自动失效并重生成</span>
              </div>
              <div className="flex flex-col gap-1.5">
                {items.map((item) => (
                  <CandidateCard
                    key={`${item.tradeDate}-${item.code}`}
                    item={item}
                    busy={busyCode === item.code}
                    assist={t2.byCode.get(item.code)}
                    accumulation={accumulation.byCode.get(item.code)}
                    onConfirm={onConfirm}
                    onUndo={onUndo}
                    onIgnore={onIgnore}
                  />
                ))}
              </div>
            </>
          )
        ) : (
          <>
            {listForTab.length === 0 ? (
              <div className="flex items-center justify-center gap-2 py-6 text-caption text-muted-text">
                <History className="h-3.5 w-3.5" />
                {tab === 'confirmed' ? '暂无已确认持仓（确认后跨日保留，仅标记不下单）' : '暂无失效/忽略记录'}
              </div>
            ) : (
              <div className="flex flex-col gap-1.5">
                {listForTab.map((item) => (
                  <div key={`${item.tradeDate}-${item.code}-${item.id}`}
                    className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-border/50 bg-card/50 px-3 py-1.5 text-caption">
                    <span className="font-semibold text-foreground">{item.name}</span>
                    <span className="font-mono text-muted-text">{item.code}</span>
                    <span className="font-mono text-muted-text">{item.tradeDate}</span>
                    {tab === 'confirmed' ? (
                      <>
                        <span className="text-muted-text">投入 <b className="font-mono text-emerald-400">{money(item.amount)}</b></span>
                        <span className="text-muted-text">数量 <b className="font-mono text-emerald-400">{item.quantity} 股</b></span>
                      </>
                    ) : (
                      <span className="text-muted-text">{item.note || '已失效'}</span>
                    )}
                  </div>
                ))}
              </div>
            )}
          </>
        )}
      </div>

      {/* 脚注 */}
      <div className="border-t border-border/40 px-3 py-2 text-caption leading-relaxed text-muted-text">
        HLC 为强度榜台账预测值；T+2 为两段迭代情景区间、吸筹为日线资金行为推导，均非收益承诺；
        「可关注/中性」仅为数据支撑结论，不构成买入指令。确认仅作标记，不接入下单与资金账户。数据仅供参考，不构成投资建议。
      </div>
    </section>
  );
}

export default TempHoldingsPanel;
