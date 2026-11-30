import apiClient from './index';

export type PlatformRole = 'admin' | 'manager' | 'trader' | 'viewer';

export interface PlatformUser {
  id: number;
  username: string;
  display_name: string;
  email: string;
  role: PlatformRole;
  status: 'active' | 'disabled' | 'locked';
  must_change_password: boolean;
  last_login_at?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface PlatformAccessInfo {
  access_type: 'trial' | 'licensed' | 'none' | string;
  label: string;
  expires_at?: string | null;
  remaining_seconds?: number | null;
  is_permanent: boolean;
  plan: string;
}

export interface PlatformAuthStatus {
  enabled: boolean;
  bootstrap_required: boolean;
  authenticated: boolean;
  machine_code: string;
  account_machine_code: string;
  device_code_requires_rotation?: boolean;
  user?: PlatformUser | null;
  access?: PlatformAccessInfo | null;
}

export interface PlatformDeviceInfo {
  hostname: string;
  os_name: string;
  os_version: string;
  architecture: string;
  processor: string;
  logical_cores?: number | null;
  python_version: string;
}

export interface PlatformAuthorizationRecord {
  status: 'active' | 'trial' | 'revoked' | 'expired' | 'unregistered' | 'none' | 'unknown' | string;
  status_label: string;
  max_sessions: number;
  registration_code_status: 'bound' | 'trial' | 'not_bound' | 'unknown' | string;
  registration_code_label: string;
  registered?: boolean | null;
  revoked?: boolean | null;
  is_permanent: boolean;
  license_id: string;
  license_type: string;
  license_user_name: string;
  company_name: string;
  contact_phone: string;
  email: string;
  remark: string;
  created_at?: string | null;
  expires_at?: string | null;
  days_remaining?: number | null;
  remaining_seconds?: number | null;
  last_checked_at?: string | null;
  remote_error: string;
}

export interface PlatformVendorInfo {
  name: string;
  product_name: string;
  app_code: string;
  license_service: string;
  support_channel: string;
  license_service_configured: boolean;
}

export interface PlatformAuthorizationDetail {
  machine_code: string;
  entitlement_machine_code: string;
  machine_matches_entitlement: boolean;
  device: PlatformDeviceInfo;
  user: PlatformUser;
  access: PlatformAccessInfo;
  registration: PlatformAuthorizationRecord;
  vendor: PlatformVendorInfo;
}

export interface PlatformMembershipNoticeItem {
  title: string;
  content: string;
  date: string;
}

export interface PlatformMembershipNotice {
  enabled: boolean;
  available: boolean;
  title: string;
  content: string;
  badge: string;
  updated_at?: string | null;
  link_text: string;
  link_url: string;
  items: PlatformMembershipNoticeItem[];
}

export interface PlatformUserWatchlistItem {
  id: number;
  symbol: string;
  market: string | null;
  level: 'watch' | 'special';
  buy_price: number | null;
  n1_info: string | null;
  n2_info: string | null;
  note: string | null;
  pinned: boolean;
  created_at: string | null;
  updated_at: string | null;
}

export interface PlatformSyncVersions {
  watchlist_version: string;
  settings_version: string;
  favorites_version: string;
  activity_version: string;
}

export interface PlatformActivityItem {
  id: number;
  activity_type: string;
  target: string | null;
  title: string | null;
  metadata: Record<string, unknown>;
  created_at: string | null;
}

export interface PlatformFavoriteItem {
  id: number;
  symbol: string;
  name: string | null;
  tags: string | null;
  note: string | null;
  created_at: string | null;
  updated_at: string | null;
}

const PLATFORM_BASE = '/api/v1/platform';

export interface PlatformContactUploadItem {
  display_name?: string;
  phone?: string;
  email?: string;
}

export interface PlatformContactBookItem {
  id: number;
  display_name: string;
  phone: string;
  email: string;
  source: string;
  created_at: string | null;
  updated_at: string | null;
}

export interface PlatformContactUploadResult {
  inserted: number;
  updated: number;
  skipped: number;
}

export interface PlatformContactListResult {
  total: number;
  items: PlatformContactBookItem[];
}

export const platformApi = {
  authStatus: async (): Promise<PlatformAuthStatus> => {
    const { data } = await apiClient.get<PlatformAuthStatus>(
      `${PLATFORM_BASE}/auth/status`,
      { timeout: 8_000 },
    );
    return data;
  },
  authorization: async (refresh = false): Promise<PlatformAuthorizationDetail> => {
    const { data } = await apiClient.get<PlatformAuthorizationDetail>(
      `${PLATFORM_BASE}/auth/authorization`,
      { params: refresh ? { refresh: true } : undefined },
    );
    return data;
  },
  rebindCurrentDevice: async (): Promise<PlatformAuthorizationDetail> => {
    const { data } = await apiClient.post<PlatformAuthorizationDetail>(
      `${PLATFORM_BASE}/auth/rebind-current`,
    );
    return data;
  },
  membershipNotice: async (): Promise<PlatformMembershipNotice> => {
    const { data } = await apiClient.get<PlatformMembershipNotice>(
      `${PLATFORM_BASE}/auth/membership`,
    );
    return data;
  },
  authorizationNotice: async (): Promise<PlatformMembershipNotice> => {
    const { data } = await apiClient.get<PlatformMembershipNotice>(
      `${PLATFORM_BASE}/auth/authorization-notice`,
    );
    return data;
  },
  contactUpload: async (
    contacts: PlatformContactUploadItem[],
  ): Promise<PlatformContactUploadResult> => {
    const { data } = await apiClient.post<PlatformContactUploadResult>(
      `${PLATFORM_BASE}/auth/contacts`,
      { contacts },
    );
    return data;
  },
  contactList: async (limit = 500): Promise<PlatformContactListResult> => {
    const { data } = await apiClient.get<PlatformContactListResult>(
      `${PLATFORM_BASE}/auth/contacts`,
      { params: { limit } },
    );
    return data;
  },
  contactRemoveOne: async (contactId: number): Promise<void> => {
    await apiClient.delete(`${PLATFORM_BASE}/auth/contacts/${contactId}`);
  },
  contactRemoveAll: async (): Promise<void> => {
    await apiClient.delete(`${PLATFORM_BASE}/auth/contacts`);
  },
  bootstrap: async (
    username: string,
    password: string,
    displayName = '',
    email = '',
  ): Promise<PlatformUser> => {
    const { data } = await apiClient.post<PlatformUser>(`${PLATFORM_BASE}/auth/bootstrap`, {
      username,
      password,
      display_name: displayName,
      email,
    });
    return data;
  },
  login: async (username: string, password: string): Promise<PlatformUser> => {
    const { data } = await apiClient.post<PlatformUser>(`${PLATFORM_BASE}/auth/login`, {
      username,
      password,
    });
    return data;
  },
  register: async (
    username: string,
    password: string,
    displayName = '',
    email = '',
  ): Promise<PlatformUser> => {
    const { data } = await apiClient.post<PlatformUser>(`${PLATFORM_BASE}/auth/register`, {
      username,
      password,
      display_name: displayName,
      email,
    });
    return data;
  },
  activate: async (
    machineCode: string,
    registrationCode: string,
    username?: string,
    password?: string,
  ): Promise<PlatformUser> => {
    const { data } = await apiClient.post<PlatformUser>(`${PLATFORM_BASE}/auth/activate`, {
      machine_code: machineCode,
      registration_code: registrationCode,
      username: username || undefined,
      password: password || undefined,
    });
    return data;
  },
  startTrial: async (machineCode: string): Promise<PlatformUser> => {
    const { data } = await apiClient.post<PlatformUser>(`${PLATFORM_BASE}/auth/trial`, {
      machine_code: machineCode,
    });
    return data;
  },
  logout: async (): Promise<void> => {
    await apiClient.post(`${PLATFORM_BASE}/auth/logout`);
  },
  heartbeat: async (): Promise<void> => {
    await apiClient.post(`${PLATFORM_BASE}/auth/heartbeat`);
  },
  changePassword: async (
    currentPassword: string,
    newPassword: string,
  ): Promise<void> => {
    await apiClient.post(`${PLATFORM_BASE}/auth/change-password`, {
      current_password: currentPassword,
      new_password: newPassword,
    });
  },
  // ── 跨端同步：用户监控列表 ──────────────────────────────────────
  listUserWatchlist: async (): Promise<{
    items: PlatformUserWatchlistItem[];
    total: number;
    version: string;
  }> => {
    const { data } = await apiClient.get(`${PLATFORM_BASE}/watchlist`);
    return data as { items: PlatformUserWatchlistItem[]; total: number; version: string };
  },
  upsertUserWatchlist: async (payload: {
    symbol: string;
    market?: string | null;
    level?: 'watch' | 'special';
    buy_price?: number | null;
    n1_info?: string | null;
    n2_info?: string | null;
    note?: string | null;
    pinned?: boolean | null;
  }): Promise<PlatformUserWatchlistItem> => {
    const { data } = await apiClient.post(`${PLATFORM_BASE}/watchlist`, payload);
    return data as PlatformUserWatchlistItem;
  },
  patchUserWatchlist: async (
    symbol: string,
    payload: {
      level?: 'watch' | 'special' | null;
      market?: string | null;
      buy_price?: number | null;
      clear_buy_price?: boolean;
      n1_info?: string | null;
      n2_info?: string | null;
      note?: string | null;
      pinned?: boolean | null;
    },
  ): Promise<PlatformUserWatchlistItem> => {
    const { data } = await apiClient.patch(`${PLATFORM_BASE}/watchlist/${encodeURIComponent(symbol)}`, payload);
    return data as PlatformUserWatchlistItem;
  },
  removeUserWatchlist: async (symbol: string): Promise<{ deleted: number }> => {
    const { data } = await apiClient.delete(`${PLATFORM_BASE}/watchlist/${encodeURIComponent(symbol)}`);
    return data as { deleted: number };
  },

  // ── 跨端同步：版本聚合 ──────────────────────────────────────────
  syncVersions: async (): Promise<PlatformSyncVersions> => {
    const { data } = await apiClient.get(`${PLATFORM_BASE}/sync`);
    return data as PlatformSyncVersions;
  },

  // ── 跨端同步：用户活动记录 ──────────────────────────────────────
  listUserActivity: async (limit = 100, activityType?: string): Promise<{
    items: PlatformActivityItem[];
    total: number;
    version: string;
  }> => {
    const params: Record<string, unknown> = { limit };
    if (activityType) params.activity_type = activityType;
    const { data } = await apiClient.get(`${PLATFORM_BASE}/activity`, { params });
    return data as { items: PlatformActivityItem[]; total: number; version: string };
  },
  createUserActivity: async (payload: {
    activity_type: string;
    target?: string | null;
    title?: string | null;
    metadata?: Record<string, unknown> | null;
  }): Promise<PlatformActivityItem> => {
    const { data } = await apiClient.post(`${PLATFORM_BASE}/activity`, payload);
    return data as PlatformActivityItem;
  },
  batchCreateUserActivity: async (items: Array<{
    activity_type: string;
    target?: string | null;
    title?: string | null;
    metadata?: Record<string, unknown> | null;
  }>): Promise<{ created: number }> => {
    const { data } = await apiClient.post(`${PLATFORM_BASE}/activity/batch`, { items });
    return data as { created: number };
  },
  clearUserActivity: async (activityType?: string): Promise<{ deleted: number }> => {
    const params = activityType ? { activity_type: activityType } : undefined;
    const { data } = await apiClient.delete(`${PLATFORM_BASE}/activity`, { params });
    return data as { deleted: number };
  },

  // ── 跨端同步：用户收藏 ────────────────────────────────────────
  listUserFavorites: async (): Promise<{ items: PlatformFavoriteItem[]; version: string }> => {
    const { data } = await apiClient.get(`${PLATFORM_BASE}/favorites`);
    return data as { items: PlatformFavoriteItem[]; version: string };
  },
  upsertUserFavorite: async (payload: {
    symbol: string; name?: string | null; tags?: string | null; note?: string | null;
  }): Promise<PlatformFavoriteItem> => {
    const { data } = await apiClient.post(`${PLATFORM_BASE}/favorites`, payload);
    return data as PlatformFavoriteItem;
  },
  removeUserFavorite: async (symbol: string): Promise<{ deleted: boolean }> => {
    const { data } = await apiClient.delete(`${PLATFORM_BASE}/favorites/${encodeURIComponent(symbol)}`);
    return data as { deleted: boolean };
  },

};
