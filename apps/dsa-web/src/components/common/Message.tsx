

// A simple global notification system replacement for antd's notification/message
export const MessageContainer: React.FC = () => {
  return null; // Implemented later if needed, mostly we just shim it for now
};

export const AppMessage = {
  success: (args: string | { message: string; description?: string; [key: string]: any }) => {
    console.log('[SUCCESS]', args.message, args.description);
  },
  error: (args: string | { message: string; description?: string; [key: string]: any }) => {
    console.error('[ERROR]', args.message, args.description);
  },
  info: (args: string | { message: string; description?: string; [key: string]: any }) => {
    console.log('[INFO]', args.message, args.description);
  },
  warning: (args: string | { message: string; description?: string; [key: string]: any }) => {
    console.warn('[WARNING]', args.message, args.description);
  },
  destroy: (key?: string) => {
    console.log('[DESTROY MESSAGES]');
  }
};

export const notification = AppMessage;
export const message = AppMessage;
