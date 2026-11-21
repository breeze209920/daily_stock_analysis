import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AgentWorkflowsPage } from '../AgentWorkflowsPage';

const { startWorkflowStreamMock } = vi.hoisted(() => ({
  startWorkflowStreamMock: vi.fn(),
}));

vi.mock('../../api/agent', () => ({
  agentApi: { startWorkflowStream: startWorkflowStreamMock },
}));

vi.mock('react-markdown', () => ({
  default: ({ children }: any) => <div data-testid="markdown">{children}</div>,
}));

vi.mock('remark-gfm', () => ({ default: () => vi.fn() }));

vi.mock('../../components/common', () => ({
  Button: ({ children, onClick, disabled, className }: any) => (
    <button type="button" onClick={onClick} disabled={disabled} className={className}>{children}</button>
  ),
  Input: (props: any) => <input {...props} />,
  InlineAlert: ({ message }: any) => <div role="alert">{message}</div>,
  Badge: ({ children }: any) => <span>{children}</span>,
}));

function streamFrom(chunks: string[]): Response {
  const encoder = new TextEncoder();
  return {
    body: new ReadableStream({
      start(controller) {
        chunks.forEach((c) => controller.enqueue(encoder.encode(c)));
        controller.close();
      },
    }),
  } as unknown as Response;
}

describe('AgentWorkflowsPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    // jsdom 未实现 scrollIntoView
    Element.prototype.scrollIntoView = vi.fn();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('默认渲染工作流卡片与运行配置', () => {
    render(<AgentWorkflowsPage />);
    expect(screen.getByText('Agent 深度工作流')).toBeInTheDocument();
    expect(screen.getByText('大盘深度复盘')).toBeInTheDocument();
    expect(screen.getByText('个股深潜报告')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /启动工作流/ })).toBeInTheDocument();
  });

  it('选择个股深潜后显示股票代码输入', () => {
    render(<AgentWorkflowsPage />);
    expect(screen.queryByPlaceholderText(/600519.SH/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('个股深潜报告'));
    expect(screen.getByPlaceholderText(/600519.SH/)).toBeInTheDocument();
  });

  it('个股工作流未填代码时提示', async () => {
    render(<AgentWorkflowsPage />);
    fireEvent.click(screen.getByText('个股深潜报告'));
    fireEvent.click(screen.getByRole('button', { name: /启动工作流/ }));
    await waitFor(() => {
      expect(screen.getByText('请输入股票代码')).toBeInTheDocument();
    });
    expect(startWorkflowStreamMock).not.toHaveBeenCalled();
  });

  it('运行工作流：阶段事件 + 成功报告', async () => {
    startWorkflowStreamMock.mockResolvedValue(streamFrom([
      'data: {"type":"stage_start","stage":"collect","message":"开始收集数据"}\n',
      'data: {"type":"done","success":true,"content":"# 最终报告"}\n',
    ]));
    render(<AgentWorkflowsPage />);
    fireEvent.click(screen.getByRole('button', { name: /启动工作流/ }));

    await waitFor(() => {
      expect(screen.getByText('开始收集数据')).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(screen.getByText('执行完毕')).toBeInTheDocument();
    });
    expect(screen.getByTestId('markdown')).toHaveTextContent('# 最终报告');
    expect(startWorkflowStreamMock).toHaveBeenCalledWith(
      { workflow_name: 'market_review', parameters: {} },
      expect.anything(),
    );
  });

  it('done 事件 success=false 展示错误', async () => {
    startWorkflowStreamMock.mockResolvedValue(streamFrom([
      'data: {"type":"done","success":false,"error":"工作流执行失败"}\n',
    ]));
    render(<AgentWorkflowsPage />);
    fireEvent.click(screen.getByRole('button', { name: /启动工作流/ }));
    await waitFor(() => {
      expect(screen.getByText('工作流执行失败')).toBeInTheDocument();
    });
  });

  it('error 事件中断执行', async () => {
    startWorkflowStreamMock.mockResolvedValue(streamFrom([
      'data: {"type":"stage_start","stage":"x","message":"阶段A"}\n',
      'data: {"type":"error","message":"执行过程发生错误"}\n',
    ]));
    render(<AgentWorkflowsPage />);
    fireEvent.click(screen.getByRole('button', { name: /启动工作流/ }));
    await waitFor(() => {
      expect(screen.getByText('执行过程发生错误')).toBeInTheDocument();
    });
  });

  it('非法 SSE 行被跳过不崩溃', async () => {
    const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    startWorkflowStreamMock.mockResolvedValue(streamFrom([
      'data: not-json\n',
      'data: {"type":"done","success":true,"content":"ok"}\n',
    ]));
    render(<AgentWorkflowsPage />);
    fireEvent.click(screen.getByRole('button', { name: /启动工作流/ }));
    await waitFor(() => {
      expect(screen.getByTestId('markdown')).toHaveTextContent('ok');
    });
    expect(consoleSpy).toHaveBeenCalled();
    consoleSpy.mockRestore();
  });

  it('响应无 body 时报错', async () => {
    startWorkflowStreamMock.mockResolvedValue({ body: null } as unknown as Response);
    render(<AgentWorkflowsPage />);
    fireEvent.click(screen.getByRole('button', { name: /启动工作流/ }));
    await waitFor(() => {
      expect(screen.getByText('ReadableStream not supported in this browser.')).toBeInTheDocument();
    });
  });

  it('网络异常展示错误信息', async () => {
    startWorkflowStreamMock.mockRejectedValue(new Error('请求失败'));
    render(<AgentWorkflowsPage />);
    fireEvent.click(screen.getByRole('button', { name: /启动工作流/ }));
    await waitFor(() => {
      expect(screen.getByText('请求失败')).toBeInTheDocument();
    });
  });

  it('运行期间禁用交互', async () => {
    let resolveReader: (value?: any) => void = () => {};
    const pending = new Promise((resolve) => { resolveReader = resolve; });
    startWorkflowStreamMock.mockResolvedValue({
      body: new ReadableStream({
        start(controller) {
          pending.then(() => {
            const encoder = new TextEncoder();
            controller.enqueue(encoder.encode('data: {"type":"done","success":true,"content":"ok"}\n'));
            controller.close();
          });
        },
      }),
    } as unknown as Response);

    render(<AgentWorkflowsPage />);
    fireEvent.click(screen.getByRole('button', { name: /启动工作流/ }));
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /智能体协作中/ })).toBeDisabled();
    });
    resolveReader();
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /启动工作流/ })).toBeEnabled();
    });
  });
});
