/**
 * 静研堂 (Sanctum) API 集合。
 *
 * 后端路由：
 *   /api/v1/sanctum/seats/*       → 空间预约（见 sanctumSeatsApi）
 *   /api/v1/sanctum/workbench/*   → 投研工作台（见 sanctumWorkbenchApi）
 *
 * 前端：统一使用 apiClient + unwrap（见 src/api/notepad.ts 惯例）
 */
import apiClient from './index';

const SEATS_BASE = '/api/v1/sanctum/seats';
const WB_BASE = '/api/v1/sanctum/workbench';
const HUB_BASE = '/api/v1/sanctum/hub';

// --------------------------------------------------------------------------- #
// 类型定义                                                                      #
// --------------------------------------------------------------------------- #

export type SeatZone = 'zen' | 'study' | 'booth' | 'lounge';
export type SeatStatus = 'active' | 'inactive';
export type ReservationStatus = 'pending' | 'confirmed' | 'checked_in' | 'completed' | 'cancelled';

export interface Seat {
  id: number;
  seat_code: string;
  zone: SeatZone;
  capacity: number;
  status: SeatStatus;
  hourly_rate: number;
  description: string;
  created_at?: string | null;
}

export interface Reservation {
  id: number;
  seat_id: number;
  seat_code: string;
  user_id: string;
  user_name?: string | null;
  start_time: string;          // ISO datetime
  end_time: string;
  notes?: string | null;
  status: ReservationStatus;
  amount?: number | null;
  checkin_at?: string | null;
  checkout_at?: string | null;
  created_at?: string | null;
}

export interface CreateReservationBody {
  seat_code: string;
  start_time: string;          // 'YYYY-MM-DDTHH:mm'
  end_time: string;
  notes?: string;
}

const unwrap = <T,>(payload: unknown): T => (payload as { data?: T }).data as T;

// --------------------------------------------------------------------------- #
// API methods                                                                   #
// --------------------------------------------------------------------------- #

export const sanctumSeatsApi = {
  /**
   * 列出座位（可按 zone 筛选）。
   * 返回 { items: Seat[], total: number }
   */
  listSeats: async (params?: { zone?: SeatZone | null }): Promise<Seat[]> => {
    const response = await apiClient.get<unknown>(`${SEATS_BASE}/seats`, { params, silent: true });
    return unwrap<{ items: Seat[] }>(response)?.items ?? [];
  },

  /** 获取单个座位详情。 */
  getSeat: async (seatCode: string): Promise<Seat | null> => {
    const response = await apiClient.get<unknown>(`${SEATS_BASE}/seats/${encodeURIComponent(seatCode)}`);
    return unwrap<Seat | null>(response) ?? null;
  },

  /**
   * 创建预约。
   * 后端会校验时段冲突 + 计算 amount。
   */
  createReservation: async (body: CreateReservationBody): Promise<Reservation> => {
    const response = await apiClient.post<unknown>(`${SEATS_BASE}/reservations`, body);
    return unwrap<{ item: Reservation }>(response).item;
  },

  /**
   * 我的预约列表（默认全部状态；可按 status 过滤）。
   */
  listMyReservations: async (params?: { status?: ReservationStatus | null; limit?: number }): Promise<Reservation[]> => {
    const response = await apiClient.get<unknown>(`${SEATS_BASE}/reservations`, { params, silent: true });
    return unwrap<{ items: Reservation[] }>(response)?.items ?? [];
  },

  /** 取消预约。 */
  cancelReservation: async (reservationId: number): Promise<Reservation> => {
    const response = await apiClient.post<unknown>(`${SEATS_BASE}/reservations/${reservationId}/cancel`, {});
    return unwrap<{ item: Reservation }>(response).item;
  },

  /** 签到（抵达空间）。 */
  checkIn: async (reservationId: number): Promise<Reservation> => {
    const response = await apiClient.post<unknown>(`${SEATS_BASE}/reservations/${reservationId}/check-in`, {});
    return unwrap<{ item: Reservation }>(response).item;
  },

  /** 签出（离开空间）。 */
  checkOut: async (reservationId: number): Promise<Reservation> => {
    const response = await apiClient.post<unknown>(`${SEATS_BASE}/reservations/${reservationId}/check-out`, {});
    return unwrap<{ item: Reservation }>(response).item;
  },
};

// =========================================================================== #
// Workbench types                                                             #
// =========================================================================== #

export interface WorkspaceItem {
  id: number;
  user_id: string;
  group_name: string;
  code: string;
  name?: string | null;
  market?: string | null;
  tags?: string | null;
  notes?: string | null;
  source?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface HoldingItem {
  id: number;
  user_id: string;
  code: string;
  name?: string | null;
  market?: string | null;
  notes?: string | null;
  tags?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface StockNote {
  id: number;
  user_id: string;
  code: string;
  name?: string | null;
  title: string;
  category: string;
  content: string;
  tags?: string | null;
  image_refs?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface WorkspaceUpsertBody {
  group_name?: string;
  code: string;
  name?: string;
  market?: string;
  tags?: string;
  notes?: string;
}

export interface HoldingUpsertBody {
  code: string;
  name?: string;
  market?: string;
  notes?: string;
  tags?: string;
}

export interface StockNoteCreateBody {
  code: string;
  title: string;
  content: string;
  name?: string;
  category?: string;
  tags?: string;
  image_refs?: string;
}

export interface StockNotePatchBody {
  title?: string;
  content?: string;
  category?: string;
  tags?: string;
  image_refs?: string;
}

// =========================================================================== #
// sanctumWorkbenchApi                                                         #
// =========================================================================== #

export const sanctumWorkbenchApi = {
  // --- 自选股池 ---

  listGroups: async (): Promise<string[]> => {
    const response = await apiClient.get<unknown>(`${WB_BASE}/workspace/groups`, { silent: true });
    return unwrap<{ groups: string[] }>(response)?.groups ?? [];
  },

  listWorkspace: async (params?: { group_name?: string | null }): Promise<WorkspaceItem[]> => {
    const response = await apiClient.get<unknown>(`${WB_BASE}/workspace`, { params, silent: true });
    return unwrap<{ items: WorkspaceItem[] }>(response)?.items ?? [];
  },

  upsertWorkspace: async (body: WorkspaceUpsertBody): Promise<WorkspaceItem> => {
    const response = await apiClient.post<unknown>(`${WB_BASE}/workspace`, body);
    return unwrap<WorkspaceItem>(response);
  },

  removeWorkspace: async (groupName: string, code: string): Promise<void> => {
    await apiClient.delete(`${WB_BASE}/workspace/${encodeURIComponent(groupName)}/${encodeURIComponent(code)}`);
  },

  syncFromSystem: async (groupName = '系统自选'): Promise<{ count: number; group_name: string }> => {
    const response = await apiClient.post<unknown>(`${WB_BASE}/workspace/sync-from-system`, null, {
      params: { group_name: groupName },
    });
    return unwrap<{ count: number; group_name: string }>(response);
  },

  // --- 持仓 ---

  listHoldings: async (): Promise<HoldingItem[]> => {
    const response = await apiClient.get<unknown>(`${WB_BASE}/holdings`, { silent: true });
    return unwrap<{ items: HoldingItem[] }>(response)?.items ?? [];
  },

  upsertHolding: async (body: HoldingUpsertBody): Promise<HoldingItem> => {
    const response = await apiClient.post<unknown>(`${WB_BASE}/holdings`, body);
    return unwrap<HoldingItem>(response);
  },

  removeHolding: async (code: string): Promise<void> => {
    await apiClient.delete(`${WB_BASE}/holdings/${encodeURIComponent(code)}`);
  },

  // --- 研报笔记 ---

  listNotes: async (params?: { code?: string | null; limit?: number }): Promise<StockNote[]> => {
    const response = await apiClient.get<unknown>(`${WB_BASE}/notes`, { params, silent: true });
    return unwrap<{ items: StockNote[] }>(response)?.items ?? [];
  },

  createNote: async (body: StockNoteCreateBody): Promise<StockNote> => {
    const response = await apiClient.post<unknown>(`${WB_BASE}/notes`, body);
    return unwrap<StockNote>(response);
  },

  updateNote: async (noteId: number, body: StockNotePatchBody): Promise<StockNote> => {
    const response = await apiClient.patch<unknown>(`${WB_BASE}/notes/${noteId}`, body);
    return unwrap<StockNote>(response);
  },

  deleteNote: async (noteId: number): Promise<void> => {
    await apiClient.delete(`${WB_BASE}/notes/${noteId}`);
  },
};

// =========================================================================== #
// Hub types (presence + messages)                                              #
// =========================================================================== #

export interface OnlineUser {
  user_id: string;
  user_name: string;
  zone?: string | null;
  status_message?: string | null;
  avatar?: string | null;
  allow_contact: boolean;
  last_heartbeat?: string | null;
  is_online?: boolean;
}

export interface ChatMessage {
  id: number;
  session_id: string;
  sender_id: string;
  sender_name: string;
  receiver_id: string;
  receiver_name?: string | null;
  content: string;
  created_at?: string | null;
  risk_check?: string;      // pass / warn / block
  seat_booth_code?: string | null;
}

export interface Conversation {
  session_id: string;
  peer_id: string;
  peer_name: string;
  peer_allow_contact: boolean;
  last_message?: string | null;
  last_message_at?: string | null;
  unread_count: number;
  is_online?: boolean;
}

export interface HeartbeatBody {
  zone?: string;
  status_message?: string;
  avatar?: string;
  allow_contact?: boolean;
}

export interface SendMessageBody {
  receiver_id: string;
  content: string;
  seat_booth_code?: string;
}

// =========================================================================== #
// sanctumHubApi                                                               #
// =========================================================================== #

export const sanctumHubApi = {
  // --- Presence ---

  heartbeat: async (body: HeartbeatBody): Promise<void> => {
    await apiClient.post<unknown>(`${HUB_BASE}/heartbeat`, body);
  },

  goOffline: async (): Promise<void> => {
    await apiClient.post<unknown>(`${HUB_BASE}/offline`, {});
  },

  listOnline: async (params?: { zone?: string | null }): Promise<OnlineUser[]> => {
    const response = await apiClient.get<unknown>(`${HUB_BASE}/online`, { params, silent: true });
    return unwrap<{ items: OnlineUser[] }>(response)?.items ?? [];
  },

  setContactPreference: async (allowContact: boolean): Promise<{ allow_contact: boolean }> => {
    const response = await apiClient.post<unknown>(`${HUB_BASE}/contact-preference`, { allow_contact: allowContact });
    return unwrap<{ allow_contact: boolean }>(response);
  },

  // --- Messages ---

  sendMessage: async (body: SendMessageBody): Promise<ChatMessage> => {
    const response = await apiClient.post<unknown>(`${HUB_BASE}/messages/send`, body);
    return unwrap<ChatMessage>(response);
  },

  listConversations: async (): Promise<Conversation[]> => {
    const response = await apiClient.get<unknown>(`${HUB_BASE}/messages/conversations`, { silent: true });
    return unwrap<{ items: Conversation[] }>(response)?.items ?? [];
  },

  listSessionMessages: async (sessionId: string, limit = 200): Promise<ChatMessage[]> => {
    const response = await apiClient.get<unknown>(`${HUB_BASE}/messages/session`, {
      params: { session_id: sessionId, limit },
      silent: true,
    });
    return unwrap<{ items: ChatMessage[] }>(response)?.items ?? [];
  },

  markSessionRead: async (sessionId: string): Promise<{ read_count: number }> => {
    const response = await apiClient.post<unknown>(`${HUB_BASE}/messages/read`, { session_id: sessionId });
    return unwrap<{ read_count: number }>(response);
  },

  countUnread: async (): Promise<number> => {
    const response = await apiClient.get<unknown>(`${HUB_BASE}/messages/unread`, { silent: true });
    return unwrap<{ unread: number }>(response)?.unread ?? 0;
  },

  buildSessionId: async (otherUserId: string): Promise<string> => {
    const response = await apiClient.get<unknown>(`${HUB_BASE}/messages/session-id`, {
      params: { other_user_id: otherUserId },
    });
    return unwrap<{ session_id: string }>(response).session_id;
  },
};

