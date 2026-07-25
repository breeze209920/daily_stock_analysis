import React from 'react';
import { Space, Button, Typography, Tooltip } from 'antd';
import { SyncOutlined, ClockCircleOutlined } from '@ant-design/icons';
import dayjs from 'dayjs';

const { Text } = Typography;

export interface CacheStatusPanelProps {
  lastUpdated?: string | number;
  loading?: boolean;
  onRefresh?: () => void;
}

export const CacheStatusPanel: React.FC<CacheStatusPanelProps> = ({ lastUpdated, loading, onRefresh }) => {
  const displayTime = lastUpdated ? dayjs(lastUpdated).format('YYYY-MM-DD HH:mm:ss') : '无缓存';

  return (
    <Space align="center" style={{ marginBottom: 16 }}>
      <Tooltip title="最后更新时间">
        <Text type="secondary" style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
          <ClockCircleOutlined />
          {displayTime}
        </Text>
      </Tooltip>
      <Button 
        type="dashed" 
        size="small" 
        icon={<SyncOutlined spin={loading} />} 
        onClick={onRefresh}
        disabled={loading}
      >
        刷新数据
      </Button>
    </Space>
  );
};
