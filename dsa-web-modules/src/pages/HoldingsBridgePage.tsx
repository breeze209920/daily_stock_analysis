/**
 * 持仓打通页面（入口 + 面板同页组装）
 *
 * 目标路径：apps/dsa-web/src/pages/HoldingsBridgePage.tsx
 * 路由：可挂载到个股栏所在的智能评估页，或独立 /holdings 路由。
 * 若你的入口与面板原本分处两页，只需保证两者都 import 同一个
 * useHoldingsBridge store 即可打通——不必同页。
 */
import type React from 'react';
import { RefreshCw } from 'lucide-react';
import { PageHeader, SectionCard } from '../components/common';
import EvalToolGrid from '../components/eval/EvalToolGrid';
import MyHoldingsPanel from '../components/holdings/MyHoldingsPanel';
import { useHoldingsBridge } from '../store/useHoldingsBridge';

interface Props {
  /** 与四价强弱榜 / 临时持仓一致的个股详情入口 */
  onSelectStock: (code: string, name: string) => void;
  /** 非持仓评估入口的跳转 */
  onOtherEntry?: (key: string, label: string) => void;
}

export default function HoldingsBridgePage({
  onSelectStock,
  onOtherEntry,
}: Props): React.ReactElement {
  const refresh = useHoldingsBridge((s) => s.refresh);

  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="智能评估 · 个股栏"
        action={
          <button
            type="button"
            className="rounded-lg bg-primary text-bg text-sm font-bold px-4 py-2 flex items-center gap-1.5"
            onClick={() => void refresh()}
          >
            <RefreshCw className="h-4 w-4" /> 开始评估
          </button>
        }
      />

      <SectionCard>
        <div className="px-4 py-3 text-sm text-secondary border-b border-border">
          ⚡ 智能评估 · 已更新 <b className="font-mono text-primary">实时</b>
        </div>
        <div className="p-4">
          <EvalToolGrid onOtherEntry={onOtherEntry} />
        </div>
      </SectionCard>

      <MyHoldingsPanel onSelectStock={onSelectStock} />
    </div>
  );
}
