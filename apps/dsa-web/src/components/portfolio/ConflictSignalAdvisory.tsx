import { useCallback, useEffect, useState } from 'react';
import { portfolioApi } from '../../api/portfolio';
import { formatNumberGrouped } from '../../utils/format';
import type {
  AdvisoryPhase,
  AdvisoryUrgencyLevel,
  PositionAdvisoryResponse,
} from '../../types/portfolio';
import { uiText } from '../../i18n/translate';
import { palette } from '../../theme/tokens';

// ---------------------------------------------------------------------------
// 样式常量（色值统一取自 index.css 色板令牌，避免在业务组件里散落 hex）
// ---------------------------------------------------------------------------

const URGENCY_CONFIG: Record<
  AdvisoryUrgencyLevel,
  { bg: string; border: string; borderSoft: string; borderLine: string; badge: string; icon: string; dot: string }
> = {
  critical: {
    bg: 'rgba(239,68,68,0.08)',
    border: palette('red-09'),
    borderSoft: palette('red-09a22'),
    borderLine: palette('red-09a33'),
    badge: `linear-gradient(135deg,${palette('red-09')},${palette('red-05')})`,
    icon: '⚡',
    dot: palette('red-09'),
  },
  high: {
    bg: 'rgba(249,115,22,0.08)',
    border: palette('orange-11'),
    borderSoft: palette('orange-11a22'),
    borderLine: palette('orange-11a33'),
    badge: `linear-gradient(135deg,${palette('orange-11')},${palette('orange-04')})`,
    icon: '🔴',
    dot: palette('orange-11'),
  },
  medium: {
    bg: 'rgba(234,179,8,0.08)',
    border: palette('amber-01'),
    borderSoft: palette('amber-01a22'),
    borderLine: palette('amber-01a33'),
    badge: `linear-gradient(135deg,${palette('amber-01')},${palette('orange-02')})`,
    icon: '🟡',
    dot: palette('amber-01'),
  },
  low: {
    bg: 'rgba(34,197,94,0.08)',
    border: palette('green-10'),
    borderSoft: palette('green-10a22'),
    borderLine: palette('green-10a33'),
    badge: `linear-gradient(135deg,${palette('green-10')},${palette('green-09')})`,
    icon: '🟢',
    dot: palette('green-10'),
  },
};

const ACTION_LABELS: Record<string, string> = {
  reduce: '减仓',
  sell: '清仓',
  hold: '持有',
  add: '加仓',
  monitor: '观察等待',
};

const ACTION_STYLES: Record<string, { color: string; bg: string }> = {
  reduce: { color: palette('orange-11'), bg: palette('orange-11a22') },
  sell: { color: palette('red-09'), bg: palette('red-09a22') },
  hold: { color: palette('green-10'), bg: palette('green-10a22') },
  add: { color: palette('blue-23'), bg: palette('blue-23a22') },
  monitor: { color: palette('violet-04'), bg: palette('violet-04a22') },
};

const PRIORITY_LABELS: Record<string, { label: string; color: string; bg: string }> = {
  immediate: { label: '立即执行', color: palette('red-09'), bg: palette('red-09a22') },
  conditional: { label: '条件触发', color: palette('orange-11'), bg: palette('orange-11a22') },
  optional: { label: '参考建议', color: palette('violet-04'), bg: palette('violet-04a22') },
};

// ---------------------------------------------------------------------------
// 子组件
// ---------------------------------------------------------------------------

function PnlBadge({ pct }: { pct: number }) {
  const isLoss = pct < 0;
  return (
    <span
      style={{
        display: 'inline-block',
        padding: '2px 8px',
        borderRadius: 4,
        fontSize: 13,
        fontWeight: 700,
        background: isLoss ? 'rgba(239,68,68,0.15)' : 'rgba(34,197,94,0.15)',
        color: isLoss ? palette('red-09') : palette('green-10'),
      }}
    >
      {isLoss ? '▼' : '▲'} {Math.abs(pct).toFixed(2)}%
    </span>
  );
}

function SignalTag({ label, color, bg, border }: { label: string; color: string; bg: string; border: string }) {
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 4,
        padding: '3px 10px',
        borderRadius: 20,
        fontSize: 12,
        fontWeight: 600,
        background: bg,
        color,
        border: `1px solid ${border}`,
      }}
    >
      {label}
    </span>
  );
}

function PhaseCard({ phase, index }: { phase: AdvisoryPhase; index: number }) {
  const priorityInfo = PRIORITY_LABELS[phase.priority] ?? {
    label: phase.priority,
    color: palette('blue-33'),
    bg: palette('blue-33a22'),
  };
  const actionStyle = ACTION_STYLES[phase.action] ?? {
    color: palette('blue-33'),
    bg: palette('blue-33a22'),
  };
  const actionColor = actionStyle.color;

  return (
    <div
      style={{
        display: 'flex',
        gap: 12,
        padding: '14px 16px',
        borderRadius: 10,
        background: 'rgba(255,255,255,0.04)',
        border: '1px solid rgba(255,255,255,0.08)',
        position: 'relative',
        overflow: 'hidden',
      }}
    >
      {/* 左侧序号 */}
      <div
        style={{
          flexShrink: 0,
          width: 32,
          height: 32,
          borderRadius: '50%',
          background: actionStyle.bg,
          border: `2px solid ${actionColor}`,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          fontSize: 13,
          fontWeight: 700,
          color: actionColor,
        }}
      >
        {index + 1}
      </div>

      {/* 内容 */}
      <div className="flex-1 min-w-0">
        <div className="flex flex-wrap items-center gap-2 mb-1.5">
          <span
            style={{
              fontSize: 14,
              fontWeight: 700,
              color: actionColor,
            }}
          >
            {ACTION_LABELS[phase.action] ?? phase.action}
            {phase.ratio > 0 ? `（${Math.round(phase.ratio * 100)}%）` : ''}
          </span>
          <span
            style={{
              fontSize: 11,
              padding: '1px 7px',
              borderRadius: 4,
              background: priorityInfo.bg,
              color: priorityInfo.color,
              fontWeight: 600,
              flexShrink: 0,
            }}
          >
            {priorityInfo.label}
          </span>
          {phase.quantityHint != null && phase.quantityHint > 0 && (
            <span style={{ fontSize: 12, color: palette('blue-39') }}>
              {uiText('auto.components.1808')} {formatNumberGrouped(phase.quantityHint, { digits: 3 })} {uiText('auto.components.40')}
            </span>
          )}
          {phase.targetPrice != null && (
            <span
              style={{
                fontSize: 12,
                color: palette('blue-39'),
                background: 'rgba(148,163,184,0.1)',
                padding: '1px 6px',
                borderRadius: 4,
              }}
            >
              {uiText('auto.components.1809')}{phase.targetPrice}
            </span>
          )}
        </div>

        <div
          style={{
            fontSize: 12,
            color: palette('orange-05'),
            marginBottom: 4,
            display: 'flex',
            alignItems: 'flex-start',
            gap: 4,
          }}
        >
          <span className="shrink-0 mt-0.5">⚡</span>
          <span>{uiText('auto.components.725')}{phase.condition}</span>
        </div>

        <div style={{ fontSize: 13, color: palette('blue-45'), lineHeight: 1.5 }}>
          {phase.description}
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// 主组件
// ---------------------------------------------------------------------------

interface Props {
  symbol: string;
  stockName?: string;
  accountId?: number;
  onClose?: () => void;
}

export function ConflictSignalAdvisory({ symbol, stockName, accountId, onClose }: Props) {
  const [data, setData] = useState<PositionAdvisoryResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [collapsed, setCollapsed] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const result = await portfolioApi.getPositionAdvisory(symbol, {
        accountId,
        costMethod: 'fifo',
      });
      setData(result);
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : '加载操盘建议失败';
      setError(msg);
    } finally {
      setLoading(false);
    }
  }, [symbol, accountId]);

  useEffect(() => {
    load();
  }, [load]);

  if (loading) {
    return (
      <div
        style={{
          padding: '24px',
          borderRadius: 16,
          background: 'rgba(15,23,42,0.95)',
          border: '1px solid rgba(255,255,255,0.1)',
          display: 'flex',
          alignItems: 'center',
          gap: 12,
          color: palette('blue-39'),
        }}
      >
        <div
          style={{
            width: 18,
            height: 18,
            border: `2px solid ${palette('blue-23')}`,
            borderTopColor: 'transparent',
            borderRadius: '50%',
            animation: 'spin 0.8s linear infinite',
          }}
        />
        {uiText('auto.components.1810')}
      </div>
    );
  }

  if (error) {
    return (
      <div
        style={{
          padding: '16px 20px',
          borderRadius: 12,
          background: 'rgba(239,68,68,0.08)',
          border: '1px solid rgba(239,68,68,0.3)',
          color: palette('red-19'),
          fontSize: 14,
          display: 'flex',
          alignItems: 'center',
          gap: 8,
        }}
      >
        <span>⚠️</span>
        <span>{error}</span>
        <button
          onClick={load}
          style={{
            marginLeft: 'auto',
            padding: '4px 12px',
            borderRadius: 6,
            background: 'rgba(239,68,68,0.2)',
            border: '1px solid rgba(239,68,68,0.4)',
            color: palette('red-19'),
            cursor: 'pointer',
            fontSize: 12,
          }}
        >
          {uiText('auto.components.206')}
        </button>
      </div>
    );
  }

  if (!data) return null;

  const urgency = data.advisory.urgencyLevel;
  const cfg = URGENCY_CONFIG[urgency] ?? URGENCY_CONFIG.medium;
  const pos = data.position;
  const conflict = data.signalConflict;
  const plan = data.advisory;
  const chart = data.chartData;

  return (
    <div
      style={{
        borderRadius: 16,
        background: 'rgba(10,17,35,0.97)',
        border: `1px solid ${cfg.border}`,
        boxShadow: `0 0 0 1px ${cfg.borderSoft}, 0 8px 32px rgba(0,0,0,0.4)`,
        overflow: 'hidden',
        fontFamily: "'Inter', -apple-system, sans-serif",
      }}
    >
      {/* ── 顶部标题栏 ── */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 12,
          padding: '14px 20px',
          background: `linear-gradient(135deg, ${cfg.bg}, transparent)`,
          borderBottom: `1px solid ${cfg.borderLine}`,
        }}
      >
        <span style={{ fontSize: 20 }}>{cfg.icon}</span>
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2">
            <span style={{ fontSize: 15, fontWeight: 700, color: palette('white-02') }}>
              {data.stockName || stockName || symbol} {uiText('auto.components.1811')}
            </span>
            <span
              style={{
                fontSize: 11,
                padding: '2px 8px',
                borderRadius: 20,
                background: cfg.badge,
                color: palette('white-07'),
                fontWeight: 700,
                flexShrink: 0,
              }}
            >
              {plan.urgencyLabel}
            </span>
            {conflict.hasCrisis && (
              <span
                style={{
                  fontSize: 11,
                  padding: '2px 8px',
                  borderRadius: 20,
                  background: 'rgba(168,85,247,0.2)',
                  color: palette('violet-10'),
                  border: '1px solid rgba(168,85,247,0.3)',
                  fontWeight: 600,
                  flexShrink: 0,
                }}
              >
                {uiText('auto.components.1812')}
              </span>
            )}
          </div>
          <div style={{ fontSize: 12, color: palette('blue-33'), marginTop: 2 }}>
            {plan.trackingFrequency}
            {data.generatedAt && (
              <span style={{ marginLeft: 8 }}>
                {uiText('auto.components.1813')} {new Date(data.generatedAt).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })}
              </span>
            )}
          </div>
        </div>

        <div className="flex gap-2 shrink-0">
          <button
            id={`advisory-refresh-${symbol}`}
            onClick={load}
            aria-label={uiText('auto.components.1814')}
            style={{
              width: 30,
              height: 30,
              borderRadius: 8,
              background: 'rgba(255,255,255,0.06)',
              border: '1px solid rgba(255,255,255,0.1)',
              color: palette('blue-39'),
              cursor: 'pointer',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              fontSize: 14,
            }}
          >
            ↺
          </button>
          <button
            id={`advisory-collapse-${symbol}`}
            onClick={() => setCollapsed(c => !c)}
            aria-label={collapsed ? uiText('auto.components.2574') : uiText('auto.components.2575')}
            style={{
              width: 30,
              height: 30,
              borderRadius: 8,
              background: 'rgba(255,255,255,0.06)',
              border: '1px solid rgba(255,255,255,0.1)',
              color: palette('blue-39'),
              cursor: 'pointer',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              fontSize: 12,
            }}
          >
            {collapsed ? '▼' : '▲'}
          </button>
          {onClose && (
            <button
              id={`advisory-close-${symbol}`}
              onClick={onClose}
              aria-label={uiText('auto.components.170')}
              style={{
                width: 30,
                height: 30,
                borderRadius: 8,
                background: 'rgba(255,255,255,0.06)',
                border: '1px solid rgba(255,255,255,0.1)',
                color: palette('blue-39'),
                cursor: 'pointer',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                fontSize: 14,
              }}
            >
              ✕
            </button>
          )}
        </div>
      </div>

      {/* ── 一句话总结 ── */}
      <div
        style={{
          padding: '12px 20px',
          background: `${cfg.bg}`,
          borderBottom: `1px solid ${cfg.borderSoft}`,
          fontSize: 14,
          color: palette('blue-49'),
          fontWeight: 500,
          lineHeight: 1.5,
        }}
      >
        {plan.headline}
      </div>

      {!collapsed && (
        <>
          {/* ── 持仓状态 + 信号冲突并排 ── */}
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: '1fr 1fr',
              gap: 1,
              background: 'rgba(255,255,255,0.05)',
            }}
          >
            {/* 持仓状态 */}
            <div
              style={{
                padding: '16px 20px',
                background: 'rgba(10,17,35,0.97)',
              }}
            >
              <div style={{ fontSize: 12, color: palette('blue-33'), fontWeight: 600, marginBottom: 10, letterSpacing: 1 }}>
                {uiText('auto.components.1815')}
              </div>
              <div className="grid grid-cols-2 gap-x-4 gap-y-2">
                {[
                  { label: '成本价', value: `¥${pos.avgCost.toFixed(3)}` },
                  { label: '现价', value: `¥${pos.currentPrice.toFixed(3)}` },
                  { label: '持股数量', value: `${formatNumberGrouped(pos.quantity, { digits: 3 })} 股` },
                  { label: '市值', value: `¥${(pos.marketValue / 10000).toFixed(2)}万` },
                ].map(item => (
                  <div key={item.label}>
                    <div style={{ fontSize: 11, color: palette('blue-27') }}>{item.label}</div>
                    <div style={{ fontSize: 14, fontWeight: 600, color: palette('blue-49'), marginTop: 2 }}>{item.value}</div>
                  </div>
                ))}
              </div>
              <div className="mt-2.5 flex items-center gap-2">
                <span style={{ fontSize: 12, color: palette('blue-33') }}>{uiText('auto.components.1654')}</span>
                <PnlBadge pct={pos.unrealizedPnlPct} />
                {pos.isFullPosition && (
                  <span
                    style={{
                      fontSize: 11,
                      padding: '2px 7px',
                      borderRadius: 4,
                      background: 'rgba(239,68,68,0.15)',
                      color: palette('red-19'),
                      fontWeight: 600,
                    }}
                  >
                    {uiText('auto.components.1696')}
                  </span>
                )}
              </div>
            </div>

            {/* 信号冲突分析 */}
            <div
              style={{
                padding: '16px 20px',
                background: 'rgba(10,17,35,0.97)',
              }}
            >
              <div style={{ fontSize: 12, color: palette('blue-33'), fontWeight: 600, marginBottom: 10, letterSpacing: 1 }}>
                {uiText('auto.components.1816')}
              </div>

              {conflict.hasCrisis ? (
                <>
                  <div className="flex flex-wrap gap-2 mb-2.5">
                    <div style={{ flex: 1 }}>
                      <div style={{ fontSize: 10, color: palette('blue-27'), marginBottom: 4 }}>{uiText('auto.components.1817')}</div>
                      <SignalTag
                        label={`🟢 ${conflict.buySignalActionLabel ?? conflict.buySignalAction ?? uiText('auto.components.721')}`}
                        color={palette('green-10')}
                        bg="rgba(34,197,94,0.1)"
                        border={palette('green-10a44')}
                      />
                    </div>
                    <div style={{ flex: 1 }}>
                      <div style={{ fontSize: 10, color: palette('blue-27'), marginBottom: 4 }}>{uiText('auto.components.1818')}</div>
                      <SignalTag
                        label={uiText('auto.components.1819')}
                        color={palette('red-09')}
                        bg="rgba(239,68,68,0.1)"
                        border={palette('red-09a44')}
                      />
                    </div>
                  </div>
                  <div style={{ fontSize: 12, color: palette('blue-39'), lineHeight: 1.5, marginBottom: 8 }}>
                    {conflict.timeframeGap}
                  </div>
                </>
              ) : (
                <div style={{ fontSize: 13, color: palette('blue-39'), lineHeight: 1.5, marginBottom: 8 }}>
                  {conflict.timeframeGap || uiText('auto.components.1820')}
                </div>
              )}

              <div
                style={{
                  padding: '8px 10px',
                  borderRadius: 8,
                  background: `${cfg.bg}`,
                  border: `1px solid ${cfg.borderLine}`,
                  fontSize: 12,
                  color: palette('blue-45'),
                  lineHeight: 1.5,
                }}
              >
                {conflict.conflictReason}
              </div>

              {/* 冲突评分条 */}
              <div className="mt-2.5">
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: palette('blue-27'), marginBottom: 4 }}>
                  <span>{uiText('auto.components.1821')}</span>
                  <span style={{ color: cfg.dot }}>{conflict.conflictScore}/100</span>
                </div>
                <div style={{ height: 4, borderRadius: 2, background: 'rgba(255,255,255,0.08)', overflow: 'hidden' }}>
                  <div
                    style={{
                      height: '100%',
                      width: `${conflict.conflictScore}%`,
                      background: cfg.badge,
                      borderRadius: 2,
                      transition: 'width 0.8s ease',
                    }}
                  />
                </div>
              </div>
            </div>
          </div>

          {/* ── 分阶段操盘方案 ── */}
          <div className="p-5">
            <div
              style={{
                fontSize: 13,
                fontWeight: 700,
                color: palette('blue-39'),
                marginBottom: 12,
                letterSpacing: 1,
                display: 'flex',
                alignItems: 'center',
                gap: 8,
              }}
            >
              {uiText('auto.components.1822')}
              <span style={{ fontSize: 11, fontWeight: 400, color: palette('blue-27') }}>
                {uiText('auto.components.1823')} {plan.phases.length} {uiText('auto.components.1824')}
              </span>
            </div>

            <div className="flex flex-col gap-2">
              {plan.phases.map((phase, idx) => (
                <PhaseCard key={phase.phase} phase={phase} index={idx} />
              ))}
            </div>
          </div>

          {/* ── 关键价位 + 风险提示 ── */}
          <div
            style={{
              padding: '16px 20px',
              borderTop: '1px solid rgba(255,255,255,0.06)',
              background: 'rgba(0,0,0,0.2)',
            }}
          >
            {/* 关键价位 */}
            <div className="flex flex-wrap gap-6 mb-3.5">
              {plan.stopLoss != null && (
                <div>
                  <div style={{ fontSize: 11, color: palette('blue-27'), marginBottom: 3 }}>{uiText('auto.components.1825')}</div>
                  <div style={{ fontSize: 16, fontWeight: 700, color: palette('red-09') }}>
                    ¥{plan.stopLoss.toFixed(3)}
                  </div>
                </div>
              )}
              {plan.stopGain != null && (
                <div>
                  <div style={{ fontSize: 11, color: palette('blue-27'), marginBottom: 3 }}>{uiText('auto.components.1826')}</div>
                  <div style={{ fontSize: 16, fontWeight: 700, color: palette('green-10') }}>
                    ¥{plan.stopGain.toFixed(3)}
                  </div>
                </div>
              )}
              {chart.avgCostLine != null && (
                <div>
                  <div style={{ fontSize: 11, color: palette('blue-27'), marginBottom: 3 }}>{uiText('auto.components.1827')}</div>
                  <div style={{ fontSize: 16, fontWeight: 700, color: palette('orange-05') }}>
                    ¥{chart.avgCostLine.toFixed(3)}
                  </div>
                </div>
              )}
              {chart.supportLevels.length > 0 && (
                <div>
                  <div style={{ fontSize: 11, color: palette('blue-27'), marginBottom: 3 }}>{uiText('auto.components.491')}</div>
                  <div style={{ fontSize: 13, fontWeight: 600, color: palette('blue-39') }}>
                    {chart.supportLevels.map(v => `¥${v}`).join(' / ')}
                  </div>
                </div>
              )}
              {chart.resistanceLevels.length > 0 && (
                <div>
                  <div style={{ fontSize: 11, color: palette('blue-27'), marginBottom: 3 }}>{uiText('auto.components.492')}</div>
                  <div style={{ fontSize: 13, fontWeight: 600, color: palette('blue-39') }}>
                    {chart.resistanceLevels.map(v => `¥${v}`).join(' / ')}
                  </div>
                </div>
              )}
              <div className="ml-auto">
                <div style={{ fontSize: 11, color: palette('blue-27'), marginBottom: 3 }}>{uiText('auto.components.1828')}</div>
                <div
                  style={{
                    fontSize: 13,
                    fontWeight: 600,
                    color: plan.t0Feasible ? palette('green-10') : palette('red-09'),
                  }}
                >
                  {plan.t0Feasible ? uiText('auto.components.1829') : uiText('auto.components.1830')}
                </div>
              </div>
            </div>

            {/* 风险提示 */}
            {plan.riskWarnings.length > 0 && (
              <div className="flex flex-col gap-1">
                {plan.riskWarnings.map((w, i) => (
                  <div
                    key={i}
                    style={{
                      fontSize: 12,
                      color: palette('blue-39'),
                      padding: '5px 10px',
                      borderRadius: 6,
                      background: 'rgba(255,255,255,0.03)',
                      borderLeft: '2px solid rgba(248,250,252,0.15)',
                    }}
                  >
                    {w}
                  </div>
                ))}
              </div>
            )}
          </div>
        </>
      )}

      <style>{`
        @keyframes spin { to { transform: rotate(360deg); } }
      `}</style>
    </div>
  );
}

export default ConflictSignalAdvisory;
