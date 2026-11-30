import type React from 'react';
import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Armchair,
  Building2,
  CalendarDays,
  Check,
  DoorOpen,
  RefreshCw,
  Sofa,
  Trash2,
} from 'lucide-react';

import { sanctumSeatsApi, type Reservation, type ReservationStatus, type Seat, type SeatZone } from '../../api/sanctum';
import {
  Badge,
  Button,
  EmptyState,
  Modal,
  PageHeader,
  SectionCard,
  Tag,
} from '../../components/common';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { cn } from '../../utils/cn';
import { uiText } from '../../i18n/translate';

// --------------------------------------------------------------------------- #
// 静态配置                                                                      #
// --------------------------------------------------------------------------- #

const ZONE_META: Record<SeatZone, { label: string; desc: string; icon: React.ReactNode; rateHint: string; accent: string }> = {
  zen: {
    label: '禅静区',
    desc: '最高安静等级 · 单人独立舱',
    icon: <Armchair className="h-4 w-4" aria-hidden="true" />,
    rateHint: '¥20/h',
    accent: 'text-primary',
  },
  study: {
    label: '自习区',
    desc: '咖啡厅式低噪安静',
    icon: <Sofa className="h-4 w-4" aria-hidden="true" />,
    rateHint: '¥12/h',
    accent: 'text-amber-500',
  },
  booth: {
    label: '研讨舱',
    desc: '可预约独立讨论 · 含白板投屏',
    icon: <Building2 className="h-4 w-4" aria-hidden="true" />,
    rateHint: '¥30-50/h',
    accent: 'text-emerald-500',
  },
  lounge: {
    label: '缓冲服务区',
    desc: '自助水吧 · 免费临时休息',
    icon: <DoorOpen className="h-4 w-4" aria-hidden="true" />,
    rateHint: '免费',
    accent: 'text-muted-text',
  },
};

const STATUS_META: Record<ReservationStatus, { label: string; color: string }> = {
  pending:   { label: '待确认',  color: 'default' },
  confirmed: { label: '已预约',  color: 'blue' },
  checked_in:{ label: '已签到',  color: 'green' },
  completed: { label: '已完成',  color: 'gray' },
  cancelled: { label: '已取消',  color: 'red' },
};

const ZONE_FILTER_OPTIONS = [
  { value: '', label: '全部区域' },
  { value: 'zen', label: '禅静区' },
  { value: 'study', label: '自习区' },
  { value: 'booth', label: '研讨舱' },
  { value: 'lounge', label: '缓冲服务区' },
] as const;

// --------------------------------------------------------------------------- #
// 工具函数                                                                      #
// --------------------------------------------------------------------------- #

function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return new Intl.DateTimeFormat('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(d);
}

function formatMoney(amount: number | null | undefined): string {
  if (amount == null) return '—';
  return `¥${amount.toFixed(2)}`;
}

/** 生成 "YYYY-MM-DDTHH:mm" 格式的时间字符串（给 input[type=datetime-local] 用）。 */
function toInputDateTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const pad = (n: number) => n.toString().padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

// --------------------------------------------------------------------------- #
// 子组件：座位卡片                                                              #
// --------------------------------------------------------------------------- #

interface SeatCardProps {
  seat: Seat;
  disabled?: boolean;
  onReserve: (seat: Seat) => void;
}

const SeatCard: React.FC<SeatCardProps> = ({ seat, disabled = false, onReserve }) => {
  const meta = ZONE_META[seat.zone];
  const rateFree = seat.hourly_rate <= 0;

  return (
    <div
      className={cn(
        'group relative flex flex-col gap-2.5 rounded-2xl border p-3.5 transition-all',
        seat.status === 'active'
          ? 'border-border/60 bg-card/60 hover:border-primary/40 hover:shadow-md'
          : 'border-dashed border-border/40 bg-muted/30 opacity-60',
      )}
    >
      <div className="flex items-center justify-between">
        <div className={cn('flex items-center gap-1.5 text-xs font-semibold', meta.accent)}>
          {meta.icon}
          <span className="uppercase tracking-wide">{seat.seat_code}</span>
        </div>
        <Badge variant={seat.status === 'active' ? 'default' : 'secondary'} className="text-[10px]">
          {seat.status === 'active' ? uiText('auto.components.2256') : uiText('auto.components.1579')}
        </Badge>
      </div>

      <div className="text-xs leading-snug text-muted-text">
        <div>{meta.label} · {seat.capacity}{uiText('auto.pages.768')}</div>
        {seat.description ? <div className="mt-0.5 line-clamp-2">{seat.description}</div> : null}
      </div>

      <div className="mt-auto flex items-center justify-between">
        <span className="text-[11px] text-muted-text">
          {rateFree ? uiText('auto.pages.769') : `¥${seat.hourly_rate.toFixed(2)}/h`}
        </span>
        <Button
          variant="primary"
          size="xs"
          disabled={disabled || seat.status !== 'active'}
          onClick={() => onReserve(seat)}
        >
          <CalendarDays className="mr-1 h-3 w-3" aria-hidden="true" />
          {uiText('auto.pages.770')}
        </Button>
      </div>
    </div>
  );
};

// --------------------------------------------------------------------------- #
// 子组件：我的预约条目                                                          #
// --------------------------------------------------------------------------- #

interface ReservationItemProps {
  reservation: Reservation;
  onCancel: (id: number) => void;
  onCheckIn: (id: number) => void;
  onCheckOut: (id: number) => void;
}

const ReservationItem: React.FC<ReservationItemProps> = ({ reservation, onCancel, onCheckIn, onCheckOut }) => {
  const meta = STATUS_META[reservation.status];
  const canCancel = reservation.status === 'pending' || reservation.status === 'confirmed';
  const canCheckIn = reservation.status === 'confirmed';
  const canCheckOut = reservation.status === 'checked_in';

  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border border-border/50 bg-background/40 px-3 py-2.5 text-xs">
      <div className="font-mono font-semibold text-foreground">{reservation.seat_code}</div>
      <div className="text-muted-text">
        {formatDateTime(reservation.start_time)} → {formatDateTime(reservation.end_time)}
      </div>
      <div className="text-muted-text">{formatMoney(reservation.amount)}</div>
      <Tag color={meta.color}>{meta.label}</Tag>
      {reservation.notes ? (
        <div className="max-w-[220px] truncate text-muted-text">{uiText('auto.pages.771')} {reservation.notes}</div>
      ) : null}
      <div className="ml-auto flex items-center gap-1.5">
        {canCheckIn ? (
          <Button variant="success" size="xs" onClick={() => onCheckIn(reservation.id)}>
            <DoorOpen className="mr-1 h-3 w-3" aria-hidden="true" />
            {uiText('auto.pages.772')}
          </Button>
        ) : null}
        {canCheckOut ? (
          <Button variant="primary" size="xs" onClick={() => onCheckOut(reservation.id)}>
            <Check className="mr-1 h-3 w-3" aria-hidden="true" />
            {uiText('auto.pages.773')}
          </Button>
        ) : null}
        {canCancel ? (
          <Button variant="danger" size="xs" onClick={() => onCancel(reservation.id)}>
            <Trash2 className="mr-1 h-3 w-3" aria-hidden="true" />
            {uiText('auto.components.295')}
          </Button>
        ) : null}
      </div>
    </div>
  );
};

// --------------------------------------------------------------------------- #
// 主页面                                                                      #
// --------------------------------------------------------------------------- #

export const SanctumSeatsPage: React.FC = () => {
  // 禅静室页面文案暂硬编码（中文禅静氛围，不需要 i18n 切换）
  // 未来扩展到英文 UI 时把文案抽到 uiText.ts 即可。
  void useUiLanguage;

  const [seats, setSeats] = useState<Seat[]>([]);
  const [reservations, setReservations] = useState<Reservation[]>([]);
  const [loadingSeats, setLoadingSeats] = useState(true);
  const [loadingReservations, setLoadingReservations] = useState(true);
  const [error, setError] = useState('');
  const [activeZone, setActiveZone] = useState<SeatZone | null>(null);

  // 预约弹窗
  const [reservingSeat, setReservingSeat] = useState<Seat | null>(null);
  const [draftStart, setDraftStart] = useState('');
  const [draftEnd, setDraftEnd] = useState('');
  const [draftNotes, setDraftNotes] = useState('');
  const [reserving, setReserving] = useState(false);
  const [reservationError, setReservationError] = useState('');

  // 取消确认弹窗
  const [pendingCancel, setPendingCancel] = useState<Reservation | null>(null);
  const [cancelling, setCancelling] = useState(false);

  const filteredSeats = useMemo(
    () => (activeZone ? seats.filter((s) => s.zone === activeZone) : seats),
    [seats, activeZone],
  );

  /** 禅静区优先排序（开盘时段最紧张），其它按 zone 固定顺序。 */
  const sortedSeats = useMemo(() => {
    const order: SeatZone[] = ['zen', 'study', 'booth', 'lounge'];
    return [...filteredSeats].sort(
      (a, b) => order.indexOf(a.zone) - order.indexOf(b.zone) || a.seat_code.localeCompare(b.seat_code),
    );
  }, [filteredSeats]);

  const zoneCounts = useMemo(() => {
    const counts: Record<SeatZone, number> = { zen: 0, study: 0, booth: 0, lounge: 0 };
    for (const s of seats) counts[s.zone] += 1;
    return counts;
  }, [seats]);

  // --------------------------------------------------------------- #
  // 数据加载                                                          #
  // --------------------------------------------------------------- #

  const reloadAll = useCallback(async () => {
    setError('');
    try {
      setLoadingSeats(true);
      setLoadingReservations(true);
      const [seatList, resList] = await Promise.all([
        sanctumSeatsApi.listSeats(),
        sanctumSeatsApi.listMyReservations({ limit: 50 }),
      ]);
      setSeats(seatList);
      setReservations(resList);
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      // 503 = SANCTUM_ENABLED 未开启；401/403 = 未登录
      if (msg.includes('503') || msg.includes('sanctum')) {
        setError('静研堂功能暂未开放（SANCTUM_ENABLED=false）');
      } else {
        setError('加载失败，请稍后重试');
      }
    } finally {
      setLoadingSeats(false);
      setLoadingReservations(false);
    }
  }, []);

  useEffect(() => {
    void reloadAll();
  }, [reloadAll]);

  // --------------------------------------------------------------- #
  // 预约流程                                                          #
  // --------------------------------------------------------------- #

  const openReserveModal = useCallback((seat: Seat) => {
    setReservingSeat(seat);
    const now = new Date();
    // 默认时段：当前整点 + 2 小时（最小 30 分钟）
    const start = new Date(now);
    start.setMinutes(0, 0, 0);
    const end = new Date(start.getTime() + 2 * 60 * 60 * 1000);
    setDraftStart(toInputDateTime(start.toISOString()));
    setDraftEnd(toInputDateTime(end.toISOString()));
    setDraftNotes('');
    setReservationError('');
  }, []);

  const closeReserveModal = useCallback(() => {
    setReservingSeat(null);
    setReservationError('');
    setReserving(false);
  }, []);

  const submitReservation = useCallback(async () => {
    if (!reservingSeat) return;
    if (!draftStart || !draftEnd) {
      setReservationError('请选择开始和结束时间');
      return;
    }
    const start = new Date(draftStart);
    const end = new Date(draftEnd);
    if (end.getTime() - start.getTime() < 30 * 60 * 1000) {
      setReservationError('最短预约 30 分钟');
      return;
    }
    if (end.getTime() <= start.getTime()) {
      setReservationError('结束时间必须晚于开始时间');
      return;
    }

    setReserving(true);
    setReservationError('');
    try {
      const created = await sanctumSeatsApi.createReservation({
        seat_code: reservingSeat.seat_code,
        start_time: start.toISOString(),
        end_time: end.toISOString(),
        notes: draftNotes.trim() || undefined,
      });
      setReservations((prev) => [created, ...prev]);
      closeReserveModal();
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setReservationError(msg.includes('409') ? '该时段已被占用，请重新选择' : msg);
    } finally {
      setReserving(false);
    }
  }, [reservingSeat, draftStart, draftEnd, draftNotes, closeReserveModal]);

  // --------------------------------------------------------------- #
  // 预约状态操作                                                      #
  // --------------------------------------------------------------- #

  const handleCheckIn = useCallback(async (id: number) => {
    const updated = await sanctumSeatsApi.checkIn(id);
    setReservations((prev) => prev.map((r) => (r.id === id ? updated : r)));
  }, []);

  const handleCheckOut = useCallback(async (id: number) => {
    const updated = await sanctumSeatsApi.checkOut(id);
    setReservations((prev) => prev.map((r) => (r.id === id ? updated : r)));
  }, []);

  const confirmCancel = useCallback(async () => {
    const target = pendingCancel;
    setPendingCancel(null);
    if (!target) return;
    setCancelling(true);
    try {
      const updated = await sanctumSeatsApi.cancelReservation(target.id);
      setReservations((prev) => prev.map((r) => (r.id === target.id ? updated : r)));
    } catch {
      // 静默失败，用户可以手动刷新
    } finally {
      setCancelling(false);
    }
  }, [pendingCancel]);

  // --------------------------------------------------------------- #
  // 渲染                                                              #
  // --------------------------------------------------------------- #

  return (
    <>
      <PageHeader
        title={uiText('auto.pages.774')}
        description={uiText('auto.pages.775')}
        actions={
          <Button variant="secondary" size="sm" onClick={() => void reloadAll()} disabled={loadingSeats}>
            <RefreshCw className={cn('mr-1.5 h-4 w-4', loadingSeats && 'animate-spin')} aria-hidden="true" />
            刷新
          </Button>
        }
      />

      {/* 503 错误提示（SANCTUM_ENABLED=false 时） */}
      {error ? (
        <div className="mt-4 rounded-xl border border-amber-500/30 bg-amber-500/5 px-4 py-3 text-sm text-amber-700">
          {error}
        </div>
      ) : null}

      {/* Zone 筛选 Tabs */}
      <div className="mt-4 flex flex-wrap items-center gap-2">
        {ZONE_FILTER_OPTIONS.map((opt) => {
          const zone = (opt.value || null) as SeatZone | null;
          const count = zone ? zoneCounts[zone] : seats.length;
          const active = activeZone === zone;
          return (
            <button
              key={opt.value || 'all'}
              type="button"
              onClick={() => setActiveZone(zone)}
              className={cn(
                'rounded-full border px-3.5 py-1.5 text-xs font-medium transition-colors',
                active
                  ? 'border-primary/60 bg-primary/15 text-primary'
                  : 'border-border/60 bg-card/40 text-muted-text hover:border-primary/30 hover:text-foreground',
              )}
            >
              {opt.label}
              <span className="ml-1.5 opacity-60">({count})</span>
            </button>
          );
        })}
      </div>

      {/* 座位网格 */}
      <SectionCard title={uiText('auto.pages.776')} className="mt-3">
        {loadingSeats ? (
          <div className="py-12 text-center text-xs text-muted-text">{uiText('auto.components.333')}</div>
        ) : sortedSeats.length > 0 ? (
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
            {sortedSeats.map((seat) => (
              <SeatCard key={seat.id} seat={seat} onReserve={openReserveModal} />
            ))}
          </div>
        ) : (
          <EmptyState
            icon={<Armchair className="h-8 w-8" aria-hidden="true" />}
            title={activeZone ? `${ZONE_META[activeZone].label} 暂无可用座位` : uiText('auto.pages.777')}
            description={uiText('auto.pages.778')}
          />
        )}
      </SectionCard>

      {/* 我的预约 */}
      <SectionCard title={uiText('auto.pages.779')} className="mt-4">
        {loadingReservations ? (
          <div className="py-6 text-center text-xs text-muted-text">{uiText('auto.components.333')}</div>
        ) : reservations.length > 0 ? (
          <div className="flex flex-col gap-2">
            {reservations.map((r) => (
              <ReservationItem
                key={r.id}
                reservation={r}
                onCancel={setPendingCancel}
                onCheckIn={handleCheckIn}
                onCheckOut={handleCheckOut}
              />
            ))}
          </div>
        ) : (
          <EmptyState
            icon={<CalendarDays className="h-6 w-6" aria-hidden="true" />}
            title={uiText('auto.pages.780')}
            description={uiText('auto.pages.781')}
          />
        )}
      </SectionCard>

      {/* 预约弹窗 */}
      <Modal
        open={reservingSeat !== null}
        title={reservingSeat ? `预约 ${reservingSeat.seat_code} · ${ZONE_META[reservingSeat.zone].label}` : uiText('auto.pages.770')}
        width={460}
        onOk={submitReservation}
        onCancel={closeReserveModal}
        confirmLoading={reserving}
        okText="确认预约"
        cancelText={uiText('auto.components.295')}
      >
        {reservingSeat ? (
          <div className="space-y-3 py-1">
            <div className="rounded-lg bg-muted/40 px-3 py-2 text-xs text-muted-text">
              {reservingSeat.description || ZONE_META[reservingSeat.zone].desc}
              <span className="ml-2 text-primary">
                {reservingSeat.hourly_rate > 0 ? `¥${reservingSeat.hourly_rate.toFixed(2)}/h` : uiText('auto.pages.769')}
              </span>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block text-xs">
                <span className="mb-1 block font-medium text-muted-text">{uiText('auto.pages.782')}</span>
                <input
                  type="datetime-local"
                  value={draftStart}
                  onChange={(e) => setDraftStart(e.target.value)}
                  className="w-full rounded-lg border border-border/60 bg-background px-3 py-2 text-sm text-foreground focus:border-primary/50 focus:outline-none"
                />
              </label>
              <label className="block text-xs">
                <span className="mb-1 block font-medium text-muted-text">{uiText('auto.pages.783')}</span>
                <input
                  type="datetime-local"
                  value={draftEnd}
                  onChange={(e) => setDraftEnd(e.target.value)}
                  className="w-full rounded-lg border border-border/60 bg-background px-3 py-2 text-sm text-foreground focus:border-primary/50 focus:outline-none"
                />
              </label>
            </div>

            <label className="block text-xs">
              <span className="mb-1 block font-medium text-muted-text">{uiText('auto.components.1683')}</span>
              <input
                type="text"
                value={draftNotes}
                onChange={(e) => setDraftNotes(e.target.value)}
                placeholder={uiText('auto.pages.784')}
                maxLength={120}
                className="w-full rounded-lg border border-border/60 bg-background px-3 py-2 text-sm text-foreground placeholder:text-muted-text focus:border-primary/50 focus:outline-none"
              />
            </label>

            {reservationError ? (
              <div className="rounded-lg border border-red-500/30 bg-red-500/5 px-3 py-2 text-xs text-red-600">
                {reservationError}
              </div>
            ) : null}

            <p className="pt-1 text-[11px] leading-relaxed text-muted-text">
              {uiText('auto.pages.785')}{ZONE_META.zen.label}{uiText('auto.pages.786')}{ZONE_META.booth.label}{uiText('auto.pages.787')}
            </p>
          </div>
        ) : null}
      </Modal>

      {/* 取消确认弹窗 */}
      <Modal
        open={pendingCancel !== null}
        title={uiText('auto.pages.788')}
        width={380}
        onOk={confirmCancel}
        onCancel={() => setPendingCancel(null)}
        confirmLoading={cancelling}
        okText="确认取消"
        cancelText={uiText('auto.pages.789')}
      >
        {pendingCancel ? (
          <p className="py-2 text-sm text-muted-text">
            {uiText('auto.pages.790')} <span className="font-mono text-foreground">{pendingCancel.seat_code}</span> {uiText('auto.pages.791')}
            <br />
            {formatDateTime(pendingCancel.start_time)} → {formatDateTime(pendingCancel.end_time)}
          </p>
        ) : null}
      </Modal>
    </>
  );
};

export default SanctumSeatsPage;
