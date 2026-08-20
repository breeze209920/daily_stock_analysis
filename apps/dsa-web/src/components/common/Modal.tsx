import type { FC, ReactNode } from 'react';
import React from 'react';

export interface ModalProps {
  title?: ReactNode;
  open?: boolean;
  visible?: boolean;
  onOk?: () => void;
  onCancel?: () => void;
  confirmLoading?: boolean;
  width?: number | string;
  footer?: ReactNode;
  children?: ReactNode;
  destroyOnClose?: boolean;
  maskClosable?: boolean;
}

export const Modal: FC<ModalProps> & { confirm?: (config: any) => void } = ({
  title,
  open,
  visible,
  onOk,
  onCancel,
  confirmLoading,
  width,
  footer,
  children,
}) => {
  const isOpen = open !== undefined ? open : visible;
  if (!isOpen) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center overflow-auto bg-black bg-opacity-50">
      <div 
        className="relative bg-white rounded-lg shadow-xl flex flex-col"
        style={{ width: width || 520, maxWidth: '95vw', maxHeight: '90vh' }}
      >
        <div className="px-6 py-4 border-b flex justify-between items-center shrink-0">
          <h3 className="text-lg font-medium">{title}</h3>
          <button onClick={onCancel} className="text-gray-400 hover:text-gray-500 focus:outline-none">
            <svg className="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>
        
        <div className="px-6 py-4 overflow-y-auto">
          {children}
        </div>
        
        {footer !== null && (
          <div className="px-6 py-4 border-t bg-gray-50 flex justify-end gap-2 shrink-0 rounded-b-lg">
            {footer !== undefined ? footer : (
              <>
                <button 
                  onClick={onCancel}
                  className="px-4 py-2 text-sm text-gray-700 bg-white border border-gray-300 rounded hover:bg-gray-50 focus:outline-none"
                >
                  取消
                </button>
                <button
                  onClick={onOk}
                  disabled={confirmLoading}
                  className="px-4 py-2 text-sm text-white bg-blue-600 rounded hover:bg-blue-700 focus:outline-none disabled:opacity-50"
                >
                  {confirmLoading ? '处理中...' : '确定'}
                </button>
              </>
            )}
          </div>
        )}
      </div>
    </div>
  );
};

Modal.confirm = (config: any) => {
  if (window.confirm(config.title + '\n' + (config.content || ''))) {
    if (config.onOk) config.onOk();
  } else {
    if (config.onCancel) config.onCancel();
  }
};
