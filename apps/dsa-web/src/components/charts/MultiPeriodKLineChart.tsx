import type React from 'react';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import {
  createChart, ColorType, CrosshairMode, LineStyle,
  CandlestickSeries, LineSeries, AreaSeries, HistogramSeries, createSeriesMarkers,
  type IChartApi, type ISeriesApi, type SeriesType, type Time, type MouseEventParams,
} from 'lightweight-charts';
import type { KLinePeriodData, KLinePeriod } from '../../api/kline';
import { calcMA5Strategy, type BarSignal } from '../../utils/ma5Strategy';
import { useRealtimeQuote } from '../../hooks';
import { Maximize, Minimize, Eye, EyeOff, AlertTriangle, CheckCircle, XCircle, Bell, BellOff } from 'lucide-react';

const PERIOD_LABELS: Record<string, string> = {
  day: '日线', week: '周线', month: '月线',
  '60min': '60分', '30min': '30分', '15min': '15分', '5min': '5分', '1min': '分时'
};

function toChartTime(dateStr: string, isMinute: boolean): Time {
  if (isMinute) {
    const parts = dateStr.split(' ');
    const datePart = parts[0];
    const timePart = parts[1] || '00:00';
    return (new Date(`${datePart}T${timePart}:00Z`).getTime() / 1000) as Time;
  }
  return dateStr.split(' ')[0] as Time;
}

function fmtVol(v: number): string {
  if (v >= 1e8) return (v / 1e8).toFixed(2) + '亿';
  if (v >= 1e4) return (v / 1e4).toFixed(2) + '万';
  return String(v);
}

export interface MultiPeriodKLineChartProps {
  stockCode: string;
  stockName?: string;
  periods: KLinePeriodData[];
  activePeriod?: KLinePeriod;
  showMACD?: boolean;
  height?: number;
  onAnnotationClick?: (reportId: number) => void;
  isDark?: boolean;
  className?: string;
}

const SIGNAL_COLORS: Record<string, string> = {
  big_yang: '#ff4d4f',
  buy_point: '#52c41a',
  half_sell: '#faad14',
  break_ma5: '#ff7a00',
  clear_all: '#cf1322',
};

const SIGNAL_SHAPES: Record<string, 'arrowUp' | 'arrowDown' | 'circle'> = {
  big_yang: 'circle',
  buy_point: 'arrowUp',
  half_sell: 'arrowDown',
  break_ma5: 'arrowDown',
  clear_all: 'arrowDown',
};

export const MultiPeriodKLineChart: React.FC<MultiPeriodKLineChartProps> = ({
  stockCode, stockName, periods, activePeriod: activePeriodProp, height = 420,
  onAnnotationClick, isDark, className = '',
}) => {
  const containerRef = useRef<HTMLDivElement>(null);
  const volContainerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const volChartRef = useRef<IChartApi | null>(null);
  const candleRef = useRef<ISeriesApi<SeriesType> | null>(null);
  const vwapRef = useRef<ISeriesApi<SeriesType> | null>(null);
  const ma5Ref = useRef<ISeriesApi<SeriesType> | null>(null);
  const ma10Ref = useRef<ISeriesApi<SeriesType> | null>(null);
  const ma20Ref = useRef<ISeriesApi<SeriesType> | null>(null);
  const volSeriesRef = useRef<ISeriesApi<SeriesType> | null>(null);

  const [isFullscreen, setIsFullscreen] = useState(false);
  const [showMA10, setShowMA10] = useState(false);
  const [showMA20, setShowMA20] = useState(false);
  const [showVolume, setShowVolume] = useState(true);
  const [alertPrice, setAlertPrice] = useState('');
  const [showAlertInput, setShowAlertInput] = useState(false);
  const [alertLines, setAlertLines] = useState<Array<{ price: number; id: string }>>([]);
  const activePeriod = activePeriodProp ?? (periods[0]?.period as KLinePeriod) ?? 'day';
  const [selectedPeriod, setSelectedPeriod] = useState<KLinePeriod>(activePeriod);
  const [tooltip, setTooltip] = useState<{
    date: string;
    open: number;
    high: number;
    low: number;
    close: number;
    changePct: number;
    isUp: boolean;
    volume?: number;
    volumeRatio?: number;
    amount?: number;
  } | null>(null);

  const dark = isDark ?? document.documentElement.classList.contains('dark');
  const bgColor = 'transparent';
  const textColor = dark ? '#d1d5db' : '#374151';
  const gridColor = dark ? 'rgba(255,255,255,0.06)' : 'rgba(0,0,0,0.06)';

  const activePData = useMemo(() => periods.find((p) => p.period === selectedPeriod), [periods, selectedPeriod]);
  const strategy = useMemo(() => activePData ? calcMA5Strategy(activePData.bars) : null, [activePData]);

  const activePDataRef = useRef(activePData);
  const selectedPeriodRef = useRef(selectedPeriod);
  useEffect(() => {
    activePDataRef.current = activePData;
    selectedPeriodRef.current = selectedPeriod;
  }, [activePData, selectedPeriod]);

  // 引入实时行情
  const { quote } = useRealtimeQuote(stockCode, { enabled: true });

  // 初始化图表
  useLayoutEffect(() => {
    if (!containerRef.current) return;
    const chart = createChart(containerRef.current, {
      layout: { background: { type: ColorType.Solid, color: bgColor }, textColor, fontSize: 11 },
      grid: { vertLines: { color: gridColor, style: LineStyle.SparseDotted }, horzLines: { color: gridColor, style: LineStyle.SparseDotted } },
      crosshair: { 
        mode: CrosshairMode.Normal,
        vertLine: { width: 1, color: dark ? '#555' : '#aaa', style: LineStyle.Dashed, labelBackgroundColor: dark ? '#333' : '#666' },
        horzLine: { width: 1, color: dark ? '#555' : '#aaa', style: LineStyle.Dashed, labelBackgroundColor: dark ? '#333' : '#666' }
      },
      rightPriceScale: { borderColor: gridColor, scaleMargins: { top: 0.1, bottom: 0.1 } },
      timeScale: { borderColor: gridColor, timeVisible: true, secondsVisible: false, rightOffset: 0, fixRightEdge: true },
      width: containerRef.current.clientWidth, height,
    });
    chartRef.current = chart;

    chart.subscribeCrosshairMove((param: MouseEventParams) => {
      if (!param.point || !param.time || !candleRef.current) { setTooltip(null); return; }
      const pData = activePDataRef.current;
      
      let dateStr = '';
      if (typeof param.time === 'number') {
         const d = new Date(param.time * 1000);
         const yr = d.getUTCFullYear();
         const mo = String(d.getUTCMonth() + 1).padStart(2, '0');
         const da = String(d.getUTCDate()).padStart(2, '0');
         const hr = String(d.getUTCHours()).padStart(2, '0');
         const mi = String(d.getUTCMinutes()).padStart(2, '0');
         dateStr = `${yr}-${mo}-${da} ${hr}:${mi}`;
      } else if (typeof param.time === 'object') {
         dateStr = `${param.time.year}-${String(param.time.month).padStart(2, '0')}-${String(param.time.day).padStart(2, '0')}`;
      } else {
         dateStr = String(param.time);
      }
      
      const rawBar = pData?.bars.find((b) => b.date === dateStr || b.date.startsWith(dateStr));
      if (rawBar && rawBar.open != null && rawBar.close != null) {
        const changePct = ((rawBar.close - rawBar.open) / rawBar.open) * 100;
        setTooltip({
          date: rawBar.date,
          open: rawBar.open,
          high: rawBar.high || rawBar.close,
          low: rawBar.low || rawBar.close,
          close: rawBar.close,
          changePct,
          isUp: rawBar.close >= rawBar.open,
          volume: rawBar.volume,
          volumeRatio: rawBar.volumeRatio,
          amount: rawBar.amount,
        });
      } else {
        setTooltip(null);
      }
    });
    // 同步成交量图十字线
    if (volChartRef.current) {
      chart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
        if (range) try { volChartRef.current?.timeScale().setVisibleLogicalRange(range); } catch {/**/}
      });
    }

    const observer = new ResizeObserver((entries) => {
      const w = Math.floor(entries[0]?.contentRect.width ?? 0);
      if (w > 0) { try { chart.applyOptions({ width: w }); } catch { /**/ } }
    });
    observer.observe(containerRef.current);

    return () => { observer.disconnect(); chart.remove(); chartRef.current = null; };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dark]);

  // 渲染数据
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || !activePData || activePData.bars.length === 0) return;

    // 清除旧系列
    [candleRef, vwapRef, ma5Ref, ma10Ref, ma20Ref].forEach((r) => {
      if (r.current) { try { chart.removeSeries(r.current); } catch { /**/ } r.current = null; }
    });

    const validBars = activePData.bars.filter((b) => b.open != null && b.close != null);
    
    // 如果是分时线 (1min)，则渲染为主线图 + 均价线
    if (selectedPeriod === '1min') {
      const areaSeries = chart.addSeries(AreaSeries, {
        lineColor: '#2196f3',
        topColor: 'rgba(33, 150, 243, 0.4)',
        bottomColor: 'rgba(33, 150, 243, 0.0)',
        lineWidth: 2,
        priceLineVisible: true,
      });
      candleRef.current = areaSeries;
      const areaData = validBars.map((b) => ({ time: toChartTime(b.date, true), value: b.close! }));
      areaSeries.setData(areaData);
      
      // 均价线计算 (VWAP: sum(close*volume)/sum(volume))
      const vwapSeries = chart.addSeries(LineSeries, {
        color: '#FFD700',
        lineWidth: 1,
        lineStyle: LineStyle.Solid,
        priceLineVisible: false,
        lastValueVisible: true,
        title: '均价',
      });
      vwapRef.current = vwapSeries;
      let cumVol = 0;
      let cumAmount = 0;
      const vwapData = validBars.map((b) => {
        const vol = b.volume || 0;
        cumVol += vol;
        cumAmount += (b.close || 0) * vol;
        return {
          time: toChartTime(b.date, true),
          value: cumVol > 0 ? cumAmount / cumVol : b.close!
        };
      });
      vwapSeries.setData(vwapData);
      
      // 昨收基准线 (用第一个K线的开盘价作为近似昨收)
      if (validBars.length > 0) {
        const basePrice = validBars[0].open!;
        areaSeries.createPriceLine({
          price: basePrice,
          color: dark ? 'rgba(255, 255, 255, 0.4)' : 'rgba(0, 0, 0, 0.4)',
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: false,
        });
      }
    } else {
      // 蜡烛图
      const candle = chart.addSeries(CandlestickSeries, {
        upColor: '#ef5350', downColor: '#26a69a',
        borderUpColor: '#ef5350', borderDownColor: '#26a69a',
        wickUpColor: '#ef5350', wickDownColor: '#26a69a',
      });
      candleRef.current = candle;
      const isMinute = selectedPeriod !== 'day' && selectedPeriod !== 'week' && selectedPeriod !== 'month';
      const candles = validBars.map((b) => ({ time: toChartTime(b.date, isMinute), open: b.open!, high: b.high!, low: b.low!, close: b.close! }));
      candle.setData(candles);

      // 贴价预警线
      for (const al of alertLines) {
        try {
          candle.createPriceLine({
            price: al.price,
            color: '#faad14',
            lineWidth: 1,
            lineStyle: LineStyle.Dashed,
            axisLabelVisible: true,
            title: `预警 ${al.price}`,
          });
        } catch {/**/}
      }
    }

    // MA均线：仅在非分时线下显示
    if (selectedPeriod !== '1min') {
      // MA5（主力均线，始终显示，橙色加粗）
      const ma5Series = chart.addSeries(LineSeries, {
        color: '#f97316', lineWidth: 2, lineStyle: LineStyle.Solid,
        priceLineVisible: false, lastValueVisible: true, title: 'MA5',
      });
      ma5Ref.current = ma5Series;
      const ma5Data = activePData.bars.filter((b) => b.ma5 != null).map((b) => ({ time: toChartTime(b.date, false), value: b.ma5! }));
      ma5Series.setData(ma5Data);

      // MA10（可选）
      const ma10Series = chart.addSeries(LineSeries, {
        color: '#8b5cf6', lineWidth: 1, lineStyle: LineStyle.Dashed,
        priceLineVisible: false, lastValueVisible: false, title: 'MA10', visible: showMA10,
      });
      ma10Ref.current = ma10Series;
      const ma10Data = activePData.bars.filter((b) => b.ma10 != null).map((b) => ({ time: toChartTime(b.date, false), value: b.ma10! }));
      ma10Series.setData(ma10Data);

      // MA20（可选）
      const ma20Series = chart.addSeries(LineSeries, {
        color: '#06b6d4', lineWidth: 1, lineStyle: LineStyle.Dotted,
        priceLineVisible: false, lastValueVisible: false, title: 'MA20', visible: showMA20,
      });
      ma20Ref.current = ma20Series;
      const ma20Data = activePData.bars.filter((b) => b.ma20 != null).map((b) => ({ time: toChartTime(b.date, false), value: b.ma20! }));
      ma20Series.setData(ma20Data);
    }

    // 五大规则信号标记
    if (strategy && strategy.signals.length > 0) {
      const signalsByDate = new Map<string, BarSignal[]>();
      strategy.signals.forEach((s) => {
        if (!signalsByDate.has(s.date)) signalsByDate.set(s.date, []);
        signalsByDate.get(s.date)!.push(s);
      });

      const isMinute = selectedPeriod !== 'day' && selectedPeriod !== 'week' && selectedPeriod !== 'month';
      const markers = Array.from(signalsByDate.entries()).flatMap(([date, sigs]) =>
        sigs.map((s, idx) => ({
          time: toChartTime(date, isMinute),
          position: (s.type === 'buy_point' || s.type === 'big_yang') ? 'belowBar' as const : 'aboveBar' as const,
          shape: SIGNAL_SHAPES[s.type] ?? ('circle' as const),
          color: SIGNAL_COLORS[s.type] ?? '#888',
          text: idx === 0 ? ({
            big_yang: '阳', buy_point: '买', half_sell: '减', break_ma5: '警', clear_all: '清',
          }[s.type] ?? '') : '',
          size: s.type === 'buy_point' || s.type === 'clear_all' ? 2 : 1.5,
        }))
      ).sort((a, b) => String(a.time) < String(b.time) ? -1 : 1);

      if (candleRef.current) {
        try { createSeriesMarkers(candleRef.current, markers); } catch { /**/ }
      }
    }

    // 显示最近60根，分时图默认显示一天(240根)
    const total = validBars.length;
    const from = Math.max(0, total - (selectedPeriod === '1min' ? 240 : 60));
    setTimeout(() => {
      try { chart.timeScale().setVisibleLogicalRange({ from: from as any, to: total as any }); } catch { /**/ }
    }, 60);
  }, [activePData, strategy, showMA10, showMA20, selectedPeriod, dark, alertLines, stockCode, stockName]);

  // 实时更新最后一个K线
  useEffect(() => {
    if (!quote || !activePData || activePData.bars.length === 0) return;
    const lastBar = activePData.bars[activePData.bars.length - 1];
    
    // 如果日期匹配（如果是日K，日期匹配；如果是分钟，我们简单将当前价格合并到最后一个bar。严格来说分钟需匹配时间，这里先做粗略覆盖，保证视觉上跳动）
    if (selectedPeriod === 'day' && quote.updatedAt && !lastBar.date.startsWith(quote.updatedAt.split('T')[0])) return;

    const newClose = quote.price ?? lastBar.close ?? 0;
    const newHigh = Math.max(lastBar.high || newClose, newClose);
    const newLow = Math.min(lastBar.low || newClose, newClose);

    try {
      const isMinute = selectedPeriod !== 'day' && selectedPeriod !== 'week' && selectedPeriod !== 'month';
      if (selectedPeriod === '1min' && candleRef.current) {
        candleRef.current.update({ time: toChartTime(lastBar.date, true), value: newClose });
      } else if (candleRef.current) {
        candleRef.current.update({ time: toChartTime(lastBar.date, isMinute), open: lastBar.open!, high: newHigh, low: newLow, close: newClose });
      }
      
      // 更新成交量
      if (volSeriesRef.current && quote.volume != null) {
        const isUp = newClose >= lastBar.open!;
        volSeriesRef.current.update({
          time: toChartTime(lastBar.date, isMinute),
          value: Math.max(lastBar.volume || 0, quote.volume),
          color: isUp ? 'rgba(239,83,80,0.7)' : 'rgba(38,166,154,0.7)',
        });
      }
    } catch {/**/}
  }, [quote, activePData, selectedPeriod]);

  // 成交量副图渲染
  useEffect(() => {
    if (!volContainerRef.current || !showVolume) return;
    
    const existingChart = volChartRef.current;
    if (existingChart) { try { existingChart.remove(); } catch {/**/} volChartRef.current = null; }
    if (volSeriesRef.current) volSeriesRef.current = null;
    if (!activePData || activePData.bars.length === 0) return;

    const textColor = dark ? '#d1d5db' : '#374151';
    const gridColor = dark ? 'rgba(255,255,255,0.06)' : 'rgba(0,0,0,0.06)';
    const vc = createChart(volContainerRef.current, {
      layout: { background: { type: ColorType.Solid, color: 'transparent' }, textColor, fontSize: 10 },
      grid: { vertLines: { color: 'transparent' }, horzLines: { color: gridColor } },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderColor: gridColor, scaleMargins: { top: 0.1, bottom: 0 } },
      timeScale: { borderColor: gridColor, timeVisible: true, secondsVisible: false, rightOffset: 0, fixRightEdge: true },
      handleScale: false,
      width: volContainerRef.current.clientWidth,
      height: 80,
    });
    volChartRef.current = vc;

    const volBars = activePData.bars.filter((b) => b.volume != null && b.open != null && b.close != null);
    const volSeries = vc.addSeries(HistogramSeries, { priceFormat: { type: 'volume' }, color: '#26a69a' });
    volSeriesRef.current = volSeries;
    const isMinute = selectedPeriod !== 'day' && selectedPeriod !== 'week' && selectedPeriod !== 'month';
    volSeries.setData(volBars.map((b) => ({
      time: toChartTime(b.date, isMinute),
      value: b.volume!,
      color: (b.close! >= b.open!) ? 'rgba(239,83,80,0.7)' : 'rgba(38,166,154,0.7)',
    })));

    // 同步主图时间轴
    if (chartRef.current) {
      const range = chartRef.current.timeScale().getVisibleLogicalRange();
      if (range) try { vc.timeScale().setVisibleLogicalRange(range); } catch {/**/}
      chartRef.current.timeScale().subscribeVisibleLogicalRangeChange((r) => {
        if (r) try { vc.timeScale().setVisibleLogicalRange(r); } catch {/**/}
      });
    }

    const obs = new ResizeObserver((entries) => {
      const w = Math.floor(entries[0]?.contentRect.width ?? 0);
      if (w > 0) try { vc.applyOptions({ width: w }); } catch {/**/}
    });
    obs.observe(volContainerRef.current);
    return () => { obs.disconnect(); try { vc.remove(); } catch {/**/} volChartRef.current = null; };
  }, [activePData, showVolume, selectedPeriod, dark]);

  // 同步外部 activePeriod
  useEffect(() => {
    if (activePeriodProp && activePeriodProp !== selectedPeriod) setSelectedPeriod(activePeriodProp);
  }, [activePeriodProp, selectedPeriod]);

  const handleTooltipClick = useCallback(() => {
    if (tooltip && onAnnotationClick) {
      const bar = activePData?.bars.find((b) => b.date === tooltip.date);
      if (bar?.reportId) onAnnotationClick(bar.reportId);
    }
  }, [tooltip, onAnnotationClick, activePData]);

  // 入场状态样式
  const statusStyle = strategy ? {
    allowed: { bg: 'bg-green-500/15 border-green-500/40', text: 'text-green-400', icon: <CheckCircle className="h-4 w-4" />, label: '✅ 可以入场' },
    caution: { bg: 'bg-yellow-500/15 border-yellow-500/40', text: 'text-yellow-400', icon: <AlertTriangle className="h-4 w-4" />, label: '⚠️ 谨慎观望' },
    forbidden: { bg: 'bg-red-500/15 border-red-500/40', text: 'text-red-400', icon: <XCircle className="h-4 w-4" />, label: '🚫 禁止入场' },
  }[strategy.entryStatus] : null;

  return (
    <div className={`flex flex-col gap-2 ${isFullscreen ? 'fixed inset-0 z-50 bg-background p-4' : className}`}>
      {/* 入场信号横幅 */}
      {strategy && statusStyle && (
        <div className={`flex items-center gap-2 rounded-xl border px-4 py-2.5 ${statusStyle.bg}`}>
          <span className={statusStyle.text}>{statusStyle.icon}</span>
          <span className={`font-bold text-sm ${statusStyle.text}`}>{statusStyle.label}</span>
          <span className={`text-xs ${statusStyle.text} opacity-80 ml-1`}>{strategy.entryReason}</span>
          <div className="ml-auto flex items-center gap-3 text-xs text-secondary-text">
            {strategy.ma5BiasPct != null && (
              <span>偏MA5: <span className={strategy.ma5BiasPct >= 0 ? 'text-red-400' : 'text-green-400'}>{strategy.ma5BiasPct >= 0 ? '+' : ''}{strategy.ma5BiasPct.toFixed(1)}%</span></span>
            )}
            {strategy.consecutiveBelowMA5 > 0 && (
              <span className="text-orange-400">连续破MA5: {strategy.consecutiveBelowMA5}天</span>
            )}
          </div>
        </div>
      )}

      {/* 工具栏 */}
      <div className="flex items-center justify-between gap-2 px-1 overflow-x-auto whitespace-nowrap scrollbar-hide sm:flex-wrap">
        {/* 周期切换 */}
        <div className="flex items-center gap-1 shrink-0 py-1">
          {periods.map((p) => {
            const isActive = p.period === selectedPeriod;
            return (
              <button
                key={p.period} type="button"
                onClick={() => setSelectedPeriod(p.period as KLinePeriod)}
                className={`rounded-lg px-2.5 py-1 text-xs font-medium transition-all ${
                  isActive ? 'bg-primary/15 text-primary ring-1 ring-primary/40' : 'text-secondary-text hover:bg-hover hover:text-foreground'
                }`}
              >
                {p.periodLabel || PERIOD_LABELS[p.period] || p.period}
              </button>
            );
          })}
        </div>

        <div className="flex items-center gap-1.5 shrink-0 py-1">
          {/* MA开关（仅非分时） */}
          {selectedPeriod !== '1min' && (
            <>
              <span className="text-xs text-secondary-text">均线:</span>
              <span className="inline-flex items-center gap-1 rounded-full bg-orange-500/10 px-2 py-0.5 text-xs font-bold text-orange-400 ring-1 ring-orange-500/30">MA5</span>
              <button type="button" onClick={() => setShowMA10(!showMA10)}
                className={`flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 transition-all ${
                  showMA10 ? 'bg-purple-500/10 text-purple-400 ring-purple-500/30' : 'text-secondary-text ring-border/40 hover:ring-border'
                }`}>
                {showMA10 ? <Eye className="h-3 w-3" /> : <EyeOff className="h-3 w-3" />} MA10
              </button>
              <button type="button" onClick={() => setShowMA20(!showMA20)}
                className={`flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 transition-all ${
                  showMA20 ? 'bg-cyan-500/10 text-cyan-400 ring-cyan-500/30' : 'text-secondary-text ring-border/40 hover:ring-border'
                }`}>
                {showMA20 ? <Eye className="h-3 w-3" /> : <EyeOff className="h-3 w-3" />} MA20
              </button>
            </>
          )}

          {/* 成交量开关 */}
          <button type="button" onClick={() => setShowVolume(!showVolume)}
            className={`flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 transition-all ${
              showVolume ? 'bg-blue-500/10 text-blue-400 ring-blue-500/30' : 'text-secondary-text ring-border/40'
            }`}>
            {showVolume ? <Eye className="h-3 w-3" /> : <EyeOff className="h-3 w-3" />}
            成交量
          </button>

          {/* 预警设置 */}
          <div className="relative">
            <button type="button" onClick={() => setShowAlertInput(!showAlertInput)}
              className={`flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 transition-all ${
                alertLines.length > 0 ? 'bg-yellow-500/10 text-yellow-400 ring-yellow-500/30' : 'text-secondary-text ring-border/40 hover:ring-border'
              }`}>
              {alertLines.length > 0 ? <Bell className="h-3 w-3" /> : <BellOff className="h-3 w-3" />}
              预警{alertLines.length > 0 ? `(${alertLines.length})` : ''}
            </button>
            {showAlertInput && (
              <div className="absolute right-0 top-7 z-20 rounded-xl border border-border bg-card shadow-xl p-3 w-52">
                <div className="text-xs font-semibold mb-2">设置价格预警</div>
                <div className="flex gap-1.5">
                  <input
                    type="number" step="0.01" placeholder="目标价格"
                    value={alertPrice}
                    onChange={(e) => setAlertPrice(e.target.value)}
                    className="flex-1 rounded-lg border border-border bg-background px-2 py-1 text-xs"
                  />
                  <button type="button"
                    onClick={() => {
                      const p = parseFloat(alertPrice);
                      if (!isNaN(p) && p > 0) {
                        setAlertLines((prev) => [...prev, { price: p, id: Date.now().toString() }]);
                        setAlertPrice('');
                        setShowAlertInput(false);
                      }
                    }}
                    className="rounded-lg bg-primary/15 px-2 py-1 text-xs text-primary hover:bg-primary/25">
                    添加
                  </button>
                </div>
                {alertLines.length > 0 && (
                  <div className="mt-2 space-y-1">
                    {alertLines.map((al) => (
                      <div key={al.id} className="flex items-center justify-between text-xs">
                        <span className="text-yellow-400">¥{al.price.toFixed(2)}</span>
                        <button type="button" onClick={() => setAlertLines((prev) => prev.filter((a) => a.id !== al.id))}
                          className="text-secondary-text hover:text-red-400">✕</button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>

          {/* 全屏 */}
          <button type="button" onClick={() => setIsFullscreen(!isFullscreen)}
            className="flex items-center gap-1 rounded-lg bg-secondary px-2.5 py-1 text-xs font-medium text-secondary-text transition-all hover:bg-hover hover:text-foreground">
            {isFullscreen ? <Minimize className="h-3.5 w-3.5" /> : <Maximize className="h-3.5 w-3.5" />}
            {isFullscreen ? '退出' : '全屏'}
          </button>
        </div>
      </div>

      {/* 图例说明 */}
      <div className="flex flex-wrap items-center gap-3 px-1 text-xs text-secondary-text">
        {[
          { color: '#ff4d4f', shape: '●', label: '大阳线(主力信号)' },
          { color: '#52c41a', shape: '▲', label: '买点(回踩MA5)' },
          { color: '#faad14', shape: '▼', label: '减仓一半' },
          { color: '#ff7a00', shape: '▼', label: '跌破警告' },
          { color: '#cf1322', shape: '▼', label: '清仓信号' },
        ].map((item) => (
          <span key={item.label} className="flex items-center gap-1">
            <span style={{ color: item.color }}>{item.shape}</span>
            {item.label}
          </span>
        ))}
      </div>

      {/* 主图区域 */}
      <div className={`relative overflow-hidden rounded-xl border border-border/50 ${isFullscreen ? 'flex-1' : ''}`}>
        <div ref={containerRef} style={{ height: isFullscreen ? '100%' : height }} />
        {tooltip && (
          <div
            className="absolute left-2 top-2 z-10 rounded shadow-sm border border-border/50 bg-card/80 px-2 py-1 text-[11px] font-mono tracking-tight backdrop-blur-md cursor-pointer flex flex-wrap items-center gap-x-2.5 gap-y-0.5 max-w-[90%]"
            onClick={handleTooltipClick}
            title="点击查看详情"
          >
            <span className="font-semibold text-foreground">{tooltip.date}</span>
            <span><span className="text-secondary-text mr-0.5">开</span><span className={tooltip.isUp ? 'text-red-500' : 'text-green-500'}>{tooltip.open.toFixed(2)}</span></span>
            <span><span className="text-secondary-text mr-0.5">高</span><span className={tooltip.isUp ? 'text-red-500' : 'text-green-500'}>{tooltip.high.toFixed(2)}</span></span>
            <span><span className="text-secondary-text mr-0.5">低</span><span className={tooltip.isUp ? 'text-red-500' : 'text-green-500'}>{tooltip.low.toFixed(2)}</span></span>
            <span><span className="text-secondary-text mr-0.5">收</span><span className={`font-bold ${tooltip.isUp ? 'text-red-500' : 'text-green-500'}`}>{tooltip.close.toFixed(2)}</span></span>
            <span className={tooltip.isUp ? 'text-red-500' : 'text-green-500'}>{tooltip.isUp ? '+' : ''}{tooltip.changePct.toFixed(2)}%</span>
            {tooltip.volume != null && tooltip.volume > 0 && (
              <span><span className="text-secondary-text mr-0.5">量</span><span className="text-foreground">{fmtVol(tooltip.volume)}</span></span>
            )}
            {tooltip.volumeRatio != null && (
              <span><span className="text-secondary-text mr-0.5">量比</span><span className={tooltip.volumeRatio > 2 ? 'text-yellow-400 font-bold' : 'text-foreground'}>{tooltip.volumeRatio.toFixed(2)}x</span></span>
            )}
          </div>
        )}
      </div>

      {/* 成交量副图 */}
      {showVolume && (
        <div className="rounded-xl border border-border/40 overflow-hidden">
          <div ref={volContainerRef} style={{ height: 80 }} />
        </div>
      )}

      {/* 五大规则说明 */}
      <div className="grid grid-cols-1 gap-1.5 rounded-xl border border-border/50 bg-card/40 p-3">
        <div className="text-xs font-bold text-foreground mb-1">📋 五大操盘规则</div>
        {[
          { color: '#ff4d4f', rule: '①大阳线', desc: '涨幅≥5%为主力进场信号，无大阳线的股票一律不碰' },
          { color: '#52c41a', rule: '②回踩买点', desc: '大阳线后回踩MA5不破，直接买入（阳线定主力，回踩定买点）' },
          { color: '#faad14', rule: '③远离减仓', desc: '股价大幅偏离MA5，先卖出一半锁定利润，等回踩再买回' },
          { color: '#ff7a00', rule: '④跌破减仓', desc: '收盘跌破MA5立即减仓一半，每天14:50检查' },
          { color: '#cf1322', rule: '⑤连破清仓', desc: '连续3日跌破MA5全部清仓，强势股不会在MA5下停留超3天' },
        ].map((item) => (
          <div key={item.rule} className="flex items-start gap-2 text-xs">
            <span className="font-bold shrink-0 mt-0.5" style={{ color: item.color }}>{item.rule}</span>
            <span className="text-secondary-text">{item.desc}</span>
          </div>
        ))}
      </div>
    </div>
  );
};

export default MultiPeriodKLineChart;
