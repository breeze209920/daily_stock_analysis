import re
import os

KLINE_CHART_PATH = '/Users/apple/代码仓库/daily_stock_analysis_clean/apps/dsa-web/src/components/charts/MultiPeriodKLineChart.tsx'
PREDICTION_PANEL_PATH = '/Users/apple/代码仓库/daily_stock_analysis_clean/apps/dsa-web/src/components/common/PredictionPanel.tsx'

# 1. Update MultiPeriodKLineChart.tsx
with open(KLINE_CHART_PATH, 'r') as f:
    content = f.read()

# Add toChartTime
content = content.replace(
    "function fmtVol(v: number): string {",
    "function toChartTime(dateStr: string, isMinute: boolean): Time {\n  if (isMinute) {\n    const parts = dateStr.split(' ');\n    const datePart = parts[0];\n    const timePart = parts[1] || '00:00';\n    return (new Date(`${datePart}T${timePart}:00Z`).getTime() / 1000) as Time;\n  }\n  return dateStr.split(' ')[0] as Time;\n}\n\nfunction fmtVol(v: number): string {"
)

# Add refs for crosshair
content = content.replace(
    "const strategy = useMemo(() => activePData ? calcMA5Strategy(activePData.bars) : null, [activePData]);",
    "const strategy = useMemo(() => activePData ? calcMA5Strategy(activePData.bars) : null, [activePData]);\n\n  const activePDataRef = useRef(activePData);\n  const selectedPeriodRef = useRef(selectedPeriod);\n  useEffect(() => {\n    activePDataRef.current = activePData;\n    selectedPeriodRef.current = selectedPeriod;\n  }, [activePData, selectedPeriod]);"
)

# Update crosshair logic
old_crosshair = """    chart.subscribeCrosshairMove((param: MouseEventParams) => {
      if (!param.point || !param.time || !candleRef.current) { setTooltip(null); return; }
      const dateStr = typeof param.time === 'string' ? param.time : String(param.time);
      const rawBar = activePData?.bars.find((b) => b.date === dateStr);
      if (rawBar && rawBar.open != null && rawBar.close != null) {"""

new_crosshair = """    chart.subscribeCrosshairMove((param: MouseEventParams) => {
      if (!param.point || !param.time || !candleRef.current) { setTooltip(null); return; }
      const pData = activePDataRef.current;
      const sPeriod = selectedPeriodRef.current;
      const isMinute = sPeriod !== 'day' && sPeriod !== 'week' && sPeriod !== 'month';
      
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
      if (rawBar && rawBar.open != null && rawBar.close != null) {"""

content = content.replace(old_crosshair, new_crosshair)
content = content.replace("date: dateStr,", "date: rawBar.date,")

# Update time formatters in data rendering
content = content.replace("const areaData = validBars.map((b) => ({ time: b.date as Time, value: b.close! }));", "const areaData = validBars.map((b) => ({ time: toChartTime(b.date, true), value: b.close! }));")
content = content.replace("time: b.date as Time,\n          value: cumVol > 0 ? cumAmount / cumVol : b.close!", "time: toChartTime(b.date, true),\n          value: cumVol > 0 ? cumAmount / cumVol : b.close!")
content = content.replace("const candles = validBars.map((b) => ({ time: b.date as Time, open: b.open!, high: b.high!, low: b.low!, close: b.close! }));", "const isMinute = selectedPeriod !== 'day' && selectedPeriod !== 'week' && selectedPeriod !== 'month';\n      const candles = validBars.map((b) => ({ time: toChartTime(b.date, isMinute), open: b.open!, high: b.high!, low: b.low!, close: b.close! }));")

content = content.replace("const ma5Data = activePData.bars.filter((b) => b.ma5 != null).map((b) => ({ time: b.date as Time, value: b.ma5! }));", "const ma5Data = activePData.bars.filter((b) => b.ma5 != null).map((b) => ({ time: toChartTime(b.date, false), value: b.ma5! }));")
content = content.replace("const ma10Data = activePData.bars.filter((b) => b.ma10 != null).map((b) => ({ time: b.date as Time, value: b.ma10! }));", "const ma10Data = activePData.bars.filter((b) => b.ma10 != null).map((b) => ({ time: toChartTime(b.date, false), value: b.ma10! }));")
content = content.replace("const ma20Data = activePData.bars.filter((b) => b.ma20 != null).map((b) => ({ time: b.date as Time, value: b.ma20! }));", "const ma20Data = activePData.bars.filter((b) => b.ma20 != null).map((b) => ({ time: toChartTime(b.date, false), value: b.ma20! }));")

old_markers = """      const markers = Array.from(signalsByDate.entries()).flatMap(([date, sigs]) =>
        sigs.map((s, idx) => ({
          time: date as Time,"""
new_markers = """      const isMinute = selectedPeriod !== 'day' && selectedPeriod !== 'week' && selectedPeriod !== 'month';
      const markers = Array.from(signalsByDate.entries()).flatMap(([date, sigs]) =>
        sigs.map((s, idx) => ({
          time: toChartTime(date, isMinute),"""
content = content.replace(old_markers, new_markers)

old_update = """    try {
      if (selectedPeriod === '1min' && candleRef.current) {
        candleRef.current.update({ time: lastBar.date as Time, value: newClose });
      } else if (candleRef.current) {
        candleRef.current.update({ time: lastBar.date as Time, open: lastBar.open!, high: newHigh, low: newLow, close: newClose });
      }
      
      // 更新成交量
      if (volSeriesRef.current && quote.volume != null) {
        const isUp = newClose >= lastBar.open!;
        volSeriesRef.current.update({
          time: lastBar.date as Time,
          value: Math.max(lastBar.volume || 0, quote.volume),
          color: isUp ? 'rgba(239,83,80,0.7)' : 'rgba(38,166,154,0.7)',
        });
      }
    } catch {/**/}"""

new_update = """    try {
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
    } catch {/**/}"""
content = content.replace(old_update, new_update)

old_vol_data = """    volSeries.setData(volBars.map((b) => ({
      time: b.date as Time,
      value: b.volume!,
      color: (b.close! >= b.open!) ? 'rgba(239,83,80,0.7)' : 'rgba(38,166,154,0.7)',
    })));"""

new_vol_data = """    const isMinute = selectedPeriod !== 'day' && selectedPeriod !== 'week' && selectedPeriod !== 'month';
    volSeries.setData(volBars.map((b) => ({
      time: toChartTime(b.date, isMinute),
      value: b.volume!,
      color: (b.close! >= b.open!) ? 'rgba(239,83,80,0.7)' : 'rgba(38,166,154,0.7)',
    })));"""
content = content.replace(old_vol_data, new_vol_data)

# Mobile polish
content = content.replace(
    '<div className="flex flex-wrap items-center justify-between gap-2 px-1">',
    '<div className="flex items-center justify-between gap-2 px-1 overflow-x-auto whitespace-nowrap scrollbar-hide sm:flex-wrap">'
)
content = content.replace(
    '<div className="flex flex-wrap items-center gap-1">',
    '<div className="flex items-center gap-1 shrink-0 py-1">'
)
content = content.replace(
    '<div className="flex items-center gap-1.5">',
    '<div className="flex items-center gap-1.5 shrink-0 py-1">'
)

with open(KLINE_CHART_PATH, 'w') as f:
    f.write(content)

# 2. Update PredictionPanel.tsx
with open(PREDICTION_PANEL_PATH, 'r') as f:
    panel_content = f.read()

old_hist_prop = """          historicalData={(displayHistoricalData ?? []).map((d: any) => ({ ...d, time: d.date || d.time })) as any}"""
new_hist_prop = """          historicalData={(displayHistoricalData ?? []).map((d: any) => {
            const isMinute = selectedPeriod !== 'day' && selectedPeriod !== 'week' && selectedPeriod !== 'month';
            let t = d.date || d.time;
            if (isMinute && typeof t === 'string' && t.includes(' ')) {
              const parts = t.split(' ');
              t = (new Date(`${parts[0]}T${parts[1] || '00:00'}:00Z`).getTime() / 1000);
            } else if (typeof t === 'string') {
              t = t.split(' ')[0];
            }
            return { ...d, time: t };
          }) as any}"""
panel_content = panel_content.replace(old_hist_prop, new_hist_prop)

old_pred_prop = """          predictedData={(displayPredictedData ?? []).map((d: any) => ({ ...d, time: d.date || d.time })) as any}"""
new_pred_prop = """          predictedData={(displayPredictedData ?? []).map((d: any) => {
            const isMinute = selectedPeriod !== 'day' && selectedPeriod !== 'week' && selectedPeriod !== 'month';
            let t = d.date || d.time;
            if (isMinute && typeof t === 'string' && t.includes(' ')) {
              const parts = t.split(' ');
              t = (new Date(`${parts[0]}T${parts[1] || '00:00'}:00Z`).getTime() / 1000);
            } else if (typeof t === 'string') {
              t = t.split(' ')[0];
            }
            return { ...d, time: t };
          }) as any}"""
panel_content = panel_content.replace(old_pred_prop, new_pred_prop)

with open(PREDICTION_PANEL_PATH, 'w') as f:
    f.write(panel_content)

print("Patch applied successfully.")
