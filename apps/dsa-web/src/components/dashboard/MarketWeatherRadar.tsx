import React, { useEffect, useRef, useState } from 'react';
import { motion } from 'motion/react';
import { TrendingUp, TrendingDown, Minus } from 'lucide-react';
import { UiLanguageToggle } from '../i18n/UiLanguageToggle';
import { ThemeToggle } from '../theme/ThemeToggle';


interface MarketWeatherRadarProps {
  score?: number;       // 0 to 100
  trend?: 'up' | 'down' | 'flat';
  historyScores?: number[];  // 最近 N 次复盘情绪分数（用于迷你折线）
  children?: React.ReactNode;
}

/** 根据分数返回情绪类别 */
function getSentiment(score: number | undefined): 'greed' | 'neutral' | 'fear' | 'unknown' {
  if (score === undefined) return 'unknown';
  if (score >= 60) return 'greed';
  if (score <= 40) return 'fear';
  return 'neutral';
}

/** 情绪 → 颜色主题 */
const SENTIMENT_THEME = {
  greed:   { arc: '#22c55e', glow: 'rgba(34,197,94,0.25)',  label: '乐观', bg: 'rgba(34,197,94,0.06)'   },
  neutral: { arc: '#a78bfa', glow: 'rgba(167,139,250,0.25)', label: '中性', bg: 'rgba(167,139,250,0.06)' },
  fear:    { arc: '#ef4444', glow: 'rgba(239,68,68,0.25)',   label: '悲观', bg: 'rgba(239,68,68,0.06)'   },
  unknown: { arc: '#64748b', glow: 'rgba(100,116,139,0.12)', label: '待分析', bg: 'transparent' },
} as const;

/** 情绪描述文字 */
function getSentimentText(score: number | undefined): string {
  if (score === undefined) return '暂无数据，请运行复盘';
  if (score >= 75) return '市场极度乐观，注意高位风险';
  if (score >= 60) return '市场情绪偏向乐观，适合持股或寻找机会';
  if (score <= 25) return '市场极度悲观，可关注超跌反弹';
  if (score <= 40) return '市场情绪低迷，建议防守为主';
  return '市场震荡，观望情绪浓厚';
}

/**
 * SVG 弧形仪表盘路径计算
 * 半径 r，圆心 (cx, cy)，起始角度 startAngle，终止角度 endAngle（均为角度制）
 */
function arcPath(
  cx: number, cy: number, r: number,
  startAngle: number, endAngle: number,
): string {
  const toRad = (deg: number) => (deg * Math.PI) / 180;
  const x1 = cx + r * Math.cos(toRad(startAngle));
  const y1 = cy + r * Math.sin(toRad(startAngle));
  const x2 = cx + r * Math.cos(toRad(endAngle));
  const y2 = cy + r * Math.sin(toRad(endAngle));
  const largeArc = endAngle - startAngle > 180 ? 1 : 0;
  return `M ${x1} ${y1} A ${r} ${r} 0 ${largeArc} 1 ${x2} ${y2}`;
}

/** 迷你折线图 SVG */
const MiniSparkline: React.FC<{
  scores: number[];
  color: string;
}> = ({ scores, color }) => {
  if (scores.length < 2) return null;
  const w = 80, h = 28, pad = 2;
  const min = Math.min(...scores);
  const max = Math.max(...scores);
  const range = max - min || 1;
  const pts = scores.map((v, i) => {
    const x = pad + (i / (scores.length - 1)) * (w - pad * 2);
    const y = h - pad - ((v - min) / range) * (h - pad * 2);
    return `${x},${y}`;
  });
  const polyline = pts.join(' ');
  // 填充区域
  const fillPts = `${pad},${h - pad} ${polyline} ${w - pad},${h - pad}`;
  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} aria-hidden="true" style={{ overflow: 'visible' }}>
      <defs>
        <linearGradient id="sparkGrad" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity="0.22" />
          <stop offset="100%" stopColor={color} stopOpacity="0" />
        </linearGradient>
      </defs>
      <polygon points={fillPts} fill="url(#sparkGrad)" />
      <polyline
        points={polyline}
        fill="none"
        stroke={color}
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      {/* 最新点高亮 */}
      {pts.length > 0 && (() => {
        const last = pts[pts.length - 1].split(',');
        return (
          <circle
            cx={parseFloat(last[0])}
            cy={parseFloat(last[1])}
            r="2.5"
            fill={color}
            fillOpacity="0.9"
          />
        );
      })()}
    </svg>
  );
};

/** 数字滚动动画 hook */
function useCountUp(target: number | undefined, duration = 800): number | undefined {
  const [current, setCurrent] = useState<number | undefined>(target);
  const rafRef  = useRef<number | null>(null);
  const fromRef = useRef<number>(0);
  const prevTargetRef = useRef<number | undefined>(target);

  useEffect(() => {
    // target 没变就不启动动画
    if (prevTargetRef.current === target) return;
    prevTargetRef.current = target;

    // target 变为 undefined 时，用 requestAnimationFrame 延迟更新，避免 effect 内同步 setState
    if (target === undefined) {
      const id = requestAnimationFrame(() => setCurrent(undefined));
      return () => cancelAnimationFrame(id);
    }

    const from = fromRef.current;
    if (from === target) return;

    const startTime = performance.now();

    const animate = (now: number) => {
      const elapsed = now - startTime;
      const progress = Math.min(elapsed / duration, 1);
      // easeOutCubic
      const eased = 1 - Math.pow(1 - progress, 3);
      const value = Math.round(from + (target - from) * eased);
      setCurrent(value);
      if (progress < 1) {
        rafRef.current = requestAnimationFrame(animate);
      } else {
        fromRef.current = target;
      }
    };

    if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    rafRef.current = requestAnimationFrame(animate);

    return () => {
      if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    };
  }, [target, duration]);

  return current;
}

export const MarketWeatherRadar: React.FC<MarketWeatherRadarProps> = ({
  score,
  trend,
  historyScores = [],
  children,
}) => {
  const sentiment = getSentiment(score);
  const theme = SENTIMENT_THEME[sentiment];
  const animatedScore = useCountUp(score);

  // SVG 仪表盘参数
  const cx = 56, cy = 56, r = 44;
  const startAngle = 135, endAngle = 405; // 270° 弧度
  const totalArc = endAngle - startAngle;  // 270

  // 轨道路径（灰色底弧）
  const trackPath = arcPath(cx, cy, r, startAngle, endAngle);

  // 进度弧（基于分数）
  const progress = score !== undefined ? Math.max(0, Math.min(100, score)) / 100 : 0;
  const progressEnd = startAngle + totalArc * progress;
  const progressPath = score !== undefined
    ? arcPath(cx, cy, r, startAngle, progressEnd)
    : '';

  // 弧线总周长（用于 stroke-dasharray 动画）
  const arcLen = 2 * Math.PI * r * (totalArc / 360);

  // 信号灯数据
  const signals = [
    {
      key: 'sentiment',
      label: '情绪',
      state: sentiment === 'greed' ? 'bullish' : sentiment === 'fear' ? 'bearish' : 'neutral',
      desc: sentiment === 'greed' ? '偏多' : sentiment === 'fear' ? '偏空' : '中性',
    },
    {
      key: 'trend',
      label: '趋势',
      state: trend === 'up' ? 'bullish' : trend === 'down' ? 'bearish' : score !== undefined ? 'neutral' : 'inactive',
      desc: trend === 'up' ? '向上' : trend === 'down' ? '向下' : score !== undefined ? '震荡' : '--',
    },
    {
      key: 'momentum',
      label: '力度',
      state: score !== undefined
        ? (score >= 70 || score <= 30 ? 'bullish' : score >= 50 || score < 50 ? 'neutral' : 'bearish')
        : 'inactive',
      desc: score !== undefined
        ? (score >= 70 ? '强势' : score <= 30 ? '弱势' : '一般')
        : '--',
    },
  ];

  const trendIcon = trend === 'up'
    ? <TrendingUp  className="w-3.5 h-3.5" />
    : trend === 'down'
    ? <TrendingDown className="w-3.5 h-3.5" />
    : <Minus        className="w-3.5 h-3.5" />;

  const trendColor = trend === 'up'
    ? 'text-red-500'
    : trend === 'down'
    ? 'text-green-500'
    : 'text-muted-text';

  const trendText = trend === 'up' ? '情绪回暖' : trend === 'down' ? '情绪降温' : '情绪平稳';

  return (
    <motion.div
      initial={{ opacity: 0, y: -6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.4, ease: 'easeOut' }}
      className="relative flex flex-row items-center justify-between gap-2 sm:gap-5 p-3 sm:p-5 mb-4 overflow-hidden border shadow-xl backdrop-blur-xl bg-card/70 border-border/30 rounded-2xl sm:rounded-3xl transition-all duration-300 hover:shadow-2xl hover:border-border/50"
      style={{ background: theme.bg !== 'transparent' ? `color-mix(in srgb, ${theme.bg} 80%, transparent)` : undefined }}
    >
      {/* 极光背景光晕 */}
      <div
        className="animate-aurora pointer-events-none absolute top-0 right-0 w-48 h-48 rounded-full blur-3xl -translate-y-1/2 translate-x-1/3"
        style={{ background: theme.glow }}
        aria-hidden="true"
      />

      {/* ── 左侧区块：仪表盘 + 标题描述 ── */}
      <div className="flex items-center gap-2 sm:gap-4 flex-1 min-w-0">
        <div className="relative w-14 h-14 sm:w-28 sm:h-28 flex-shrink-0">
          <svg
            viewBox="0 0 112 112"
            className="w-full h-full"
            style={{ overflow: 'visible' }}
            aria-label={`市场情绪仪表盘，当前分数 ${animatedScore ?? '--'}`}
          >
            {/* 发光滤镜 */}
            <defs>
              <filter id="arcGlow">
                <feGaussianBlur stdDeviation="2.5" result="blur" />
                <feMerge>
                  <feMergeNode in="blur" />
                  <feMergeNode in="SourceGraphic" />
                </feMerge>
              </filter>
            </defs>

            {/* 底弧（轨道） */}
            <path
              d={trackPath}
              fill="none"
              stroke="rgba(128,128,128,0.15)"
              strokeWidth="6"
              strokeLinecap="round"
            />

            {/* 进度弧（带动画） */}
            {progressPath && (
              <path
                d={progressPath}
                fill="none"
                stroke={theme.arc}
                strokeWidth="6"
                strokeLinecap="round"
                filter="url(#arcGlow)"
                style={{
                  strokeDasharray:  arcLen * progress,
                  strokeDashoffset: 0,
                  transition:       'stroke-dasharray 0.9s cubic-bezier(0.34, 1.56, 0.64, 1)',
                }}
              />
            )}

            {/* 中心分数 */}
            <text
              x="56" y="52"
              textAnchor="middle"
              dominantBaseline="middle"
              fontSize="22"
              fontWeight="800"
              fontFamily="monospace"
              fill={theme.arc}
            >
              {animatedScore ?? '--'}
            </text>

            {/* 分数副标签 */}
            <text
              x="56" y="68"
              textAnchor="middle"
              fontSize="10"
              fill="currentColor"
              style={{ fill: 'rgba(128,128,128,0.7)' }}
            >
              / 100
            </text>

            {/* 情绪标签 */}
            <text
              x="56" y="82"
              textAnchor="middle"
              fontSize="9"
              fontWeight="600"
              style={{ fill: theme.arc, letterSpacing: '0.05em' }}
            >
              {theme.label}
            </text>
          </svg>
        </div>

        {/* 标题 + 描述 */}
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2 mb-0.5 sm:mb-1">
            <h2 className="text-[10px] sm:text-xs font-semibold tracking-widest uppercase text-muted-text m-0">
              大盘天气预报
            </h2>
            <div className="flex items-center gap-1 opacity-70 hover:opacity-100 transition-opacity transform scale-75 origin-left">
              <UiLanguageToggle />
              <ThemeToggle variant="icon" />
            </div>
          </div>
          <p className="text-xs sm:text-sm font-semibold text-foreground leading-snug">
            {getSentimentText(score)}
          </p>
        </div>
      </div>

      {/* ── 右侧区块：趋势走势 + 信号灯 ── */}
      <div className="flex flex-row items-center justify-end gap-3 sm:gap-6 pt-0 border-0 flex-shrink-0">
        
        {/* 趋势 + 迷你折线 */}
        <div className="flex flex-col gap-1 sm:gap-2">
          <div className="flex items-center gap-1 text-[10px] sm:text-xs font-medium" style={{ color: theme.arc }}>
            {trend !== undefined && (
              <span className={trendColor}>{trendIcon}</span>
            )}
            <span>{trendText}</span>
          </div>

          {historyScores.length >= 2 && (
            <div className="flex flex-col gap-0.5 hidden sm:flex">
              <span className="text-[9px] text-muted-text uppercase tracking-wide hidden sm:inline-block">近期走势</span>
              <MiniSparkline scores={historyScores} color={theme.arc} />
            </div>
          )}
        </div>

        {/* 信号灯 */}
        <div className="flex flex-col gap-1 sm:gap-2 items-end">
          {signals.map((sig) => (
            <div key={sig.key} className="flex items-center gap-1.5">
              <span
                className={`market-signal-dot ${sig.state}`}
                aria-label={`${sig.label}状态：${sig.desc}`}
              />
              <div className="flex flex-col leading-none">
                <span className="hidden sm:block text-[8px] sm:text-[9px] text-muted-text uppercase tracking-wide">{sig.label}</span>
                <span className="text-[9px] sm:text-[11px] font-medium text-foreground">{sig.desc}</span>
              </div>
            </div>
          ))}
        </div>
        {children && (
          <div className="ml-2 pl-2 border-l border-border/30 flex items-center justify-center">
            {children}
          </div>
        )}
      </div>
    </motion.div>
  );
};
// CACHE_BUST=1784168128
