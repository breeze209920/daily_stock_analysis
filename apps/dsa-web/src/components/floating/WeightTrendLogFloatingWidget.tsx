import React, { useState, useEffect, useCallback } from 'react';
import { motion, useDragControls } from 'framer-motion';
import {
  Activity,
  ArrowDownRight,
  ArrowUpRight,
  BarChart2,
  Clock,
  ExternalLink,
  Filter,
  RefreshCw,
  X,
} from 'lucide-react';
import { weightTrendLogsApi } from '../../api/weightTrendLogs';
import type { WeightTrendLogsResponse } from '../../types/weightTrendLogs';
import { useNavigate } from 'react-router-dom';
import { useStockPoolStore } from '../../stores/stockPoolStore';
import { areStockCodesEquivalent } from '../../utils/stockCode';
import { pollIntervalMs } from '../../utils/realtime';
import { Tooltip } from '../common';
import { useMobileDockRightClass } from '../../hooks/useMobileDockRightClass';
import { subscribeFloatingWidget } from '../../utils/floatingWidgetBus';
import { uiText } from '../../i18n/translate';

export const WeightTrendLogFloatingWidget: React.FC = () => {
  const navigate = useNavigate();
  const dragControls = useDragControls();
  // 助手浮标关闭时右移补位
  const mobileDockRight = useMobileDockRightClass('weight');

  const [isOpen, setIsOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [data, setData] = useState<WeightTrendLogsResponse | null>(null);
  const [opacity, setOpacity] = useState(0.96);

  // 筛选状态
  const [selectedStockCode, setSelectedStockCode] = useState<string>('all');
  const [selectedDimension, setSelectedDimension] = useState<string>('all');
  const [selectedTimeRange, setSelectedTimeRange] = useState<string>('today');
  const [onlyAlerts, setOnlyAlerts] = useState<boolean>(false);

  const fetchLogs = useCallback(async () => {
    setLoading(true);
    try {
      const res = await weightTrendLogsApi.getLogs({
        stock_code: selectedStockCode === 'all' ? undefined : selectedStockCode,
        dimension: selectedDimension === 'all' ? undefined : selectedDimension,
        time_range: selectedTimeRange,
        only_alerts: onlyAlerts,
      });
      if (res) {
        setData(res);
      }
    } catch {
      // 静默降级
    } finally {
      setLoading(false);
    }
  }, [selectedStockCode, selectedDimension, selectedTimeRange, onlyAlerts]);

  useEffect(() => {
    void fetchLogs();
  }, [fetchLogs]);

  // 定时自动轮询：盘中 30s、收盘后 2 分钟（权重台账是分钟级产物，没必要按盘中节奏刷）
  useEffect(() => {
    const timer = setInterval(() => {
      void fetchLogs();
    }, pollIntervalMs(30_000, 120_000));
    return () => clearInterval(timer);
  }, [fetchLogs]);

  // 移动端入口收进页眉「更多」菜单，这里只响应展开请求
  useEffect(() => subscribeFloatingWidget('weight', () => setIsOpen(true)), []);

  // 点击直达股票控制台与看板
  const handleDirectToStock = (stockCode: string, stockName?: string) => {
    const store = useStockPoolStore.getState();
    const existingItem = store.stockBarItems.find(
      (item) => item.stockCode && areStockCodesEquivalent(item.stockCode, stockCode) && item.reportType !== 'market_review',
    );

    store.markConsoleNav();
    if (existingItem && existingItem.id > 0) {
      void store.selectHistoryItem(existingItem.id);
    } else {
      void store.submitAnalysis({
        stockCode: stockCode,
        stockName: stockName || stockCode,
        selectionSource: 'manual',
      });
    }
    navigate('/');
  };

  const logs = data?.logs || [];
  const activeAlert = data?.active_alert;

  // 环节 Tabs 定义
  const dimensionTabs = [
    { key: 'all', label: '全链路总览', icon: '🏆' },
    { key: 'global_sentiment', label: '全球大盘', icon: '🌐' },
    { key: 'sector_momentum', label: '板块动量', icon: '📊' },
    { key: 'call_auction', label: '竞价量能', icon: '⚡' },
    { key: 'quant_technical', label: '多因子技术', icon: '📈' },
    { key: 'order_flow_vwap', label: '主力分时', icon: '💧' },
  ];

  return (
    <motion.div
      drag={!isOpen}
      dragControls={dragControls}
      dragConstraints={{ left: 0, right: window.innerWidth - 60, top: 0, bottom: window.innerHeight - 60 }}
      /**
       * 展开态高度必须「连底部偏移一起」算进 85vh：
       * 面板锚在 bottom（手机 4.5rem / 桌面 3rem，均含底部导航栏避让），若 max-height 仍写 85vh，
       * 则「面板高 + 底部偏移」会超过视口，矮屏/窄屏上面板被顶出屏幕（内容挤出来）。
       * 故 max-height = 85vh - 底部偏移 - safe-area，保证整体占地不超过 85vh，宽窄屏表现一致。
       * 注：不用 dvh——老浏览器不支持时整条 max-height 会被丢弃，反而失去上限；vh 计算始终有效。
       */
      className={`fixed z-[88] transition-all duration-300 ${!isOpen ? 'max-lg:hidden' : ''} ${
        !isOpen
          ? `${mobileDockRight} bottom-[calc(4.5rem+env(safe-area-inset-bottom))] lg:right-6 lg:bottom-[calc(10.5rem+env(safe-area-inset-bottom))] cursor-grab active:cursor-grabbing`
          : 'right-6 bottom-[calc(4.5rem+env(safe-area-inset-bottom))] lg:bottom-[calc(3rem+env(safe-area-inset-bottom))] w-[440px] max-w-[92vw] max-h-[calc(85vh-4.5rem-env(safe-area-inset-bottom))] lg:max-h-[calc(85vh-3rem-env(safe-area-inset-bottom))] rounded-2xl bg-card/96 dark:bg-slate-900/96 backdrop-blur-2xl border border-primary/30 shadow-2xl flex flex-col overflow-hidden'
      }`}
      style={{ opacity, touchAction: !isOpen ? 'none' : 'auto' }}
    >
      {/* ── 收起态：悬浮图标按钮 ── */}
      {!isOpen ? (
        <Tooltip content={uiText('auto.components.1391')} side="top">
          <button
            type="button"
            onClick={() => setIsOpen(true)}
            className="group relative flex items-center justify-center w-9 h-9 rounded-full bg-slate-900/80 dark:bg-slate-800/80 backdrop-blur-md shadow-[0_4px_16px_rgba(0,0,0,0.25)] hover:bg-slate-700/80 active:bg-slate-950/90 transition-all duration-150 text-slate-300 hover:text-white border-0 outline-none select-none cursor-pointer"
            aria-label={uiText('auto.components.1392')}
          >
            <span
              className={`absolute top-1.5 right-1.5 w-1.5 h-1.5 rounded-full ${
                activeAlert ? 'bg-rose-500 ring-2 ring-rose-500/20' : 'bg-blue-400'
              }`}
            />
            <Activity className="w-4 h-4 text-blue-400 group-hover:text-blue-300 transition-colors shrink-0" />
          </button>
        </Tooltip>
      ) : (
        <>
          {/* ── 展开态：Header ── */}
          <div className="px-4 py-3 bg-surface/60 border-b border-border/50 flex items-center justify-between shrink-0">
            <div className="flex items-center gap-2">
              <div className="p-1 rounded-lg bg-primary/10 text-primary">
                <BarChart2 className="w-4 h-4" />
              </div>
              <div>
                <h3 className="font-bold text-sm text-foreground flex items-center gap-1.5">
                  <span>{uiText('auto.components.1393')}</span>
                  <span className="text-caption px-1.5 py-0.2 rounded-full bg-primary/10 text-primary font-normal">
                    {uiText('auto.components.1394')}
                  </span>
                </h3>
                <span className="text-caption text-muted-text">
                  {uiText('auto.components.1395')}
                </span>
              </div>
            </div>

            <div className="flex items-center gap-2">
              {/* 透明度滑块 */}
              <input
                type="range"
                min="0.4"
                max="1"
                step="0.05"
                value={opacity}
                onChange={(e) => setOpacity(Number(e.target.value))}
                className="w-12 h-1 accent-primary opacity-60 hover:opacity-100 transition-opacity"
                aria-label={uiText('auto.components.1396')}
              />
              {/* 刷新 */}
              <Tooltip content={uiText('auto.components.1397')} side="top">
                <button
                  type="button"
                  onClick={() => void fetchLogs()}
                  disabled={loading}
                  aria-label={uiText('auto.components.1397')}
                  className="p-1 rounded-lg hover:bg-surface text-secondary-text hover:text-foreground transition-colors disabled:opacity-40"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
                </button>
              </Tooltip>
              {/* 收起 */}
              <Tooltip content={uiText('auto.components.1398')} side="top">
                <button
                  type="button"
                  onClick={() => setIsOpen(false)}
                  aria-label={uiText('auto.components.1398')}
                  className="p-1 rounded-lg hover:bg-surface text-secondary-text hover:text-foreground transition-colors"
                >
                  <X className="w-4 h-4" />
                </button>
              </Tooltip>
            </div>
          </div>

          {/* ── 滚动内容区域 ── */}
          <div className="p-4 space-y-3.5 overflow-y-auto flex-1 custom-scrollbar text-xs">
            {/* ── 核心高优先级预警横幅（复刻用户图示：蓝色圆形i + 触及止盈线） ── */}
            {activeAlert && (
              <motion.div
                initial={{ opacity: 0, y: -6 }}
                animate={{ opacity: 1, y: 0 }}
                className="p-3 rounded-xl bg-card border border-blue-500/30 shadow-md relative overflow-hidden group"
              >
                <div className="flex items-start gap-2.5">
                  <div className="w-6 h-6 rounded-full bg-blue-500 flex items-center justify-center text-white shrink-0 font-bold text-xs shadow-sm">
                    i
                  </div>
                  <div className="flex-1 space-y-1">
                    <div className="flex items-center justify-between">
                      <h4 className="font-bold text-xs text-foreground flex items-center gap-1">
                        <span>{activeAlert.alert_title}</span>
                      </h4>
                    </div>

                    <div className="font-bold text-foreground text-sm flex items-center gap-1.5 pt-0.5">
                      <span>{activeAlert.stock_name}</span>
                      <span className="text-secondary-text text-xs">({activeAlert.stock_code})</span>
                    </div>

                    <div className="text-xs text-secondary-text flex items-center gap-3">
                      <span>
                        {uiText('auto.components.1399')} <strong className="text-rose-500 font-bold">{activeAlert.current_price.toFixed(2)}</strong> {uiText('auto.components.263')}
                      </span>
                      {activeAlert.cost_price && (
                        <span>
                          {uiText('auto.components.1400')} <strong>{activeAlert.cost_price.toFixed(2)}</strong> {uiText('auto.components.263')}
                        </span>
                      )}
                    </div>

                    <p className="text-xs text-rose-500 font-medium pt-0.5 leading-relaxed">
                      {uiText('auto.components.1401')}{activeAlert.alert_message}
                    </p>

                    <div className="border-t border-border/40 pt-2 mt-2">
                      <button
                        type="button"
                        onClick={() => handleDirectToStock(activeAlert.stock_code, activeAlert.stock_name)}
                        className="text-xs font-semibold text-blue-500 hover:text-blue-600 dark:text-blue-400 flex items-center gap-1 transition-colors group-hover:translate-x-0.5 duration-200"
                      >
                        <span>{uiText('auto.components.1402')}{activeAlert.stock_name}{uiText('auto.components.1403')}</span>
                      </button>
                    </div>
                  </div>
                </div>
              </motion.div>
            )}

            {/* ── 筛选控制栏 ── */}
            <div className="p-2.5 rounded-xl bg-surface/40 border border-border/40 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 text-secondary-text font-medium">
                  <Filter className="w-3.5 h-3.5 text-primary" />
                  <span>{uiText('auto.components.1404')}</span>
                </div>
                {/* 时间范围切换 */}
                <div className="flex items-center bg-card rounded-lg p-0.5 border border-border/50">
                  {['today', '3d', '7d'].map((tr) => (
                    <button
                      key={tr}
                      type="button"
                      onClick={() => setSelectedTimeRange(tr)}
                      className={`px-2 py-0.5 rounded-md text-labelToken font-medium transition-colors ${
                        selectedTimeRange === tr
                          ? 'bg-primary text-primary-foreground shadow-xs'
                          : 'text-secondary-text hover:text-foreground'
                      }`}
                    >
                      {tr === 'today' ? uiText('auto.components.1405') : tr === '3d' ? uiText('auto.components.1406') : uiText('auto.components.1407')}
                    </button>
                  ))}
                </div>
              </div>

              {/* 股票选择与仅看预警 */}
              <div className="flex items-center gap-2">
                <select
                  value={selectedStockCode}
                  onChange={(e) => setSelectedStockCode(e.target.value)}
                  className="flex-1 h-7 rounded-lg bg-card border border-border/60 px-2 text-xs text-foreground focus:outline-none focus:border-primary"
                >
                  <option value="all">{uiText('auto.components.1408')}</option>
                  <option value="605179">{uiText('auto.components.1409')}</option>
                  <option value="002230">{uiText('auto.components.1410')}</option>
                </select>

                <label className="flex items-center gap-1 cursor-pointer select-none text-labelToken text-secondary-text hover:text-foreground">
                  <input
                    type="checkbox"
                    checked={onlyAlerts}
                    onChange={(e) => setOnlyAlerts(e.target.checked)}
                    className="w-3.5 h-3.5 rounded accent-primary"
                  />
                  <span>{uiText('auto.components.1411')}</span>
                </label>
              </div>

              {/* 环节维度 Tabs */}
              <div className="flex items-center gap-1 overflow-x-auto pb-0.5 custom-scrollbar">
                {dimensionTabs.map((tab) => (
                  <button
                    key={tab.key}
                    type="button"
                    onClick={() => setSelectedDimension(tab.key)}
                    className={`px-2 py-1 rounded-lg text-captionHalfToken font-medium shrink-0 flex items-center gap-1 transition-colors ${
                      selectedDimension === tab.key
                        ? 'bg-primary/15 text-primary border border-primary/30 font-bold'
                        : 'bg-card/70 text-secondary-text border border-border/40 hover:text-foreground'
                    }`}
                  >
                    <span>{tab.icon}</span>
                    <span>{tab.label}</span>
                  </button>
                ))}
              </div>
            </div>

            {/* ── 时序权重迭代日志列表 ── */}
            <div className="space-y-2.5">
              <div className="flex items-center justify-between text-secondary-text text-labelToken">
                <span className="font-semibold flex items-center gap-1">
                  <Clock className="w-3 h-3 text-primary" />
                  <span>{uiText('auto.components.1412')}{logs.length} {uiText('auto.components.1413')}</span>
                </span>
                <span className="text-caption text-muted-text">
                  {uiText('auto.components.1414')} {data?.evaluated_at?.split(' ')[1] || uiText('auto.components.1415')}
                </span>
              </div>

              {logs.map((log) => (
                <div
                  key={log.log_id}
                  className="p-3 rounded-xl bg-card border border-border/50 hover:border-primary/40 transition-all space-y-2 group shadow-xs cursor-pointer"
                  onClick={() => handleDirectToStock(log.stock_code, log.stock_name)}
                >
                  {/* 日志头部 */}
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-1.5">
                      <span className="font-bold text-foreground text-xs">{log.stock_name}</span>
                      <span className="text-caption text-muted-text">({log.stock_code})</span>
                      {log.is_holding && (
                        <span className="px-1.5 py-0.2 rounded bg-amber-500/10 text-amber-500 text-microHalfToken font-bold border border-amber-500/20">
                          {uiText('auto.components.1197')}
                        </span>
                      )}
                    </div>
                    <span className="text-caption text-muted-text font-mono">{log.time_label}</span>
                  </div>

                  {/* 综合评分与变动值 */}
                  <div className="p-2 rounded-lg bg-surface/50 border border-border/30 flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <span className="text-labelToken text-secondary-text">{uiText('auto.components.1416')}</span>
                      <span className="font-bold text-sm text-foreground">{log.composite_score} {uiText('auto.components.35')}</span>
                    </div>

                    <div className="flex items-center gap-1">
                      {log.composite_delta > 0 ? (
                        <span className="inline-flex items-center text-captionHalfToken font-bold text-emerald-500 bg-emerald-500/10 px-1.5 py-0.5 rounded">
                          <ArrowUpRight className="w-3 h-3" /> +{log.composite_delta}
                        </span>
                      ) : log.composite_delta < 0 ? (
                        <span className="inline-flex items-center text-captionHalfToken font-bold text-rose-500 bg-rose-500/10 px-1.5 py-0.5 rounded">
                          <ArrowDownRight className="w-3 h-3" /> {log.composite_delta}
                        </span>
                      ) : (
                        <span className="text-caption text-muted-text">{uiText('auto.components.1417')}</span>
                      )}
                    </div>
                  </div>

                  {/* 6 大环节评分明细网格 */}
                  <div className="grid grid-cols-2 sm:grid-cols-3 gap-1.5 pt-1">
                    {log.dimension_scores.map((dim) => {
                      if (selectedDimension !== 'all' && selectedDimension !== dim.dimension_key) {
                        return null;
                      }
                      return (
                        <div
                          key={dim.dimension_key}
                          className="p-1.5 rounded-lg bg-surface/30 border border-border/20 space-y-0.5"
                        >
                          <div className="flex items-center justify-between text-caption text-secondary-text">
                            <span className="flex items-center gap-0.5">
                              <span>{dim.icon}</span>
                              <span className="truncate max-w-[70px]">{dim.dimension_name}</span>
                            </span>
                            <span className="font-bold text-foreground">{dim.score}</span>
                          </div>
                          <div className="flex items-center justify-between text-microHalfToken">
                            <span className="text-muted-text">{uiText('auto.components.1418')}</span>
                            <span
                              className={`font-semibold ${
                                dim.delta_score > 0
                                  ? 'text-emerald-500'
                                  : dim.delta_score < 0
                                  ? 'text-rose-500'
                                  : 'text-muted-text'
                              }`}
                            >
                              {dim.delta_score > 0 ? `+${dim.delta_score}` : dim.delta_score}
                            </span>
                          </div>
                        </div>
                      );
                    })}
                  </div>

                  {/* 操作指引 */}
                  <div className="text-captionHalfToken text-secondary-text flex items-center justify-between border-t border-border/30 pt-1.5">
                    <span className="truncate max-w-[280px]">
                      {uiText('auto.components.1419')} <strong className="text-primary">{log.action_advice}</strong>
                    </span>
                    <ExternalLink className="w-3 h-3 text-muted-text opacity-0 group-hover:opacity-100 transition-opacity" />
                  </div>
                </div>
              ))}
            </div>
          </div>
        </>
      )}
    </motion.div>
  );
};
