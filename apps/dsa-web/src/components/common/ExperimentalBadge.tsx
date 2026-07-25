import React from 'react';
import { Tag, Tooltip } from 'antd';
import { ExperimentOutlined } from '@ant-design/icons';

export interface ExperimentalBadgeProps {
  version?: string;
  riskLevel?: 'low' | 'medium' | 'high';
  tooltip?: string;
}

const colorMap = {
  low: 'green',
  medium: 'orange',
  high: 'volcano',
};

export const ExperimentalBadge: React.FC<ExperimentalBadgeProps> = ({ 
  version = 'Beta', 
  riskLevel = 'medium',
  tooltip = '此为实验性量化功能，请注意策略风险'
}) => {
  return (
    <Tooltip title={tooltip}>
      <Tag icon={<ExperimentOutlined />} color={colorMap[riskLevel]} style={{ marginLeft: 8 }}>
        {version} (风险: {riskLevel.toUpperCase()})
      </Tag>
    </Tooltip>
  );
};
