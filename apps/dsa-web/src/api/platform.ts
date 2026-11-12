import apiClient from './index';

export type PlatformRole = 'admin' | 'manager' | 'trader' | 'viewer';
export type PlatformMarket = 'cn' | 'hk' | 'us';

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

export interface PlatformInstrument {
  id: number;
  market: string;
  exchange: string;
  symbol: string;
  name: string;
  asset_class: string;
  currency: string;
  timezone: string;
  is_active: boolean;
  is_hot: boolean;
}

export interface PlatformStrategy {
  id: number;
  owner_id: number;
  name: string;
  description: string;
  market: string;
  symbol: string;
  instrument_id?: number | null;
  strategy_type: string;
  execution_mode: string;
  broker_id: string;
  status: string;
  initial_capital: number;
  current_version_id?: number | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface PlatformStrategyAccount {
  strategy_id: number;
  initial_capital: number;
  cash_available: number;
  cash_frozen: number;
  total_cash: number;
  updated_at?: string | null;
}

export interface PlatformStrategyPosition {
  id: number;
  strategy_id: number;
  instrument_id: number;
  market: string;
  symbol: string;
  name: string;
  broker_id: string;
  side: string;
  quantity: number;
  avg_entry_price: number;
  current_price: number;
  market_value: number;
  unrealized_pnl: number;
  realized_pnl: number;
  updated_at?: string | null;
}

export interface PlatformStrategyTrade {
  id: number;
  strategy_id: number;
  instrument_id: number;
  market: string;
  symbol: string;
  name: string;
  order_intent_id?: number | null;
  side: string;
  quantity: number;
  price: number;
  notional: number;
  fee: number;
  realized_pnl: number;
  broker_id: string;
  created_at?: string | null;
}

export interface PlatformEquityPoint {
  captured_at?: string | null;
  equity: number;
  realized_pnl: number;
  unrealized_pnl: number;
  initial_capital: number;
}

export interface PlatformEquityMetrics {
  initial_capital: number;
  current_equity: number;
  total_return: number;
  max_drawdown: number;
  total_pnl: number;
  point_count: number;
  started_at?: string | null;
  updated_at?: string | null;
}

export interface PlatformEquityCurve {
  items: PlatformEquityPoint[];
  metrics: PlatformEquityMetrics;
}

export interface PlatformInterventionItem {
  order_id: number;
  strategy_id?: number | null;
  market: string;
  symbol: string;
  name: string;
  side: string;
  order_type: string;
  quantity: number;
  quantity_filled: number;
  reference_price: number;
  avg_fill_price: number;
  status: string;
  realized_pnl: number;
  created_at?: string | null;
  filled_at?: string | null;
}

export interface PlatformSourceSummary {
  source: string;
  order_count: number;
  filled_count: number;
  filled_quantity: number;
  notional: number;
  realized_pnl: number;
  fee: number;
}

export interface PlatformInterventionReport {
  auto: PlatformSourceSummary;
  manual: PlatformSourceSummary;
  items: PlatformInterventionItem[];
}

export interface PlatformCashLedgerEntry {
  id: number;
  event_type: string;
  amount: number;
  cash_after: number;
  frozen_after: number;
  order_intent_id?: number | null;
  note: string;
  created_at?: string | null;
}

export interface PlatformOrder {
  id: number;
  user_id: number;
  strategy_id?: number | null;
  credential_id?: number | null;
  instrument_id: number;
  market: string;
  symbol: string;
  name: string;
  broker_id: string;
  source: 'manual' | 'strategy' | string;
  metadata: Record<string, unknown>;
  side: string;
  order_type: string;
  quantity: number;
  limit_price: number;
  reference_price: number;
  quantity_filled: number;
  avg_fill_price: number;
  fee: number;
  status: string;
  client_order_id: string;
  broker_order_id: string;
  error_message: string;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface PlatformBrokerCredential {
  id: number;
  name: string;
  broker_id: string;
  environment: string;
  key_hint: string;
  is_active: boolean;
  last_verified_at?: string | null;
  last_error: string;
}

export interface PlatformQuote {
  market: string;
  symbol: string;
  source: string;
  price?: number | null;
  open?: number | null;
  high?: number | null;
  low?: number | null;
  previous_close?: number | null;
  change?: number | null;
  change_percent?: number | null;
  volume?: number | null;
  amount?: number | null;
  currency: string;
  provider_timestamp?: string | null;
}

export interface PlatformKLineBar {
  timestamp_utc: number;
  trade_date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  amount?: number | null;
  source: string;
}

export interface PlatformKLineResponse {
  market: string;
  symbol: string;
  timeframe: string;
  bars: PlatformKLineBar[];
  total: number;
}

export interface PlatformBacktestRun {
  id: number;
  strategy_id: number;
  strategy_version_id?: number | null;
  instrument_id: number;
  timeframe: string;
  status: string;
  initial_capital: number;
  metrics: Record<string, unknown>;
  error_message: string;
  created_at?: string | null;
  finished_at?: string | null;
}

export interface PlatformBacktestTrade {
  id: number;
  strategy_id: number;
  strategy_version_id?: number | null;
  instrument_id: number;
  timestamp_utc: number;
  side: string;
  quantity: number;
  price: number;
  notional: number;
  fee: number;
  realized_pnl: number;
}

export interface PlatformBacktestEquityPoint {
  timestamp_utc: number;
  equity: number;
  cash: number;
  position_quantity: number;
  close: number;
}

export interface PlatformBacktestDetail extends PlatformBacktestRun {
  trades: PlatformBacktestTrade[];
  equity: PlatformBacktestEquityPoint[];
}

export interface PlatformBrokerSnapshot {
  id: number;
  credential_id: number;
  broker_id: string;
  account_id: string;
  currency: string;
  cash: number;
  equity: number;
  buying_power: number;
  captured_at?: string | null;
}

export interface PlatformBrokerPosition {
  id: number;
  credential_id: number;
  broker_id: string;
  account_id: string;
  instrument_id: number;
  market?: string;
  symbol?: string;
  name?: string;
  side: string;
  quantity: number;
  average_entry_price: number;
  market_price: number;
  unrealized_pnl: number;
  synced_at?: string | null;
}

export interface PlatformReconciliationItem {
  instrument_id: number;
  market?: string;
  symbol?: string;
  name?: string;
  broker_quantity: number;
  strategy_quantity: number;
  drift: number;
  status: string;
}

export interface PlatformReconciliation {
  credential_id: number;
  status: string;
  items: PlatformReconciliationItem[];
}

export interface PlatformRuntimeHealth {
  status: string;
  process_role: string;
  database_backend: string;
  workers: Array<{
    worker_id: string;
    role: string;
    status: string;
    heartbeat_at?: string | null;
    started_at?: string | null;
  }>;
}

export interface PlatformUserSettingItem {
  key: string;
  value: string;
  raw_value_exists: boolean;
  is_masked: boolean;
  is_sensitive: boolean;
  category: string;
}

export interface PlatformUserSettingsResponse {
  config_version: string;
  mask_token: string;
  items: PlatformUserSettingItem[];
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
  settings: async (): Promise<PlatformUserSettingsResponse> => {
    const { data } = await apiClient.get<PlatformUserSettingsResponse>(`${PLATFORM_BASE}/settings`);
    return data;
  },
  updateSettings: async (
    configVersion: string,
    items: Array<{ key: string; value: string }>,
  ): Promise<PlatformUserSettingsResponse> => {
    const { data } = await apiClient.put<PlatformUserSettingsResponse>(`${PLATFORM_BASE}/settings`, {
      config_version: configVersion,
      items,
    });
    return data;
  },
  users: async (): Promise<PlatformUser[]> => {
    const { data } = await apiClient.get<PlatformUser[]>(`${PLATFORM_BASE}/users`);
    return data;
  },
  createUser: async (payload: {
    username: string;
    password: string;
    role: PlatformRole;
    display_name?: string;
    email?: string;
  }): Promise<PlatformUser> => {
    const { data } = await apiClient.post<PlatformUser>(`${PLATFORM_BASE}/users`, payload);
    return data;
  },
  updateUser: async (userId: number, payload: Partial<Pick<PlatformUser, 'role' | 'status' | 'display_name' | 'email'>>): Promise<PlatformUser> => {
    const { data } = await apiClient.patch<PlatformUser>(`${PLATFORM_BASE}/users/${userId}`, payload);
    return data;
  },
  instruments: async (query = '', market = ''): Promise<PlatformInstrument[]> => {
    const { data } = await apiClient.get<{ items: PlatformInstrument[] }>(
      `${PLATFORM_BASE}/instruments/search`,
      { params: { q: query, market, limit: 50 } },
    );
    return data.items;
  },
  quote: async (market: PlatformMarket, symbol: string): Promise<PlatformQuote> => {
    const { data } = await apiClient.get<PlatformQuote>(`${PLATFORM_BASE}/market-data/quote`, {
      params: { market, symbol },
    });
    return data;
  },
  kline: async (
    market: PlatformMarket,
    symbol: string,
    timeframe = '1D',
    limit = 500,
  ): Promise<PlatformKLineResponse> => {
    const { data } = await apiClient.get<PlatformKLineResponse>(
      `${PLATFORM_BASE}/market-data/kline`,
      { params: { market, symbol, timeframe, limit } },
    );
    return data;
  },
  strategies: async (): Promise<PlatformStrategy[]> => {
    const { data } = await apiClient.get<PlatformStrategy[]>(`${PLATFORM_BASE}/strategies`);
    return data;
  },
  strategyAccount: async (strategyId: number): Promise<PlatformStrategyAccount> => {
    const { data } = await apiClient.get<PlatformStrategyAccount>(
      `${PLATFORM_BASE}/strategies/${strategyId}/account`,
    );
    return data;
  },
  strategyCashLedger: async (
    strategyId: number,
    limit = 20,
  ): Promise<PlatformCashLedgerEntry[]> => {
    const { data } = await apiClient.get<PlatformCashLedgerEntry[]>(
      `${PLATFORM_BASE}/strategies/${strategyId}/cash-ledger`,
      { params: { limit } },
    );
    return data;
  },
  strategyPositions: async (strategyId: number): Promise<PlatformStrategyPosition[]> => {
    const { data } = await apiClient.get<PlatformStrategyPosition[]>(
      `${PLATFORM_BASE}/strategies/${strategyId}/positions`,
    );
    return data;
  },
  strategyTrades: async (
    strategyId: number,
    limit = 50,
  ): Promise<PlatformStrategyTrade[]> => {
    const { data } = await apiClient.get<PlatformStrategyTrade[]>(
      `${PLATFORM_BASE}/strategies/${strategyId}/trades`,
      { params: { limit } },
    );
    return data;
  },
  strategyEquity: async (strategyId: number, limit = 500): Promise<PlatformEquityCurve> => {
    const { data } = await apiClient.get<PlatformEquityCurve>(
      `${PLATFORM_BASE}/strategies/${strategyId}/equity`,
      { params: { limit } },
    );
    return data;
  },
  strategyInterventions: async (
    strategyId: number,
    limit = 50,
  ): Promise<PlatformInterventionReport> => {
    const { data } = await apiClient.get<PlatformInterventionReport>(
      `${PLATFORM_BASE}/strategies/${strategyId}/interventions`,
      { params: { limit } },
    );
    return data;
  },
  createStrategy: async (payload: {
    name: string;
    market: PlatformMarket;
    symbol: string;
    execution_mode: 'paper' | 'live';
    broker_id: 'paper' | 'alpaca' | 'ibkr';
    initial_capital: number;
  }): Promise<PlatformStrategy> => {
    const { data } = await apiClient.post<PlatformStrategy>(`${PLATFORM_BASE}/strategies`, payload);
    return data;
  },
  createStrategyVersion: async (
    strategyId: number,
    code: string,
    parameters: Record<string, unknown> = {},
  ): Promise<void> => {
    await apiClient.post(`${PLATFORM_BASE}/strategies/${strategyId}/versions`, {
      code,
      parameters,
      parameter_schema: {},
    });
  },
  strategyCommand: async (
    strategyId: number,
    commandType: 'start' | 'stop' | 'restart' | 'reconcile',
  ): Promise<void> => {
    await apiClient.post(`${PLATFORM_BASE}/strategies/${strategyId}/commands`, {
      command_type: commandType,
      idempotency_key: `${commandType}-${strategyId}-${Date.now()}`,
      payload: {},
    });
  },
  backtests: async (strategyId?: number): Promise<PlatformBacktestRun[]> => {
    const { data } = await apiClient.get<{ items: PlatformBacktestRun[] }>(`${PLATFORM_BASE}/backtests`, {
      params: strategyId ? { strategy_id: strategyId } : undefined,
    });
    return data.items;
  },
  backtestDetail: async (runId: number): Promise<PlatformBacktestDetail> => {
    const { data } = await apiClient.get<PlatformBacktestDetail>(`${PLATFORM_BASE}/backtests/${runId}`);
    return data;
  },
  runBacktest: async (
    strategyId: number,
    initialCapital = 100000,
    limit = 500,
  ): Promise<PlatformBacktestRun> => {
    const { data } = await apiClient.post<PlatformBacktestRun>(`${PLATFORM_BASE}/backtests`, {
      strategy_id: strategyId,
      timeframe: '1D',
      limit,
      initial_capital: initialCapital,
      fee_rate: 0.0005,
      slippage_rate: 0.0005,
      timeout_seconds: 5,
    });
    return data;
  },
  orders: async (strategyId?: number): Promise<PlatformOrder[]> => {
    const { data } = await apiClient.get<{ items: PlatformOrder[] }>(`${PLATFORM_BASE}/orders`, {
      params: strategyId ? { strategy_id: strategyId } : undefined,
    });
    return data.items;
  },
  createOrder: async (payload: {
    market: PlatformMarket;
    symbol: string;
    side: 'buy' | 'sell';
    quantity: number;
    strategy_id?: number;
    credential_id?: number;
    broker_id: 'paper' | 'alpaca' | 'ibkr';
    order_type: 'market' | 'limit';
    limit_price?: number;
    reference_price: number;
  }): Promise<PlatformOrder> => {
    const { data } = await apiClient.post<PlatformOrder>(`${PLATFORM_BASE}/orders`, {
      ...payload,
      idempotency_key: `web-order-${Date.now()}-${Math.random().toString(16).slice(2)}`,
      metadata: {},
    });
    return data;
  },
  cancelOrder: async (orderId: number): Promise<void> => {
    await apiClient.post(`${PLATFORM_BASE}/orders/${orderId}/cancel`);
  },
  credentials: async (): Promise<PlatformBrokerCredential[]> => {
    const { data } = await apiClient.get<{ items: PlatformBrokerCredential[] }>(
      `${PLATFORM_BASE}/broker-credentials`,
    );
    return data.items;
  },
  createCredential: async (payload: {
    name: string;
    broker_id: 'alpaca' | 'ibkr';
    environment: 'paper' | 'live';
    config: Record<string, unknown>;
  }): Promise<PlatformBrokerCredential> => {
    const { data } = await apiClient.post<PlatformBrokerCredential>(
      `${PLATFORM_BASE}/broker-credentials`,
      payload,
    );
    return data;
  },
  deleteCredential: async (credentialId: number): Promise<void> => {
    await apiClient.delete(`${PLATFORM_BASE}/broker-credentials/${credentialId}`);
  },
  syncBroker: async (credentialId: number): Promise<{
    snapshot: PlatformBrokerSnapshot;
    positions: PlatformBrokerPosition[];
  }> => {
    const { data } = await apiClient.post(`${PLATFORM_BASE}/brokers/${credentialId}/sync`);
    return data;
  },
  brokerSnapshot: async (credentialId: number): Promise<PlatformBrokerSnapshot | null> => {
    const { data } = await apiClient.get<PlatformBrokerSnapshot | null>(
      `${PLATFORM_BASE}/brokers/${credentialId}/snapshot`,
    );
    return data;
  },
  brokerPositions: async (credentialId: number): Promise<PlatformBrokerPosition[]> => {
    const { data } = await apiClient.get<{ items: PlatformBrokerPosition[] }>(
      `${PLATFORM_BASE}/brokers/${credentialId}/positions`,
    );
    return data.items;
  },
  brokerReconciliation: async (credentialId: number): Promise<PlatformReconciliation> => {
    const { data } = await apiClient.get<PlatformReconciliation>(
      `${PLATFORM_BASE}/brokers/${credentialId}/reconciliation`,
    );
    return data;
  },
  runtimeHealth: async (): Promise<PlatformRuntimeHealth> => {
    const { data } = await apiClient.get<PlatformRuntimeHealth>(`${PLATFORM_BASE}/runtime/health`);
    return data;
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
