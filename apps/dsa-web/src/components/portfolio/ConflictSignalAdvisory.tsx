import { useCallback, useEffect, useState } from 'react';
import { portfolioApi } from '../../api/portfolio';
import type {
  AdvisoryPhase,
  AdvisoryUrgencyLevel,
  PositionAdvisoryResponse,
} from '../../types/portfolio';

// ---------------------------------------------------------------------------
// 样式常量
// ---------------------------------------------------------------------------

const URGENCY_CONFIG: Record<
  AdvisoryUrgencyLevel,
  { bg: string; border: string; badge: string; icon: string; dot: string }
> = {
  critical: {
    bg: 'rgba(239,68,68,0.08)',
    border: '#ef4444',
    badge: 'linear-gradient(135deg,#ef4444,#dc2626)',
    icon: '⚡',
    dot: '#ef4444',
  },
  high: {
    bg: 'rgba(249,115,22,0.08)',
    border: '#f97316',
    badge: 'linear-gradient(135deg,#f97316,#ea580c)',
    icon: '🔴',
    dot: '#f97316',
  },
  medium: {
    bg: 'rgba(234,179,8,0.08)',
    border: '#eab308',
    badge: 'linear-gradient(135deg,#eab308,#ca8a04)',
    icon: '🟡',
    dot: '#eab308',
  },
  low: {
    bg: 'rgba(34,197,94,0.08)',
    border: '#22c55e',
    badge: 'linear-gradient(135deg,#22c55e,#16a34a)',
    icon: '🟢',
    dot: '#22c55e',
  },
};

const ACTION_LABELS: Record<string, string> = {
  reduce: '减仓',
  sell: '清仓',
  hold: '持有',
  add: '加仓',
  monitor: '观察等待',
};

const ACTION_COLORS: Record<string, string> = {
  reduce: '#f97316',
  sell: '#ef4444',
  hold: '#22c55e',
  add: '#3b82f6',
  monitor: '#8b5cf6',
};

const PRIORITY_LABELS: Record<string, { label: string; color: string }> = {
  immediate: { label: '立即执行', color: '#ef4444' },
  conditional: { label: '条件触发', color: '#f97316' },
  optional: { label: '参考建议', color: '#8b5cf6' },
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
        color: isLoss ? '#ef4444' : '#22c55e',
      }}
    >
      {isLoss ? '▼' : '▲'} {Math.abs(pct).toFixed(2)}%
    </span>
  );
}

function SignalTag({ label, color, bg }: { label: string; color: string; bg: string }) {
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
        border: `1px solid ${color}44`,
      }}
    >
      {label}
    </span>
  );
}

function PhaseCard({ phase, index }: { phase: AdvisoryPhase; index: number }) {
  const priorityInfo = PRIORITY_LABELS[phase.priority] ?? { label: phase.priority, color: '#64748b' };
  const actionColor = ACTION_COLORS[phase.action] ?? '#64748b';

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
          background: `${actionColor}22`,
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
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6, flexWrap: 'wrap' }}>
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
              background: `${priorityInfo.color}22`,
              color: priorityInfo.color,
              fontWeight: 600,
              flexShrink: 0,
            }}
          >
            {priorityInfo.label}
          </span>
          {phase.quantityHint != null && phase.quantityHint > 0 && (
            <span style={{ fontSize: 12, color: '#94a3b8' }}>
              约 {phase.quantityHint.toLocaleString()} 股
            </span>
          )}
          {phase.targetPrice != null && (
            <span
              style={{
                fontSize: 12,
                color: '#94a3b8',
                background: 'rgba(148,163,184,0.1)',
                padding: '1px 6px',
                borderRadius: 4,
              }}
            >
              目标价 ¥{phase.targetPrice}
            </span>
          )}
        </div>

        <div
          style={{
            fontSize: 12,
            color: '#f59e0b',
            marginBottom: 4,
            display: 'flex',
            alignItems: 'flex-start',
            gap: 4,
          }}
        >
          <span style={{ flexShrink: 0, marginTop: 1 }}>⚡</span>
          <span>触发条件：{phase.condition}</span>
        </div>

        <div style={{ fontSize: 13, color: '#cbd5e1', lineHeight: 1.5 }}>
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
          color: '#94a3b8',
        }}
      >
        <div
          style={{
            width: 18,
            height: 18,
            border: '2px solid #3b82f6',
            borderTopColor: 'transparent',
            borderRadius: '50%',
            animation: 'spin 0.8s linear infinite',
          }}
        />
        正在生成操盘建议分析…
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
          color: '#fca5a5',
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
            color: '#fca5a5',
            cursor: 'pointer',
            fontSize: 12,
          }}
        >
          重试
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
        boxShadow: `0 0 0 1px ${cfg.border}22, 0 8px 32px rgba(0,0,0,0.4)`,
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
          borderBottom: `1px solid ${cfg.border}33`,
        }}
      >
        <span style={{ fontSize: 20 }}>{cfg.icon}</span>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <span style={{ fontSize: 15, fontWeight: 700, color: '#f1f5f9' }}>
              {data.stockName || stockName || symbol} 操盘建议
            </span>
            <span
              style={{
                fontSize: 11,
                padding: '2px 8px',
                borderRadius: 20,
                background: cfg.badge,
                color: '#fff',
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
                  color: '#c084fc',
                  border: '1px solid rgba(168,85,247,0.3)',
                  fontWeight: 600,
                  flexShrink: 0,
                }}
              >
                ⚡ 信号冲突
              </span>
            )}
          </div>
          <div style={{ fontSize: 12, color: '#64748b', marginTop: 2 }}>
            {plan.trackingFrequency}
            {data.generatedAt && (
              <span style={{ marginLeft: 8 }}>
                · 更新于 {new Date(data.generatedAt).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })}
              </span>
            )}
          </div>
        </div>

        <div style={{ display: 'flex', gap: 8, flexShrink: 0 }}>
          <button
            id={`advisory-refresh-${symbol}`}
            onClick={load}
            aria-label="刷新信号冲突提醒"
            style={{
              width: 30,
              height: 30,
              borderRadius: 8,
              background: 'rgba(255,255,255,0.06)',
              border: '1px solid rgba(255,255,255,0.1)',
              color: '#94a3b8',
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
            aria-label={collapsed ? '展开提醒详情' : '收起提醒详情'}
            style={{
              width: 30,
              height: 30,
              borderRadius: 8,
              background: 'rgba(255,255,255,0.06)',
              border: '1px solid rgba(255,255,255,0.1)',
              color: '#94a3b8',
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
              aria-label="关闭提醒"
              style={{
                width: 30,
                height: 30,
                borderRadius: 8,
                background: 'rgba(255,255,255,0.06)',
                border: '1px solid rgba(255,255,255,0.1)',
                color: '#94a3b8',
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
          borderBottom: `1px solid ${cfg.border}22`,
          fontSize: 14,
          color: '#e2e8f0',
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
              <div style={{ fontSize: 12, color: '#64748b', fontWeight: 600, marginBottom: 10, letterSpacing: 1 }}>
                📊 当前持仓
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '8px 16px' }}>
                {[
                  { label: '成本价', value: `¥${pos.avgCost.toFixed(3)}` },
                  { label: '现价', value: `¥${pos.currentPrice.toFixed(3)}` },
                  { label: '持股数量', value: `${pos.quantity.toLocaleString()} 股` },
                  { label: '市值', value: `¥${(pos.marketValue / 10000).toFixed(2)}万` },
                ].map(item => (
                  <div key={item.label}>
                    <div style={{ fontSize: 11, color: '#475569' }}>{item.label}</div>
                    <div style={{ fontSize: 14, fontWeight: 600, color: '#e2e8f0', marginTop: 2 }}>{item.value}</div>
                  </div>
                ))}
              </div>
              <div style={{ marginTop: 10, display: 'flex', alignItems: 'center', gap: 8 }}>
                <span style={{ fontSize: 12, color: '#64748b' }}>浮动盈亏：</span>
                <PnlBadge pct={pos.unrealizedPnlPct} />
                {pos.isFullPosition && (
                  <span
                    style={{
                      fontSize: 11,
                      padding: '2px 7px',
                      borderRadius: 4,
                      background: 'rgba(239,68,68,0.15)',
                      color: '#fca5a5',
                      fontWeight: 600,
                    }}
                  >
                    全仓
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
              <div style={{ fontSize: 12, color: '#64748b', fontWeight: 600, marginBottom: 10, letterSpacing: 1 }}>
                ⚡ 信号冲突分析
              </div>

              {conflict.hasCrisis ? (
                <>
                  <div style={{ display: 'flex', gap: 8, marginBottom: 10, flexWrap: 'wrap' }}>
                    <div style={{ flex: 1 }}>
                      <div style={{ fontSize: 10, color: '#475569', marginBottom: 4 }}>中期信号</div>
                      <SignalTag
                        label={`🟢 ${conflict.buySignalActionLabel ?? conflict.buySignalAction ?? '买入'}`}
                        color="#22c55e"
                        bg="rgba(34,197,94,0.1)"
                      />
                    </div>
                    <div style={{ flex: 1 }}>
                      <div style={{ fontSize: 10, color: '#475569', marginBottom: 4 }}>短期告警</div>
                      <SignalTag
                        label="🔴 离场告警"
                        color="#ef4444"
                        bg="rgba(239,68,68,0.1)"
                      />
                    </div>
                  </div>
                  <div style={{ fontSize: 12, color: '#94a3b8', lineHeight: 1.5, marginBottom: 8 }}>
                    {conflict.timeframeGap}
                  </div>
                </>
              ) : (
                <div style={{ fontSize: 13, color: '#94a3b8', lineHeight: 1.5, marginBottom: 8 }}>
                  {conflict.timeframeGap || '无明显信号冲突'}
                </div>
              )}

              <div
                style={{
                  padding: '8px 10px',
                  borderRadius: 8,
                  background: `${cfg.bg}`,
                  border: `1px solid ${cfg.border}33`,
                  fontSize: 12,
                  color: '#cbd5e1',
                  lineHeight: 1.5,
                }}
              >
                {conflict.conflictReason}
              </div>

              {/* 冲突评分条 */}
              <div style={{ marginTop: 10 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: '#475569', marginBottom: 4 }}>
                  <span>冲突紧迫度</span>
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
          <div style={{ padding: '20px' }}>
            <div
              style={{
                fontSize: 13,
                fontWeight: 700,
                color: '#94a3b8',
                marginBottom: 12,
                letterSpacing: 1,
                display: 'flex',
                alignItems: 'center',
                gap: 8,
              }}
            >
              📋 分阶段操盘方案
              <span style={{ fontSize: 11, fontWeight: 400, color: '#475569' }}>
                （共 {plan.phases.length} 个阶段）
              </span>
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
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
            <div style={{ display: 'flex', gap: 24, marginBottom: 14, flexWrap: 'wrap' }}>
              {plan.stopLoss != null && (
                <div>
                  <div style={{ fontSize: 11, color: '#475569', marginBottom: 3 }}>🛑 止损价</div>
                  <div style={{ fontSize: 16, fontWeight: 700, color: '#ef4444' }}>
                    ¥{plan.stopLoss.toFixed(3)}
                  </div>
                </div>
              )}
              {plan.stopGain != null && (
                <div>
                  <div style={{ fontSize: 11, color: '#475569', marginBottom: 3 }}>🎯 止盈目标</div>
                  <div style={{ fontSize: 16, fontWeight: 700, color: '#22c55e' }}>
                    ¥{plan.stopGain.toFixed(3)}
                  </div>
                </div>
              )}
              {chart.avgCostLine != null && (
                <div>
                  <div style={{ fontSize: 11, color: '#475569', marginBottom: 3 }}>📌 成本线</div>
                  <div style={{ fontSize: 16, fontWeight: 700, color: '#f59e0b' }}>
                    ¥{chart.avgCostLine.toFixed(3)}
                  </div>
                </div>
              )}
              {chart.supportLevels.length > 0 && (
                <div>
                  <div style={{ fontSize: 11, color: '#475569', marginBottom: 3 }}>支撑位</div>
                  <div style={{ fontSize: 13, fontWeight: 600, color: '#94a3b8' }}>
                    {chart.supportLevels.map(v => `¥${v}`).join(' / ')}
                  </div>
                </div>
              )}
              {chart.resistanceLevels.length > 0 && (
                <div>
                  <div style={{ fontSize: 11, color: '#475569', marginBottom: 3 }}>压力位</div>
                  <div style={{ fontSize: 13, fontWeight: 600, color: '#94a3b8' }}>
                    {chart.resistanceLevels.map(v => `¥${v}`).join(' / ')}
                  </div>
                </div>
              )}
              <div style={{ marginLeft: 'auto' }}>
                <div style={{ fontSize: 11, color: '#475569', marginBottom: 3 }}>T+0操作</div>
                <div
                  style={{
                    fontSize: 13,
                    fontWeight: 600,
                    color: plan.t0Feasible ? '#22c55e' : '#ef4444',
                  }}
                >
                  {plan.t0Feasible ? '✓ 可考虑' : '✕ 不建议'}
                </div>
              </div>
            </div>

            {/* 风险提示 */}
            {plan.riskWarnings.length > 0 && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                {plan.riskWarnings.map((w, i) => (
                  <div
                    key={i}
                    style={{
                      fontSize: 12,
                      color: '#94a3b8',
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
