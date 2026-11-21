import type React from 'react';
import { useNavigate } from 'react-router-dom';
import { SimTradingDesk } from '../sim/SimTradingDesk';

export interface SimTradingHomePanelProps {
  onSelectStock?: (code: string) => void;
  visible?: boolean;
}

/**
 * 首页模拟交易入口。与 /sim 主交易台共用同一套账户、下单与成交组件，
 * 首页保持为可操作的紧凑工作台，完整研究能力进入主交易台。
 */
export const SimTradingHomePanel: React.FC<SimTradingHomePanelProps> = ({
  onSelectStock,
  visible = true,
}) => {
  const navigate = useNavigate();
  return (
    <div className="min-w-0">
      <SimTradingDesk
        mode="home"
        visible={visible}
        onSelectStock={onSelectStock}
        onOpenFullDesk={() => navigate('/sim')}
      />
    </div>
  );
};

export default SimTradingHomePanel;
