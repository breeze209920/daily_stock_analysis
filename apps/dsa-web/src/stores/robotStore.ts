import { create } from 'zustand';

export interface SystemMessage {
  id: string;
  time: string;
  content: string;
  type?: 'alert' | 'info' | 'success';
}

interface RobotState {
  isRealtimeMode: boolean;
  setRealtimeMode: (val: boolean) => void;
  
  isWidgetVisible: boolean;
  setWidgetVisible: (val: boolean) => void;

  /** 助手浮窗是否处于展开态：右下角其它浮标（如蜘蛛按钮）据此让位，避免被 z-100 的面板盖住 */
  widgetExpanded: boolean;
  setWidgetExpanded: (val: boolean) => void;
  
  widgetOpacity: number;
  setWidgetOpacity: (val: number) => void;
  
  robotStatus: 'idle' | 'scanning' | 'analyzing' | 'alert';
  setRobotStatus: (status: 'idle' | 'scanning' | 'analyzing' | 'alert') => void;
  
  latestMessage: string;
  setLatestMessage: (msg: string) => void;
  
  messageHistory: SystemMessage[];
  addMessageToHistory: (msg: Omit<SystemMessage, 'id' | 'time'>) => void;
  clearHistory: () => void;

  marketMood: 'bull' | 'bear' | 'neutral';
  setMarketMood: (mood: 'bull' | 'bear' | 'neutral') => void;

  activeTaskCount: number;
  setActiveTaskCount: (count: number) => void;
  
  recommendations: any;
  setRecommendations: (recs: any) => void;
}

export const useRobotStore = create<RobotState>((set) => ({
  isRealtimeMode: false,
  setRealtimeMode: (val) => set({ isRealtimeMode: val }),
  
  isWidgetVisible: true,
  setWidgetVisible: (val) => set({ isWidgetVisible: val }),

  widgetExpanded: false,
  setWidgetExpanded: (val) => set({ widgetExpanded: val }),
  
  widgetOpacity: 1,
  setWidgetOpacity: (val) => set({ widgetOpacity: val }),
  
  robotStatus: 'idle',
  setRobotStatus: (status) => set({ robotStatus: status }),
  
  latestMessage: '甲乙机器人待命中...',
  setLatestMessage: (msg) => set({ latestMessage: msg }),
  
  messageHistory: [],
  addMessageToHistory: (msg) => set((state) => {
    const newMessage = {
      ...msg,
      id: Math.random().toString(36).substr(2, 9),
      time: new Date().toLocaleTimeString('zh-CN', { hour12: false, hour: '2-digit', minute: '2-digit' })
    };
    return {
      messageHistory: [newMessage, ...state.messageHistory].slice(0, 10),
      latestMessage: msg.content
    };
  }),
  clearHistory: () => set({ messageHistory: [], latestMessage: '已清空消息', robotStatus: 'idle' }),

  marketMood: 'neutral',
  setMarketMood: (mood) => set({ marketMood: mood }),

  activeTaskCount: 0,
  setActiveTaskCount: (count) => set({ activeTaskCount: count }),

  recommendations: null,
  setRecommendations: (recs) => set({ recommendations: recs }),
}));

