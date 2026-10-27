# -*- coding: utf-8 -*-
"""大盘天气 / 次日预报的**公共池**：全站共用一份快照。

为什么（2026-10-16 用户要求）
    天气与次日预报此前只活在 API 进程内存里（``/weather/current`` 10s、``/weather/forecast`` 300s）：
    每个用户第一次打开都要**自己触发一次计算**；点「刷新」还会先清掉进程内缓存（等于让全站重算
    一遍）；没人看的时候数据也不会更新。现改成一份**全站共用的快照**（落 SQLite，多进程与重启后
    仍在）：

      · 读：池内有新鲜快照就直接回 —— 所有用户看到的是同一份，谁都不用等计算；
      · 过期：单飞（同一 key 同一时刻只算一次）重算并**写回池子**；用户自己刷新也写回，别人立刻受益；
      · 后台：``start_weather_pool_scheduler()`` 定时刷新，没人看的时候也在更新。

口径
    · 快照带 ``data_ts``（这份数据算出来的时间）与 ``source``（写它的那一步：refresh / scheduler / user）；
    · 每次读都附 ``pool`` 元信息（``hit`` / ``age_seconds`` / ``data_ts`` / ``updated_at`` / ``source``），
      前端可以据此显示「公共池 · 60s 前更新」，排障也一眼看得出这次是吃池子还是现算；
    · 任何异常一律 fail-open：池不可用就按「没有池」处理（调用方自己算），绝不让天气接口因此挂掉。

环境变量
    ``WEATHER_POOL_ENABLED``           启用开关（默认 1；设 0 回到「每次都算」的旧行为）
    ``WEATHER_POOL_PATH``              池文件（默认 data/weather_pool.db）
    ``WEATHER_POOL_CURRENT_TTL``       当日天气快照新鲜期（秒，默认 60）
    ``WEATHER_POOL_FORECAST_TTL``      次日预报快照新鲜期（秒，默认 900）
    ``WEATHER_POOL_CURRENT_REFRESH``   后台刷新间隔·当日天气（秒，默认 60）
    ``WEATHER_POOL_FORECAST_REFRESH``  后台刷新间隔·次日预报（秒，默认 900）
    ``WEATHER_POOL_STALE_GRACE``       过期但仍在宽限期内 → 先回旧值、后台补新值（秒，默认 1800）
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

#: 池内快照的 key（写读两端都用常量，避免字符串拼错导致"永远读不到"）
KEY_CURRENT = "weather.current"
KEY_FORECAST = "weather.forecast"
DEFAULT_KEYS = (KEY_CURRENT, KEY_FORECAST)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS weather_snapshots (
    key          TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL,
    data_ts      TEXT,
    source       TEXT,
    updated_at   TEXT NOT NULL
);
"""

# 建表只在每个库文件上执行一次（此前 stock_pool 每请求跑 DDL 把 2 核机器打满 —— 2026-10-14 线上 504）
_schema_ready_paths: set = set()
_schema_lock = threading.Lock()

# 同 key 单飞：多个用户/多个线程同时发现过期时只算一次
_compute_locks: Dict[str, threading.Lock] = {}
_compute_locks_guard = threading.Lock()

# compute_and_store 的 observed 哨兵：区分「未传」与「传了 None（命空档）」
_OBSERVED_UNSET = object()


def _pool_path() -> Path:
    override = os.getenv("WEATHER_POOL_PATH")
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2] / "data" / "weather_pool.db"


def is_enabled() -> bool:
    raw = os.getenv("WEATHER_POOL_ENABLED")
    if raw is None or str(raw).strip() == "":
        return True
    return str(raw).strip().lower() not in ("0", "false", "no", "off")


def _int_env(name: str, default: int) -> int:
    try:
        return max(0, int(float(os.getenv(name, str(default)) or default)))
    except (TypeError, ValueError):
        return default


def current_ttl_seconds() -> int:
    return _int_env("WEATHER_POOL_CURRENT_TTL", 60)


def forecast_ttl_seconds() -> int:
    return _int_env("WEATHER_POOL_FORECAST_TTL", 900)


def stale_grace_seconds() -> int:
    return _int_env("WEATHER_POOL_STALE_GRACE", 1800)


def background_refresh_seconds() -> Dict[str, int]:
    return {
        KEY_CURRENT: _int_env("WEATHER_POOL_CURRENT_REFRESH", 60),
        KEY_FORECAST: _int_env("WEATHER_POOL_FORECAST_REFRESH", 900),
    }


def ttl_for(key: str) -> int:
    return forecast_ttl_seconds() if key == KEY_FORECAST else current_ttl_seconds()


def _connect() -> sqlite3.Connection:
    path = _pool_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    except sqlite3.Error:  # noqa: BLE001 - WAL 不可用不影响读写
        pass
    key = str(path)
    if key not in _schema_ready_paths:
        with _schema_lock:
            if key not in _schema_ready_paths:
                conn.executescript(_SCHEMA)
                _schema_ready_paths.add(key)
    return conn


def _age_seconds(stamp: Optional[str], *, now: Optional[float] = None) -> Optional[float]:
    text = str(stamp or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone().replace(tzinfo=None)
    return max(0.0, (now if now is not None else time.time()) - parsed.timestamp())


def read_snapshot(key: str) -> Optional[Dict[str, Any]]:
    """读池内快照：``{"payload", "data_ts", "updated_at", "source", "age_seconds"}``；没有/出错返回 None。"""
    if not is_enabled():
        return None
    try:
        conn = _connect()
        try:
            row = conn.execute(
                "SELECT payload_json, data_ts, source, updated_at FROM weather_snapshots WHERE key = ?",
                (key,),
            ).fetchone()
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 - 池不可用一律按"没有池"处理
        logger.warning("[weather-pool] 读取失败 %s: %s", key, exc)
        return None
    if not row:
        return None
    try:
        payload = json.loads(row[0]) if row[0] else None
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict) or not payload:
        return None
    return {
        "payload": payload,
        "data_ts": row[1],
        "source": row[2],
        "updated_at": row[3],
        "age_seconds": _age_seconds(row[1] or row[3]),
    }


def write_snapshot(key: str, payload: Dict[str, Any], *, source: str = "compute") -> bool:
    """把快照写进池子（全站共用）。写失败只记日志，返回 False。"""
    if not is_enabled() or not isinstance(payload, dict) or not payload:
        return False
    stamp = datetime.now().isoformat(timespec="seconds")
    try:
        conn = _connect()
        try:
            conn.execute(
                "INSERT INTO weather_snapshots (key, payload_json, data_ts, source, updated_at) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET payload_json=excluded.payload_json, "
                "data_ts=excluded.data_ts, source=excluded.source, updated_at=excluded.updated_at",
                (key, json.dumps(payload, ensure_ascii=False), stamp, source, stamp),
            )
            conn.commit()
        finally:
            conn.close()
        return True
    except Exception as exc:  # noqa: BLE001 - 写不进池子不影响本次返回
        logger.warning("[weather-pool] 写入失败 %s: %s", key, exc)
        return False


def invalidate(*keys: str) -> int:
    """删掉池内快照（下次读会重算）。不给 key 就清全部。返回删除条数。"""
    targets = tuple(keys) or DEFAULT_KEYS
    if not is_enabled():
        return 0
    try:
        conn = _connect()
        try:
            marks = ",".join("?" for _ in targets)
            cur = conn.execute(f"DELETE FROM weather_snapshots WHERE key IN ({marks})", targets)
            conn.commit()
            return int(cur.rowcount or 0)
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[weather-pool] 失效失败 %s: %s", targets, exc)
        return 0


def _lock_for(key: str) -> threading.Lock:
    with _compute_locks_guard:
        lock = _compute_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _compute_locks[key] = lock
        return lock


def compute_and_store(
    key: str,
    compute: Callable[[], Dict[str, Any]],
    *,
    source: str = "refresh",
    observed: Any = _OBSERVED_UNSET,
) -> Optional[Dict[str, Any]]:
    """单飞重算并写回池子；拿到锁后**先复查池子**（别的线程可能刚算完）。

    ``observed`` 传调用方决策时看到的快照（``None`` 表示当时命空档）：
    用它判断「等锁期间是否已有别人算完并写回」，而不是拿锁后再读一份
    （那份可能正是别人刚写的，会被误判成自己该算的数据）。不给则现场读。

    返回写进池子的快照；计算抛错时返回 None（由调用方决定怎么回退）。
    """
    if observed is _OBSERVED_UNSET:
        observed = read_snapshot(key)
    with _lock_for(key):
        existing = read_snapshot(key)
        # 等锁期间快照已变（新写入 / 从无到有）→ 直接复用，不重复算。
        if existing is not None and (
            observed is None
            or existing.get("updated_at") != observed.get("updated_at")
        ):
            return existing
        try:
            payload = compute()
        except Exception as exc:  # noqa: BLE001 - 计算失败交回调用方（可回退到旧快照）
            logger.warning("[weather-pool] 计算失败 %s: %s", key, exc)
            return None
        if not isinstance(payload, dict) or not payload:
            return None
        stamp = datetime.now().isoformat(timespec="seconds")
        if not write_snapshot(key, payload, source=source):
            # 池子被关掉或写不进去 → 至少把这次算出来的结果交回调用方（行为等同旧版）
            return {
                "payload": payload,
                "data_ts": stamp,
                "source": source,
                "updated_at": stamp,
                "age_seconds": 0.0,
            }
        return read_snapshot(key) or {
            "payload": payload,
            "data_ts": stamp,
            "source": source,
            "updated_at": stamp,
            "age_seconds": 0.0,
        }


def _meta(
    snap: Optional[Dict[str, Any]],
    *,
    hit: str,
    ttl: int,
    refreshed: bool = False,
) -> Dict[str, Any]:
    age = snap.get("age_seconds") if snap else None
    return {
        "hit": hit,
        "ttl_seconds": ttl,
        "age_seconds": round(age, 1) if isinstance(age, (int, float)) else None,
        "data_ts": snap.get("data_ts") if snap else None,
        "updated_at": snap.get("updated_at") if snap else None,
        "source": snap.get("source") if snap else None,
        "refreshed": refreshed,
    }


def _refresh_in_background(key: str, compute: Callable[[], Dict[str, Any]]) -> None:
    def _run() -> None:
        try:
            compute_and_store(key, compute, source="background")
        except Exception as exc:  # noqa: BLE001 - 后台刷新失败只记日志
            logger.warning("[weather-pool] 后台刷新失败 %s: %s", key, exc)

    threading.Thread(target=_run, name=f"weather-pool-{key}", daemon=True).start()


def refresh_snapshot(
    key: str,
    compute: Callable[[], Dict[str, Any]],
    *,
    source: str = "user",
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """强制重算并写回池子（用户点了「刷新」那条路径）。算不出来时退回旧快照。

    这是「有用户更新也存入」的落点：谁刷新，谁的结果就变成全站共用的那一份。
    """
    ttl = ttl_for(key)
    older = read_snapshot(key)
    refreshed = compute_and_store(key, compute, source=source)
    if refreshed is not None:
        return refreshed["payload"], _meta(refreshed, hit="refreshed", ttl=ttl, refreshed=True)
    if older is not None:
        return older["payload"], _meta(older, hit="stale_failed", ttl=ttl)
    raise RuntimeError(f"weather pool: refresh failed and no snapshot for {key}")


def get_snapshot(
    key: str,
    compute: Callable[[], Dict[str, Any]],
    *,
    ttl_seconds: Optional[int] = None,
    stale_grace: Optional[int] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """读公共池；过期就重算并写回。返回 ``(payload, pool_meta)``。

    三种命中：
      · ``fresh``：池内快照还新鲜 → 直接回（所有用户同一份，零计算）；
      · ``stale``：过期但还在宽限期内 → **先回旧值**（用户不用等），同时后台补新值；
      · ``refreshed``：没有旧值或旧值已超宽限 → 同步单飞重算并写回池子。
    池不可用（开关关掉 / 库坏了）时退化为"每次都算"，行为与旧版一致。
    """
    ttl = ttl_for(key) if ttl_seconds is None else max(0, int(ttl_seconds))
    grace = stale_grace_seconds() if stale_grace is None else max(0, int(stale_grace))

    snap = read_snapshot(key)
    age = snap.get("age_seconds") if snap else None
    if snap is not None and isinstance(age, (int, float)) and age <= ttl:
        return snap["payload"], _meta(snap, hit="fresh", ttl=ttl)
    if snap is not None and isinstance(age, (int, float)) and grace > 0 and age <= grace:
        _refresh_in_background(key, compute)
        return snap["payload"], _meta(snap, hit="stale", ttl=ttl)

    refreshed = compute_and_store(key, compute, source="refresh", observed=snap)
    if refreshed is not None:
        return refreshed["payload"], _meta(refreshed, hit="refreshed", ttl=ttl, refreshed=True)
    if snap is not None:
        # 算不出来（数据源挂了）→ 退回旧值，总比不返回好
        return snap["payload"], _meta(snap, hit="stale_failed", ttl=ttl)
    raise RuntimeError(f"weather pool: no snapshot and compute failed for {key}")


def start_weather_pool_scheduler(
    jobs: Optional[Dict[str, Callable[[], Dict[str, Any]]]] = None,
    *,
    tick_seconds: int = 15,
    stop_event: Optional[threading.Event] = None,
) -> Optional[threading.Thread]:
    """后台定时刷新公共池（没人看的时候也在更新）。

    ``jobs``：``{key: compute}``；不给就返回 None（不启动）。
    """
    if not is_enabled() or not jobs:
        return None
    intervals = background_refresh_seconds()
    stop = stop_event or threading.Event()

    def _loop() -> None:
        # 启动先等一个 tick：避免和进程刚起来那批任务抢资源
        stop.wait(tick_seconds)
        next_due = {key: 0.0 for key in jobs}
        while not stop.is_set():
            now = time.time()
            for key, compute in jobs.items():
                if now < next_due.get(key, 0.0):
                    continue
                interval = max(5, int(intervals.get(key, 60)))
                next_due[key] = now + interval
                try:
                    snap = read_snapshot(key)
                    age = snap.get("age_seconds") if snap else None
                    if snap is not None and isinstance(age, (int, float)) and age < interval * 0.8:
                        continue  # 池内已经足够新（例如刚有用户刷新过）→ 不用再算
                    compute_and_store(key, compute, source="scheduler")
                except Exception as exc:  # noqa: BLE001 - 后台循环必须活着
                    logger.warning("[weather-pool] 后台刷新异常 %s: %s", key, exc)
                    next_due[key] = time.time() + max(30, interval)
            stop.wait(tick_seconds)

    thread = threading.Thread(target=_loop, name="weather-pool-scheduler", daemon=True)
    thread.start()
    logger.info("[weather-pool] 后台刷新已启动：%s", {k: intervals.get(k) for k in jobs})
    return thread
