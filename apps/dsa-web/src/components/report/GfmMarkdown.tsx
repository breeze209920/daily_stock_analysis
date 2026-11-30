import type React from 'react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

/**
 * 全站唯一的 Markdown 渲染入口。
 *
 * react-markdown + remark-gfm 插件配置在此收敛（此前 4 个页面/组件各自引入，
 * 且 RobotDashboardPage 存在一处不带 GFM 的渲染导致口径分裂）。
 * 页面只负责外层 prose 容器样式，插件配置不得在调用方重复声明。
 */
export const GfmMarkdown: React.FC<{ content: string }> = ({ content }) => (
  <Markdown remarkPlugins={[remarkGfm]}>{content}</Markdown>
);
