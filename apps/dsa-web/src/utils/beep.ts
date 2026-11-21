/** Web Audio 短提示音工具（供 T+0 监控矩阵与新股提醒复用） */

export interface PlayBeepOptions {
  /** 起始频率（Hz），默认 880 */
  frequency?: number;
  /** 结束频率（Hz），默认 1760 */
  endFrequency?: number;
  /** 持续时长（秒），默认 0.3 */
  duration?: number;
}

/**
 * 播放一段短促上扬的提示音。
 * 静默吞掉浏览器 Autoplay 限制与音频设备不可用异常，不产生控制台告警。
 */
export const playBeep = (options: PlayBeepOptions = {}): void => {
  try {
    const { frequency = 880, endFrequency = 1760, duration = 0.3 } = options;
    const AudioContextClass = window.AudioContext || (window as any).webkitAudioContext;
    if (!AudioContextClass) return;
    const ctx = new AudioContextClass();
    if (ctx.state === 'suspended') {
      ctx.resume().catch(() => {});
    }
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.type = 'sine';
    osc.frequency.setValueAtTime(frequency, ctx.currentTime);
    osc.frequency.exponentialRampToValueAtTime(endFrequency, ctx.currentTime + 0.1);
    gain.gain.setValueAtTime(0.1, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + duration);
    osc.start();
    osc.stop(ctx.currentTime + duration);
  } catch {
    // 静默忽略 Autoplay 限制与音频设备不可用异常，不产生控制台警告
  }
};
