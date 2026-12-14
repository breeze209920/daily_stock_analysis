import React, { useEffect, useMemo, useState } from 'react';
import {
  Bell,
  MessageSquare,
  ShieldAlert,
  SlidersHorizontal,
  Volume2,
} from 'lucide-react';
import { Button } from '../common/Button';
import { Modal } from '../common/Modal';
import {
  EMPTY_MONITOR_ALERTS,
  type MultiStockAlertConfig,
  useMultiStockMonitorStore,
} from '../../stores/multiStockMonitorStore';
import { validateMonitorAlertConfig } from '../../utils/multiStockMonitorAlerts';
import { requestNotificationPermission } from '../../utils/notificationUtils';
import { uiText } from '../../i18n/translate';

interface MultiStockMonitorSettingsProps {
  open: boolean;
  focusCode?: string | null;
  onClose: () => void;
}

type AlertDraft = Record<keyof MultiStockAlertConfig, string>;

const FIELD_GROUPS: Array<{
  title: string;
  icon: React.ComponentType<{ className?: string }>;
  fields: Array<{
    key: keyof MultiStockAlertConfig;
    label: string;
    placeholder: string;
    suffix: string;
  }>;
}> = [
  {
    title: '价格预警',
    icon: Bell,
    fields: [
      { key: 'risePct', label: '上涨幅度', placeholder: '例如 5', suffix: '%' },
      { key: 'fallPct', label: '下跌幅度', placeholder: '例如 3', suffix: '%' },
      { key: 'upperPrice', label: '固定上破价', placeholder: '例如 18.50', suffix: '元' },
      { key: 'lowerPrice', label: '固定下破价', placeholder: '例如 15.00', suffix: '元' },
    ],
  },
  {
    title: '离场保护',
    icon: ShieldAlert,
    fields: [
      { key: 'takeProfitPrice', label: '止盈线', placeholder: '例如 20.00', suffix: '元' },
      { key: 'stopLossPrice', label: '止损线', placeholder: '例如 15.50', suffix: '元' },
    ],
  },
  {
    title: '量能与换手预警',
    icon: SlidersHorizontal,
    fields: [
      { key: 'volumeRatioMin', label: '量比下限', placeholder: '例如 2', suffix: '倍' },
      { key: 'turnoverMin', label: '区间下限', placeholder: '例如 3', suffix: '%' },
      { key: 'turnoverMax', label: '区间上限', placeholder: '例如 8', suffix: '%' },
    ],
  },
];

function toDraft(config: MultiStockAlertConfig): AlertDraft {
  return {
    risePct: config.risePct == null ? '' : String(config.risePct),
    fallPct: config.fallPct == null ? '' : String(config.fallPct),
    upperPrice: config.upperPrice == null ? '' : String(config.upperPrice),
    lowerPrice: config.lowerPrice == null ? '' : String(config.lowerPrice),
    takeProfitPrice: config.takeProfitPrice == null ? '' : String(config.takeProfitPrice),
    stopLossPrice: config.stopLossPrice == null ? '' : String(config.stopLossPrice),
    turnoverMin: config.turnoverMin == null ? '' : String(config.turnoverMin),
    turnoverMax: config.turnoverMax == null ? '' : String(config.turnoverMax),
    volumeRatioMin: config.volumeRatioMin == null ? '' : String(config.volumeRatioMin),
  };
}

function toConfig(draft: AlertDraft): MultiStockAlertConfig {
  const parse = (value: string): number | null => {
    if (value.trim() === '') return null;
    const numeric = Number(value);
    return Number.isFinite(numeric) ? numeric : null;
  };
  return {
    risePct: parse(draft.risePct),
    fallPct: parse(draft.fallPct),
    upperPrice: parse(draft.upperPrice),
    lowerPrice: parse(draft.lowerPrice),
    takeProfitPrice: parse(draft.takeProfitPrice),
    stopLossPrice: parse(draft.stopLossPrice),
    turnoverMin: parse(draft.turnoverMin),
    turnoverMax: parse(draft.turnoverMax),
    volumeRatioMin: parse(draft.volumeRatioMin),
  };
}

export const MultiStockMonitorSettings: React.FC<MultiStockMonitorSettingsProps> = ({
  open,
  focusCode,
  onClose,
}) => {
  const items = useMultiStockMonitorStore((state) => state.items);
  const channels = useMultiStockMonitorStore((state) => state.notificationChannels);
  const updateAlertConfig = useMultiStockMonitorStore((state) => state.updateAlertConfig);
  const setNotificationChannels = useMultiStockMonitorStore(
    (state) => state.setNotificationChannels,
  );
  const [selectedCode, setSelectedCode] = useState('');
  const [drafts, setDrafts] = useState<Record<string, AlertDraft>>({});
  const [error, setError] = useState('');
  const [permission, setPermission] = useState<string>(() =>
    typeof Notification === 'undefined' ? 'unsupported' : Notification.permission,
  );

  useEffect(() => {
    if (!open) return;
    const nextDrafts = Object.fromEntries(
      items.map((item) => [item.code, toDraft(item.alerts || EMPTY_MONITOR_ALERTS)]),
    );
    setDrafts(nextDrafts);
    const preferred =
      focusCode && items.some((item) => item.code === focusCode)
        ? focusCode
        : items[0]?.code || '';
    setSelectedCode(preferred);
    setError('');
    setPermission(
      typeof Notification === 'undefined' ? 'unsupported' : Notification.permission,
    );
  }, [focusCode, items, open]);

  const selectedItem = useMemo(
    () => items.find((item) => item.code === selectedCode) || null,
    [items, selectedCode],
  );

  const updateDraft = (key: keyof MultiStockAlertConfig, value: string) => {
    if (!selectedCode) return;
    setDrafts((current) => ({
      ...current,
      [selectedCode]: {
        ...(current[selectedCode] || toDraft(EMPTY_MONITOR_ALERTS)),
        [key]: value,
      },
    }));
    setError('');
  };

  const applySelectedToAll = () => {
    if (!selectedCode) return;
    const selectedDraft = drafts[selectedCode];
    if (!selectedDraft) return;
    setDrafts(
      Object.fromEntries(items.map((item) => [item.code, { ...selectedDraft }])),
    );
    setError('');
  };

  const save = () => {
    if (!selectedItem) {
      onClose();
      return;
    }
    for (const item of items) {
      const draft = drafts[item.code];
      if (!draft) continue;
      const config = toConfig(draft);
      const errors = validateMonitorAlertConfig(config, item.buyPrice);
      if (errors.length > 0) {
        setSelectedCode(item.code);
        setError(`${item.name || item.code}：${errors[0]}`);
        return;
      }
    }
    for (const item of items) {
      const draft = drafts[item.code];
      if (draft) updateAlertConfig(item.code, toConfig(draft));
    }
    onClose();
  };

  const requestDesktopPermission = async () => {
    const granted = await requestNotificationPermission();
    setPermission(
      typeof Notification === 'undefined'
        ? 'unsupported'
        : granted
          ? 'granted'
          : Notification.permission,
    );
  };

  const notificationOptions = [
    {
      key: 'desktop' as const,
      label: '桌面通知',
      description: '浏览器系统通知',
      icon: Bell,
    },
    {
      key: 'sound' as const,
      label: '提示音',
      description: '触发时播放短提示音',
      icon: Volume2,
    },
    {
      key: 'message' as const,
      label: '站内消息',
      description: '在盯盘模块内显示提醒',
      icon: MessageSquare,
    },
  ];

  return (
    <Modal
      open={open}
      size="large"
      title={uiText('auto.components.2104')}
      onCancel={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            取消
          </Button>
          <Button variant="primary" onClick={save}>
            保存设置
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <section className="rounded-lg border border-border/60 bg-background/35 p-3">
          <div className="mb-2 text-xs font-semibold text-foreground">{uiText('auto.components.2105')}</div>
          <div className="grid gap-2 sm:grid-cols-3">
            {notificationOptions.map((option) => {
              const Icon = option.icon;
              const checked = channels[option.key];
              return (
                <label
                  key={option.key}
                  className={`flex cursor-pointer items-center gap-2 rounded-md border px-3 py-2 transition-colors ${
                    checked
                      ? 'border-cyan/35 bg-cyan/10 text-foreground'
                      : 'border-border/50 bg-background/40 text-secondary-text'
                  }`}
                >
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={(event) =>
                      setNotificationChannels({ [option.key]: event.target.checked })
                    }
                    className="h-3.5 w-3.5 accent-cyan"
                  />
                  <Icon className="h-3.5 w-3.5" />
                  <span className="min-w-0">
                    <span className="block text-xs font-medium">{option.label}</span>
                    <span className="block truncate text-caption text-muted-text">
                      {option.description}
                    </span>
                  </span>
                </label>
              );
            })}
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-2 text-caption text-muted-text">
            <span>{uiText('auto.components.2106')}{permission === 'granted' ? uiText('auto.components.2107') : permission === 'denied' ? uiText('auto.components.2108') : permission === 'unsupported' ? uiText('auto.components.2109') : uiText('auto.components.2110')}</span>
            {permission === 'default' || permission === 'denied' ? (
              <Button size="xsm" variant="outline" onClick={() => void requestDesktopPermission()}>
                {uiText('auto.components.2111')}
              </Button>
            ) : null}
          </div>
        </section>

        {items.length === 0 ? (
          <p className="rounded-md border border-border/50 bg-background/35 px-3 py-8 text-center text-xs text-muted-text">
            {uiText('auto.components.2112')}
          </p>
        ) : (
          <div className="grid min-h-0 gap-3 lg:grid-cols-[190px_minmax(0,1fr)]">
            <div className="flex gap-1 overflow-x-auto rounded-lg border border-border/55 bg-background/35 p-1 lg:flex-col lg:overflow-y-auto lg:overflow-x-hidden">
              {items.map((item) => (
                <button
                  key={item.code}
                  type="button"
                  onClick={() => setSelectedCode(item.code)}
                  className={`flex min-w-max items-center justify-between gap-2 rounded-md px-2.5 py-2 text-left text-xs transition-colors lg:min-w-0 ${
                    selectedCode === item.code
                      ? 'bg-cyan/10 text-cyan ring-1 ring-cyan/25'
                      : 'text-secondary-text hover:bg-hover hover:text-foreground'
                  }`}
                >
                  <span className="truncate">{item.name || item.code}</span>
                  <span className="font-mono text-caption text-muted-text">{item.code}</span>
                </button>
              ))}
            </div>

            {selectedItem ? (
              <div className="min-w-0 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="text-sm font-semibold text-foreground">
                      {selectedItem.name || selectedItem.code}
                      <span className="ml-2 font-mono text-xs text-muted-text">{selectedItem.code}</span>
                    </div>
                    <p className="mt-0.5 text-caption text-muted-text">
                      {uiText('auto.components.1849')} {selectedItem.buyPrice == null ? uiText('auto.components.2113') : selectedItem.buyPrice.toFixed(2)}
                      {selectedItem.buyPriceSource === 'position' ? ' ' + uiText('auto.components.2114') : selectedItem.buyPriceSource === 'manual' ? ' ' + uiText('auto.components.2115') : ''}
                    </p>
                  </div>
                  <Button size="xsm" variant="ghost" onClick={applySelectedToAll}>
                    {uiText('auto.components.2116')}
                  </Button>
                </div>

                {FIELD_GROUPS.map((group) => {
                  const Icon = group.icon;
                  return (
                    <section key={group.title} className="rounded-lg border border-border/55 bg-background/35 p-3">
                      <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-foreground">
                        <Icon className="h-3.5 w-3.5 text-cyan" />
                        {group.title}
                      </div>
                      <div className="grid grid-cols-2 gap-2 lg:grid-cols-4">
                        {group.fields.map((field) => (
                          <label key={field.key} className="min-w-0">
                            <span className="mb-1 block text-caption text-muted-text">{field.label}</span>
                            <span className="relative block">
                              <input
                                type="number"
                                min="0"
                                step="0.01"
                                value={drafts[selectedCode]?.[field.key] ?? ''}
                                placeholder={field.placeholder}
                                onChange={(event) => updateDraft(field.key, event.target.value)}
                                className="h-8 w-full rounded-md border border-border/60 bg-background/65 px-2 pr-7 font-mono text-xs text-foreground outline-none transition-colors focus:border-cyan/50"
                                data-testid={`monitor-alert-${field.key}-${selectedCode}`}
                              />
                              <span className="pointer-events-none absolute right-2 top-1/2 -translate-y-1/2 text-caption text-muted-text">
                                {field.suffix}
                              </span>
                            </span>
                          </label>
                        ))}
                      </div>
                    </section>
                  );
                })}
                {error ? (
                  <p role="alert" className="rounded-md border border-danger/40 bg-danger/10 px-3 py-2 text-xs text-danger">
                    {error}
                  </p>
                ) : null}
              </div>
            ) : null}
          </div>
        )}
      </div>
    </Modal>
  );
};
