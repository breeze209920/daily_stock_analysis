import { create } from 'zustand';
import { persist, createJSONStorage } from 'zustand/middleware';

/** seenNoticeKeys 保留上限，避免长期运行无限增长 */
export const IPO_SEEN_NOTICE_LIMIT = 200;

/** 新股提醒偏好 */
export interface IpoPrefs {
  /** 播放提示音 */
  soundEnabled: boolean;
  /** 系统级通知（桌面推送） */
  systemNotifyEnabled: boolean;
  /** 应用内 toast 提醒 */
  toastEnabled: boolean;
}

interface IpoState extends IpoPrefs {
  /** 已提醒过的 notice key（持久化，避免刷新后重复弹） */
  seenNoticeKeys: string[];
  setPref: (partial: Partial<IpoPrefs>) => void;
  markNoticeSeen: (key: string) => void;
  /** 仅保留 keysToKeep 中的 key，用于清理过期 notice */
  pruneSeenKeys: (keysToKeep: string[]) => void;
}

export const useIpoStore = create<IpoState>()(
  persist(
    (set) => ({
      soundEnabled: true,
      systemNotifyEnabled: false,
      toastEnabled: true,
      seenNoticeKeys: [],
      setPref: (partial) => {
        set(partial);
      },
      markNoticeSeen: (key) => {
        set((state) => {
          if (state.seenNoticeKeys.includes(key)) {
            return state;
          }
          const next = [...state.seenNoticeKeys, key];
          return {
            seenNoticeKeys: next.length > IPO_SEEN_NOTICE_LIMIT
              ? next.slice(next.length - IPO_SEEN_NOTICE_LIMIT)
              : next,
          };
        });
      },
      pruneSeenKeys: (keysToKeep) => {
        set((state) => {
          const keep = new Set(keysToKeep);
          const next = state.seenNoticeKeys.filter((key) => keep.has(key));
          if (next.length === state.seenNoticeKeys.length) {
            return state;
          }
          return { seenNoticeKeys: next };
        });
      },
    }),
    {
      name: 'dsa_ipo_prefs',
      storage: createJSONStorage(() => localStorage),
    },
  ),
);
