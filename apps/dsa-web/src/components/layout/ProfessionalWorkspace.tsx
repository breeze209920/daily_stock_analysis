import React, { useState, useEffect } from 'react';
import { Layout, Button, Typography, Space } from 'antd';
import { SaveOutlined, DesktopOutlined } from '@ant-design/icons';
// import GridLayout from 'react-grid-layout';
// import 'react-grid-layout/css/styles.css';
// import 'react-resizable/css/styles.css';

const { Header, Content } = Layout;
const { Title } = Typography;

export const ProfessionalWorkspace: React.FC<{children?: React.ReactNode}> = ({ children }) => {
  const [layout, setLayout] = useState([
    { i: 'hotspot', x: 0, y: 0, w: 6, h: 4 },
    { i: 'strategy', x: 6, y: 0, w: 6, h: 4 },
    { i: 'factor_heatmap', x: 0, y: 4, w: 6, h: 4 },
    { i: 'risk_parity', x: 6, y: 4, w: 6, h: 4 },
    { i: 'backtest', x: 0, y: 8, w: 12, h: 4 }
  ]);

  // Global hotkeys
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.altKey && e.key === 'r') {
        e.preventDefault();
        console.log('Shortcut triggered: Run Backtest');
        // trigger backtest
      }
      if (e.altKey && e.key === 's') {
        e.preventDefault();
        console.log('Shortcut triggered: Save Template');
        // trigger save template
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, []);

  return (
    <Layout className="min-h-screen bg-background">
      <Header className="bg-surface border-b border-border/50 px-5 flex justify-between items-center h-auto py-3">
        <Title level={4} className="!text-foreground !m-0 flex items-center gap-2">
          <DesktopOutlined /> 专业量化工作区
        </Title>
        <Space>
          <Button type="primary" icon={<SaveOutlined />}>保存布局模板 (Alt+S)</Button>
          <Button>运行回测 (Alt+R)</Button>
        </Space>
      </Header>
      <Content className="p-5">
        {/* Placeholder for react-grid-layout integration */}
        <div className="text-foreground border border-dashed border-border/50 p-5 text-center bg-card rounded-xl">
          <h2>Grid Layout 挂载点</h2>
          <p className="text-secondary-text">此处将使用 react-grid-layout 渲染拖拽式的工作区，支持多模块（热点分析、策略参数配置、回测图表、因子相关性热力图、风险平价权重图）灵活组合。</p>
          
          <div className="flex justify-around mt-5 gap-4">
            <div className="flex-1 h-[300px] bg-surface/50 border border-border/50 rounded-lg flex items-center justify-center">
                <span className="text-muted-text">因子相关性热力图 (Factor Correlation Heatmap ECharts)</span>
            </div>
            <div className="flex-1 h-[300px] bg-surface/50 border border-border/50 rounded-lg flex items-center justify-center">
                <span className="text-muted-text">风险平价资产分布 (Risk Parity Distribution ECharts)</span>
            </div>
          </div>
          <div className="mt-5">
            {children}
          </div>
        </div>
      </Content>
    </Layout>
  );
};
