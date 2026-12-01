# -*- coding: utf-8 -*-
"""
===================================
新股自动识别与提醒服务 (New Stock Service)
===================================

职责：
1. 从交易所名录（akshare SH/SZ/BJ）与日线仓库发现近期上市候选，
   并以交易所名录上市日 + 仓库首根 K 线 + baostock 上市日做多源校验
2. 维护新股台账（上市日、首个交易日、转常规日、5 天期窗口状态）
3. 检测并写入窗口提醒（T-1 / 最后一日 / 转正），按唯一键去重
4. 提供人工复核（确认/驳回/纠正上市日）与准确率统计
5. 交易日收盘后后台调度刷新与提醒

降级策略：akshare 不可用 / 仓库不可用 / baostock 无网或超时 / 本地索引缺失都不抛异常，
只把对应证据源标记为 ok=False。

校验语义：交易所名录是权威源，单独命中即 verified=True 且 verifiedBy="exchange"；
存在第二个日期源且与之相差 ≤1 自然日时 verifiedBy="multi_source"；分歧 >1 自然日则
conflict=True 并转人工复核。baostock 仅在候选缺少名录上市日时才逐票调用，登录失败 /
黑名单 / 连续异常会触发进程级熔断（默认 6 小时冷却）。
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import date, datetime, timedelta
from datetime import time as dtime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from data_provider.base import is_bse_code
from src.core.trading_calendar import (
    count_trading_days,
    get_effective_trading_date,
    get_market_now,
    is_market_open,
    nth_trading_day,
)
from src.data.stock_index_loader import get_index_stock_name, get_stock_name_index_map
from src.repositories.new_stock_repo import NewStockRepository
from src.utils.duckdb_read import open_duckdb_readonly

logger = logging.getLogger(__name__)

# 交易所名录接口偶发 ConnectionReset（实测深圳名录概率性失败），
# 单次失败会导致整批新股漏采，因此做有限次退避重试
EXCHANGE_LISTING_RETRY_ATTEMPTS = 3
EXCHANGE_LISTING_RETRY_BASE_DELAY = 1.5

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_WAREHOUSE_PATH = ROOT / "data" / "warehouse.duckdb"
DEFAULT_WINDOW_TRADING_DAYS = 5
DEFAULT_LOOKBACK_DAYS = 90
SCHEDULER_READY_TIME = dtime(15, 5)
BAOSTOCK_TIMEOUT_SECONDS = 8.0
DEFAULT_BAOSTOCK_COOLDOWN_SECONDS = 6 * 60 * 60

SOURCE_LABELS = {
    "exchange_listing": "交易所名录",
    "warehouse_first_bar": "日线仓库首日",
    "baostock_ipo": "baostock 上市日",
    "stock_index": "本地股票索引",
}

_NOTICE_SEVERITY = {
    "window_t_minus_1": "warning",
    "window_last_day": "warning",
    "promoted": "info",
}

# 同一交易日在同一进程内只刷新一次（跨进程由人工/定时触发频率兜底）
_REFRESHED_TRADING_DATES: set = set()

# baostock 进程级熔断时刻（time.monotonic 基准）。登录失败（含黑名单账号）或连续异常后
# 置为「现在 + 冷却窗口」；在此之前所有调用直接返回 ok=False 且不发起任何网络请求。
_BAOSTOCK_DISABLED_UNTIL: Optional[float] = None


class NewStockServiceError(Exception):
    """新股服务基础异常"""


class NewStockNotFoundError(NewStockServiceError):
    """新股记录不存在"""


class NewStockValidationError(NewStockServiceError):
    """新股请求参数非法"""


def _warehouse_path() -> Path:
    """解析日线仓库路径，可用 NEW_STOCK_WAREHOUSE_PATH 覆盖。"""
    raw = os.getenv("NEW_STOCK_WAREHOUSE_PATH", "")
    if raw:
        path = Path(raw)
        return path if path.is_absolute() else ROOT / path
    return DEFAULT_WAREHOUSE_PATH


def get_window_trading_days() -> int:
    """5 天期窗口长度，可用 DSA_NEW_STOCK_WINDOW_DAYS 覆盖。"""
    raw = os.getenv("DSA_NEW_STOCK_WINDOW_DAYS", "")
    try:
        value = int(str(raw).strip()) if str(raw).strip() else DEFAULT_WINDOW_TRADING_DAYS
    except (TypeError, ValueError):
        value = DEFAULT_WINDOW_TRADING_DAYS
    return max(1, value)


def _baostock_cooldown_seconds() -> float:
    """baostock 熔断窗口长度（秒），可用 DSA_NEW_STOCK_BAOSTOCK_COOLDOWN_SECONDS 覆盖。"""
    raw = os.getenv("DSA_NEW_STOCK_BAOSTOCK_COOLDOWN_SECONDS", "")
    try:
        value = (
            float(str(raw).strip())
            if str(raw).strip()
            else DEFAULT_BAOSTOCK_COOLDOWN_SECONDS
        )
    except (TypeError, ValueError):
        value = DEFAULT_BAOSTOCK_COOLDOWN_SECONDS
    return max(1.0, float(value))


def _force_baostock_enabled() -> bool:
    """DSA_NEW_STOCK_BAOSTOCK=1 时强制逐票调用 baostock（仅调试用）。"""
    return str(os.getenv("DSA_NEW_STOCK_BAOSTOCK", "")).strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def _baostock_circuit_open() -> bool:
    """熔断窗口是否仍然生效（生效期内不允许发起任何 baostock 调用）。"""
    if _BAOSTOCK_DISABLED_UNTIL is None:
        return False
    return time.monotonic() < _BAOSTOCK_DISABLED_UNTIL


def _trip_baostock_circuit(reason: str) -> None:
    """打开熔断窗口：冷却期内该源一律 ok=False，且不发起任何网络调用。

    部署机上 baostock 常见为黑名单账号（如 10001011），逐票 login+query 会重试并阻塞
    数秒；若不作熔断，一次 refresh 会退化到分钟级并把接口拖超时。
    """
    global _BAOSTOCK_DISABLED_UNTIL
    cooldown = _baostock_cooldown_seconds()
    _BAOSTOCK_DISABLED_UNTIL = time.monotonic() + cooldown
    logger.warning("[NewStock] baostock 已熔断 %.0f 秒: %s", cooldown, reason)


def _empty_baostock_result(reason: str = "") -> Dict[str, Any]:
    """baostock 源不可用（跳过 / 熔断）时的统一空结果。"""
    if reason:
        logger.debug("[NewStock] baostock 跳过: %s", reason)
    return {"ok": False, "ipo_date": None, "name": None}


def _should_query_baostock(candidate: Dict[str, Any]) -> bool:
    """是否需要为该候选逐票调用 baostock。

    交易所名录已给出权威上市日时默认不再调用（可用 DSA_NEW_STOCK_BAOSTOCK=1 强制开启
    以便调试）；只有候选缺少名录上市日时，才退回 baostock 做交叉校验。
    """
    if _force_baostock_enabled():
        return True
    return candidate.get("exchange_listing_date") is None


def _as_date(value: Any) -> Optional[date]:
    """把 DuckDB/baostock 返回的日期值统一转换为 date。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def _parse_iso_date(value: Any) -> Optional[date]:
    """严格解析 YYYY-MM-DD 上市日。"""
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if not value:
        return None
    try:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def _iso(value: Optional[date]) -> Optional[str]:
    return value.isoformat() if isinstance(value, date) else None


def _iso_dt(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if isinstance(value, datetime) else None


def _market_today() -> date:
    """市场本地自然日（失败降级为本机日期）。"""
    try:
        return get_market_now("cn").date()
    except Exception:  # noqa: BLE001 - 降级为本机日期
        return date.today()


def _call_with_timeout(
    func: Callable[[], Dict[str, Any]], timeout_seconds: float, default: Dict[str, Any]
) -> Dict[str, Any]:
    """在守护线程中执行可能阻塞的调用，超时返回默认值（不抛异常）。"""
    box: Dict[str, Any] = {"value": default}

    def _run() -> None:
        try:
            box["value"] = func()
        except Exception:  # noqa: BLE001 - 单源失败不影响整体
            box["value"] = default

    thread = threading.Thread(target=_run, daemon=True, name="NewStockSource")
    thread.start()
    thread.join(timeout_seconds)
    if thread.is_alive():
        logger.warning("[NewStock] 外部数据源调用超时(%.1fs)，降级为 ok=False", timeout_seconds)
        return default
    return box["value"]


# ----------------------------------------------------------------------
# 候选与证据源（模块级函数，便于测试 monkeypatch）
# ----------------------------------------------------------------------
def _load_warehouse_first_bars(
    lookback_days: int,
) -> Tuple[List[Dict[str, Any]], bool]:
    """从日线仓库发现近 lookback_days 自然日内上市的首批候选。

    返回 ``(候选列表, 仓库是否可用)``；仓库不存在/连接失败/duckdb 缺失都返回空列表，
    不抛异常。
    """
    path = _warehouse_path()
    if not path.is_file():
        logger.warning("[NewStock] 日线仓库不存在，候选发现降级为空: %s", path)
        return [], False
    try:
        import duckdb  # noqa: F401 - probe only; open_duckdb_readonly performs the real import
    except ImportError:
        logger.warning("[NewStock] duckdb 未安装，候选发现降级为空")
        return [], False

    cutoff = date.today() - timedelta(days=max(1, int(lookback_days)))
    try:
        connection = open_duckdb_readonly(str(path))
        try:
            rows = connection.execute(
                """
                SELECT code, MIN(trade_date) AS first_bar, COUNT(*) AS bars
                FROM daily_bars
                GROUP BY code
                HAVING MIN(trade_date) >= ?
                ORDER BY first_bar DESC
                """,
                [cutoff],
            ).fetchall()
        finally:
            connection.close()
    except Exception as exc:  # noqa: BLE001 - 仓库不可用只降级
        logger.warning("[NewStock] 日线仓库读取失败，候选发现降级为空: %s", exc)
        return [], False

    candidates: List[Dict[str, Any]] = []
    for code, first_bar, bars in rows:
        candidates.append(
            {
                "code": str(code),
                "first_bar": _as_date(first_bar),
                "bars": int(bars or 0),
            }
        )
    return candidates, True


def _import_akshare() -> Any:
    """导入 akshare；不可用返回 None（独立入口便于测试替换）。"""
    try:
        import akshare as ak
    except Exception as exc:  # noqa: BLE001 - 未安装/导入失败都只降级
        logger.warning("[NewStock] akshare 不可用，交易所名录源跳过: %s", exc)
        return None
    return ak


def _normalize_listing_code(value: Any) -> Optional[str]:
    """把交易所名录代码规整为 6 位数字字符串，非股票代码返回 None。

    审计 M10：新股名录码可能不足 6 位需 zfill（其余实现无此语义），领域专用，有意独立。
    """
    raw = str(value if value is not None else "").strip()
    if "." in raw:
        raw = raw.split(".", 1)[0]
    if raw.isdigit() and 0 < len(raw) < 6:
        raw = raw.zfill(6)
    if len(raw) == 6 and raw.isdigit():
        return raw
    return None


def _pick_column(columns: List[str], candidates: Tuple[str, ...]) -> Optional[str]:
    """按候选列名顺序挑出存在的列，兼容不同 akshare 版本的列名差异。"""
    for name in candidates:
        if name in columns:
            return name
    return None


def _iter_table_rows(table: Any) -> List[Dict[str, Any]]:
    """把 akshare 返回的 DataFrame / 记录列表统一转换为 dict 列表。"""
    if table is None:
        return []
    if isinstance(table, list):
        return [row for row in table if isinstance(row, dict)]
    to_dict = getattr(table, "to_dict", None)
    if callable(to_dict):
        try:
            rows = to_dict("records")
        except Exception:  # noqa: BLE001 - 非标准表格只降级
            return []
        return [row for row in rows if isinstance(row, dict)]
    return []


# (状态键, akshare 调用名, 调用参数, 市场, 代码列候选, 名称列候选, 日期列候选)
_EXCHANGE_LISTING_SPECS = (
    (
        "sh_main",
        "stock_info_sh_name_code",
        {"symbol": "主板A股"},
        "sh",
        ("证券代码", "A股代码", "代码"),
        ("证券简称", "A股简称", "名称"),
        ("上市日期", "A股上市日期", "上市时间"),
    ),
    (
        "sh_star",
        "stock_info_sh_name_code",
        {"symbol": "科创板"},
        "sh",
        ("证券代码", "A股代码", "代码"),
        ("证券简称", "A股简称", "名称"),
        ("上市日期", "A股上市日期", "上市时间"),
    ),
    (
        "sz_main",
        "stock_info_sz_name_code",
        {"symbol": "A股列表"},
        "sz",
        ("A股代码", "证券代码", "代码"),
        ("A股简称", "证券简称", "名称"),
        ("A股上市日期", "上市日期", "上市时间"),
    ),
    (
        "bj",
        "stock_info_bj_name_code",
        {},
        "bj",
        ("证券代码", "A股代码", "代码"),
        ("证券简称", "A股简称", "名称"),
        ("上市日期", "A股上市日期", "上市时间"),
    ),
)


def load_full_exchange_listings() -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """拉取并解析 akshare 交易所全量名录（SH 主板/科创板 + SZ A股列表 + BJ 北交所）。

    不做时间窗口过滤，供「新股发现（近端窗口由调用方再过滤）」与「日线仓库全量股票池
    （需覆盖北交所近期新股）」共用。每个接口单独容错：akshare 缺失或全部接口失败时
    返回空候选与全 False 状态，不抛异常。

    返回 (候选列表, 各接口状态)；候选形如
    {"code": "600000", "name": "...", "listing_date": date, "market": "sh"}。
    候选内的 "_spec" 为内部来源标记，仅用于窗口过滤后回填各接口 matched 计数。
    """
    ak = _import_akshare()
    if ak is None:
        return [], {"akshare": {"ok": False, "rows": 0, "error": "akshare 不可用"}}

    merged: Dict[str, Dict[str, Any]] = {}
    state: Dict[str, Any] = {}
    for spec in _EXCHANGE_LISTING_SPECS:
        key, func_name, kwargs, market, code_cols, name_cols, date_cols = spec
        func = getattr(ak, func_name, None)
        if not callable(func):
            # 该接口在当前 akshare 版本不存在（如北交所），跳过并记状态
            state[key] = {"ok": False, "rows": 0, "skipped": True}
            continue
        table = None
        last_error: Optional[Exception] = None
        for attempt in range(EXCHANGE_LISTING_RETRY_ATTEMPTS):
            try:
                table = func(**kwargs)
                last_error = None
                break
            except Exception as exc:  # noqa: BLE001 - 单接口失败不影响其它接口
                last_error = exc
                if attempt < EXCHANGE_LISTING_RETRY_ATTEMPTS - 1:
                    time.sleep(EXCHANGE_LISTING_RETRY_BASE_DELAY * (attempt + 1))
        if table is None:
            logger.warning(
                "[NewStock] 交易所名录 %s 拉取失败（已重试 %d 次）: %s",
                key,
                EXCHANGE_LISTING_RETRY_ATTEMPTS,
                last_error,
            )
            state[key] = {"ok": False, "rows": 0, "error": str(last_error)}
            continue
        rows = _iter_table_rows(table)
        if not rows:
            state[key] = {"ok": True, "rows": 0}
            continue
        columns = list(rows[0].keys())
        code_col = _pick_column(columns, code_cols)
        name_col = _pick_column(columns, name_cols)
        date_col = _pick_column(columns, date_cols)
        if code_col is None or date_col is None:
            state[key] = {"ok": False, "rows": len(rows), "error": "列名不匹配"}
            continue
        matched = 0
        for row in rows:
            code = _normalize_listing_code(row.get(code_col))
            listing_date = _as_date(row.get(date_col))
            if code is None or listing_date is None:
                continue
            matched += 1
            existing = merged.get(code)
            # 同一代码出现在多个名录时保留最新上市日，保证窗口过滤结果与旧实现一致
            if existing is not None and existing.get("listing_date") is not None:
                if listing_date < existing["listing_date"]:
                    continue
            raw_name = row.get(name_col) if name_col else None
            merged[code] = {
                "code": code,
                "name": str(raw_name).strip() if raw_name else None,
                "listing_date": listing_date,
                "market": market,
                "_spec": key,
            }
        state[key] = {"ok": True, "rows": len(rows), "matched": matched}

    candidates = sorted(
        merged.values(), key=lambda item: item["listing_date"], reverse=True
    )
    return candidates, state


def _load_exchange_listings(
    lookback_days: int,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """从 akshare 交易所名录发现近 lookback_days 自然日内上市的新股。

    调用 load_full_exchange_listings() 取全量沪深京名录后按窗口过滤；各接口状态中的
    matched 会按窗口内命中数回填，保持与全量解析前完全一致的行为。不抛异常。
    """
    cutoff = date.today() - timedelta(days=max(1, int(lookback_days)))
    candidates, state = load_full_exchange_listings()
    windowed = [
        item
        for item in candidates
        if item.get("listing_date") is not None and item["listing_date"] >= cutoff
    ]
    matched_by_spec: Dict[str, int] = {}
    for item in windowed:
        spec_key = item.get("_spec")
        if spec_key:
            matched_by_spec[spec_key] = matched_by_spec.get(spec_key, 0) + 1
    for spec_key, value in state.items():
        if isinstance(value, dict) and "matched" in value:
            value["matched"] = matched_by_spec.get(spec_key, 0)
    for item in windowed:
        item.pop("_spec", None)
    return windowed, state


def _merge_candidates(
    exchange_listings: List[Dict[str, Any]],
    warehouse_candidates: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """合并交易所名录与日线仓库候选，按 code 去重（交易所名称 / 上市日优先）。"""
    merged: Dict[str, Dict[str, Any]] = {}
    for item in exchange_listings or []:
        code = str(item.get("code") or "").strip()
        if not code:
            continue
        entry = merged.setdefault(code, {"code": code})
        if item.get("name"):
            entry["name"] = item["name"]
        if item.get("listing_date") is not None:
            entry["exchange_listing_date"] = item["listing_date"]
    for item in warehouse_candidates or []:
        code = str(item.get("code") or "").strip()
        if not code:
            continue
        entry = merged.setdefault(code, {"code": code})
        entry["first_bar"] = item.get("first_bar")
        entry["bars"] = item.get("bars")
    return list(merged.values())


def _to_baostock_code(code: str) -> Optional[str]:
    """把 6 位 A 股代码转换为 baostock 的 sh./sz. 前缀格式。"""
    raw = str(code or "").strip()
    lower = raw.lower()
    if lower.startswith(("sh.", "sz.")):
        return lower
    if raw.startswith("6"):
        return f"sh.{raw}"
    if raw.startswith(("0", "3")):
        return f"sz.{raw}"
    if raw.startswith(("4", "8", "9")):
        # baostock 不覆盖北交所（4/8/9 开头），返回 None 表示跳过该源
        return None
    return raw


def _query_baostock_ipo(code: str) -> Dict[str, Any]:
    """真实查询 baostock 上市日；任何异常都返回 ok=False，并用 failure 标记基础设施故障。

    只有基础设施故障（登录失败 / 黑名单 / 超时 / 异常）才会写入 failure 供上层熔断；
    「该代码查不到上市日」属于正常空结果，不触发熔断。
    """
    bs_code = _to_baostock_code(code)
    if bs_code is None:
        # baostock 不覆盖北交所：属于「该源不覆盖」而非基础设施故障，
        # 直接返回空结果且不写 failure，避免误触发熔断。
        logger.debug("[NewStock] baostock 不覆盖该代码，跳过: %s", code)
        return {"ok": False, "ipo_date": None, "name": None}

    try:
        import baostock as bs
    except ImportError:
        logger.debug("[NewStock] baostock 未安装，跳过上市日校验")
        return {"ok": False, "ipo_date": None, "name": None}

    def _query() -> Dict[str, Any]:
        out: Dict[str, Any] = {"ok": False, "ipo_date": None, "name": None}
        try:
            login = bs.login()
        except Exception as exc:  # noqa: BLE001 - 登录异常只降级并标记故障
            out["failure"] = f"登录异常: {exc}"
            return out
        if getattr(login, "error_code", "1") != "0":
            error_msg = str(getattr(login, "error_msg", "") or "")
            logger.warning("[NewStock] baostock 登录失败: %s", error_msg)
            # 登录失败通常是账号级问题（黑名单 10001011 等），逐票重试没有意义
            out["failure"] = f"登录失败: {error_msg}"
            return out
        try:
            rs = bs.query_stock_basic(code=bs_code)
            if getattr(rs, "error_code", "1") != "0":
                out["failure"] = f"查询失败: {getattr(rs, 'error_msg', '')}"
                return out
            fields = list(getattr(rs, "fields", []) or [])
            if rs.next():
                record = dict(zip(fields, rs.get_row_data(), strict=False))
                out["ipo_date"] = _as_date(record.get("ipoDate"))
                out["name"] = record.get("code_name") or None
                out["ok"] = out["ipo_date"] is not None
        except Exception as exc:  # noqa: BLE001 - 单只查询异常只降级并标记故障
            out["failure"] = f"查询异常: {exc}"
        finally:
            try:
                bs.logout()
            except Exception:  # noqa: BLE001 - 退出失败可忽略
                pass
        return out

    return _call_with_timeout(
        _query,
        BAOSTOCK_TIMEOUT_SECONDS,
        {"ok": False, "ipo_date": None, "name": None, "failure": "调用超时或线程异常"},
    )


def _fetch_baostock_ipo(code: str) -> Dict[str, Any]:
    """带超时、熔断与容错的 baostock 上市日查询入口。"""
    if _baostock_circuit_open():
        # 熔断窗口内直接返回 ok=False，绝不发起任何 baostock 网络调用：
        # 黑名单账号 / 断网时逐票 login+query 会重试并阻塞，把刷新接口拖到超时。
        return _empty_baostock_result("熔断窗口内")
    result = _query_baostock_ipo(code)
    failure = result.get("failure")
    if failure:
        _trip_baostock_circuit(str(failure))
    return {
        "ok": bool(result.get("ok")),
        "ipo_date": result.get("ipo_date"),
        "name": result.get("name"),
    }


def _lookup_stock_index(code: str) -> Dict[str, Any]:
    """本地股票索引 sanity 校验：返回 (是否可用, 是否收录, 名称)。"""
    try:
        index_map = get_stock_name_index_map()
    except Exception as exc:  # noqa: BLE001 - 索引缺失只降级
        logger.debug("[NewStock] 本地股票索引加载失败 %s: %s", code, exc)
        return {"ok": False, "exists": False, "name": None}
    if not index_map:
        return {"ok": False, "exists": False, "name": None}
    name = get_index_stock_name(code)
    return {"ok": True, "exists": bool(name), "name": name}


# 各板块新股涨跌幅规则：
# - main 主板：首日 ±44%/−36%，次日起 ±10%，没有「无涨跌幅期」（no_limit_trading_days=0）
# - gem 创业板 / star 科创板：上市后前 5 个交易日不设涨跌幅，第 6 个交易日起 ±20%
# - bse 北交所：仅上市首日不设涨跌幅，次日起 ±30%
BOARD_RULES: Dict[str, Dict[str, Any]] = {
    "main": {"label": "主板", "no_limit_trading_days": 0, "after_limit_pct": 10},
    "gem": {"label": "创业板", "no_limit_trading_days": 5, "after_limit_pct": 20},
    "star": {"label": "科创板", "no_limit_trading_days": 5, "after_limit_pct": 20},
    "bse": {"label": "北交所", "no_limit_trading_days": 1, "after_limit_pct": 30},
}

_MAIN_CODE_PREFIXES = ("600", "601", "603", "605", "000", "001", "002", "003")
_GEM_CODE_PREFIXES = ("300", "301")
_STAR_CODE_PREFIXES = ("688", "689")


def _resolve_board(code: str) -> str:
    """按 6 位裸码前缀判定板块，无法识别时按主板处理（仅 debug 记录一次）。

    北交所优先复用 data_provider.base.is_bse_code（覆盖 43/83/87/88/92 等历史与现行号段，
    以及 81/82 特殊品种），其余板块按前缀判断：600/601/603/605 与 000-003 为主板，
    300/301 创业板，688/689 科创板。
    """
    raw = str(code or "").strip().split(".")[0]
    if is_bse_code(raw):
        return "bse"
    if raw[:3] in _MAIN_CODE_PREFIXES:
        return "main"
    if raw[:3] in _GEM_CODE_PREFIXES:
        return "gem"
    if raw[:3] in _STAR_CODE_PREFIXES:
        return "star"
    logger.debug("[NewStock] 未识别板块前缀，按主板处理: %s", code)
    return "main"


def board_no_limit_window(code: str) -> Tuple[str, int]:
    """返回 (板块, 无涨跌幅窗口交易日数)：主板 1 / 创业板·科创板 5 / 北交所 1。

    供系统个股（回测 / T+1 入场涨跌停过滤）与新股系统共用同一份板块规则，
    避免各处再写一套阈值。主板 no_limit_trading_days=0 但上市首日仍放宽，故窗口取 max(1, ...)。
    """
    board = _resolve_board(code)
    return board, _board_window_days(int(BOARD_RULES[board]["no_limit_trading_days"]))


def _board_window_days(no_limit_trading_days: int) -> int:
    """状态判定用的窗口交易日数。

    主板/北交所对外 no_limit_trading_days 分别为 0/1，但「特殊交易日」至少含首日，
    故状态判定统一按 max(1, no_limit_trading_days) 计算。
    """
    return max(1, int(no_limit_trading_days))


def _build_state_label(
    board: str, state: str, elapsed: int, no_limit_trading_days: int
) -> str:
    """按板块生成状态标签文案。"""
    if state != "in_window":
        return "常规交易"
    if board == "main":
        return "主板 · 首日 ±44%/−36%"
    if board == "bse":
        return "北交所 · 首日无涨跌幅"
    # 创业板/科创板：无涨跌幅期内展示「第 N/M 日」（上市前展示为第 1/M 日）
    day = min(max(1, int(elapsed)), no_limit_trading_days)
    return f"{BOARD_RULES[board]['label']} · 无涨跌幅 第 {day}/{no_limit_trading_days} 日"


class NewStockService:
    """新股识别与提醒业务服务"""

    def __init__(
        self,
        repo: Optional[NewStockRepository] = None,
        window_days: Optional[int] = None,
        exchange_loader: Optional[
            Callable[[int], Tuple[List[Dict[str, Any]], Dict[str, Any]]]
        ] = None,
        warehouse_loader: Optional[
            Callable[[int], Tuple[List[Dict[str, Any]], bool]]
        ] = None,
        baostock_loader: Optional[Callable[[str], Dict[str, Any]]] = None,
        index_lookup: Optional[Callable[[str], Dict[str, Any]]] = None,
    ):
        # 数据源可注入（默认取模块级实现），测试用假实现替换即可离线运行
        self.repo = repo or NewStockRepository()
        self._window_override = window_days
        self._exchange_loader = exchange_loader or _load_exchange_listings
        self._warehouse_loader = warehouse_loader or _load_warehouse_first_bars
        self._baostock_loader = baostock_loader or _fetch_baostock_ipo
        self._index_lookup = index_lookup or _lookup_stock_index

    # ------------------------------------------------------------------
    # 基础工具
    # ------------------------------------------------------------------
    def _window(self) -> int:
        if self._window_override is not None:
            return max(1, int(self._window_override))
        return get_window_trading_days()

    def _compute_schedule(
        self, code: str, listing_date: date, effective_date: date
    ) -> Dict[str, Any]:
        """按上市日与板块规则推导首个交易日、转常规日与当前状态。

        无涨跌幅期按板块取值（主板 0 → 仅首日放宽、创业板/科创板 5 日、北交所 1 日）；
        转常规日 = 无涨跌幅期结束后的第一个交易日，主板/北交所即第 2 个交易日。
        """
        board = _resolve_board(code)
        no_limit_days = int(BOARD_RULES[board]["no_limit_trading_days"])
        window_days = _board_window_days(no_limit_days)
        first_trading_date = nth_trading_day("cn", listing_date, 1)
        regular_start_date = nth_trading_day("cn", listing_date, window_days + 1)
        elapsed = 0
        if first_trading_date <= effective_date:
            elapsed = count_trading_days("cn", first_trading_date, effective_date)
        state = "in_window" if elapsed <= window_days else "regular"
        return {
            "first_trading_date": first_trading_date,
            "regular_start_date": regular_start_date,
            "trading_days_elapsed": elapsed,
            # 主板无真正的无涨跌幅期，对外恒为 0
            "remaining_window_days": max(0, no_limit_days - elapsed),
            "state": state,
            "state_label": _build_state_label(board, state, elapsed, no_limit_days),
        }

    def _serialize_item(self, row: Any, effective_date: date) -> Dict[str, Any]:
        """把台账记录序列化为对外 camelCase Item（列表/详情/复核共用同一路径）。

        板块相关字段（board/boardLabel/noLimitTradingDays/afterLimitPct）与状态标签均按
        code 实时推导，不落库，历史台账行无需迁移。
        """
        board = _resolve_board(row.code)
        no_limit_days = int(BOARD_RULES[board]["no_limit_trading_days"])
        window_days = _board_window_days(no_limit_days)
        first_trading_date = row.first_trading_date
        elapsed = 0
        if first_trading_date and first_trading_date <= effective_date:
            elapsed = count_trading_days("cn", first_trading_date, effective_date)
        state = "in_window" if elapsed <= window_days else "regular"
        remaining = max(0, no_limit_days - elapsed)

        try:
            sources = json.loads(row.sources_json) if row.sources_json else []
        except (TypeError, ValueError):
            sources = []
        if not isinstance(sources, list):
            sources = []

        return {
            "code": row.code,
            "name": row.name,
            "listingDate": _iso(row.listing_date),
            "firstTradingDate": _iso(row.first_trading_date),
            "regularStartDate": _iso(row.regular_start_date),
            "tradingDaysElapsed": elapsed,
            "remainingWindowDays": remaining,
            "state": state,
            "stateLabel": _build_state_label(board, state, elapsed, no_limit_days),
            "board": board,
            "boardLabel": BOARD_RULES[board]["label"],
            "noLimitTradingDays": no_limit_days,
            "afterLimitPct": BOARD_RULES[board]["after_limit_pct"],
            "verified": bool(row.verified),
            "verifiedBy": row.verified_by,
            "conflict": bool(row.conflict),
            "conflictDetail": row.conflict_detail,
            "reviewStatus": row.review_status or "none",
            "reviewNote": row.review_note,
            "reviewedAt": _iso_dt(row.reviewed_at),
            "lastComputedAt": _iso_dt(row.last_computed_at) or _iso_dt(row.updated_at),
            "sources": sources,
            "evidence": {
                "firstBar": _iso(row.first_bar_date),
                "barsCount": row.bars_count,
                "ipoDate": _iso(row.ipo_date),
            },
        }

    # ------------------------------------------------------------------
    # 候选校验
    # ------------------------------------------------------------------
    def _evaluate_candidate(
        self,
        candidate: Dict[str, Any],
        effective_date: date,
        baostock: Dict[str, Any],
        index_info: Dict[str, Any],
        window: int,
    ) -> Optional[Dict[str, Any]]:
        """对单个候选做多源校验并返回落库字段；无任何日期源时返回 None。"""
        first_bar = candidate.get("first_bar")
        ipo_date = baostock.get("ipo_date") if baostock.get("ok") else None
        exchange_date = candidate.get("exchange_listing_date")

        date_sources: List[Tuple[str, date]] = []
        if exchange_date is not None:
            date_sources.append(("exchange_listing", exchange_date))
        if first_bar is not None:
            date_sources.append(("warehouse_first_bar", first_bar))
        if ipo_date is not None:
            date_sources.append(("baostock_ipo", ipo_date))
        if not date_sources:
            return None

        # 交易所名录是权威源：单独命中即视为已验证（verifiedBy=exchange）；
        # 存在第二个日期源时按多源一致判定（verifiedBy=multi_source），
        # 分歧 >1 自然日则转冲突 + 人工复核（verifiedBy 置空）。
        verified_by: Optional[str] = None
        if len(date_sources) == 1:
            if exchange_date is not None:
                verified, conflict, conflict_detail = True, False, None
                verified_by = "exchange"
            else:
                # 只有仓库 / baostock 这类单一非权威源：保持未验证，等待人工复核
                verified, conflict, conflict_detail = False, False, None
        else:
            values = [value for _, value in date_sources]
            spread = (max(values) - min(values)).days
            if spread <= 1:
                verified, conflict, conflict_detail = True, False, None
                verified_by = "multi_source"
            else:
                verified, conflict = False, True
                conflict_detail = "上市日多源不一致：" + "；".join(
                    f"{SOURCE_LABELS[key]}={value.isoformat()}"
                    for key, value in date_sources
                )

        # 上市日优先级：交易所名录 > baostock > 仓库首根 K 线
        listing_date = exchange_date or ipo_date or first_bar
        schedule = self._compute_schedule(
            candidate.get("code") or "", listing_date, effective_date
        )
        name = (
            candidate.get("name")
            or index_info.get("name")
            or baostock.get("name")
            or candidate.get("code")
        )

        sources = [
            {
                "key": "exchange_listing",
                "label": SOURCE_LABELS["exchange_listing"],
                "value": exchange_date.isoformat() if exchange_date else None,
                "ok": exchange_date is not None,
            },
            {
                "key": "warehouse_first_bar",
                "label": SOURCE_LABELS["warehouse_first_bar"],
                "value": first_bar.isoformat() if first_bar else None,
                "ok": first_bar is not None,
            },
            {
                "key": "baostock_ipo",
                "label": SOURCE_LABELS["baostock_ipo"],
                "value": ipo_date.isoformat() if ipo_date else None,
                "ok": ipo_date is not None,
            },
            {
                "key": "stock_index",
                "label": SOURCE_LABELS["stock_index"],
                "value": (
                    (index_info.get("name") if index_info.get("exists") else "未收录")
                    if index_info.get("ok")
                    else None
                ),
                "ok": bool(index_info.get("ok")),
            },
        ]

        return {
            "name": name,
            "listing_date": listing_date,
            "first_trading_date": schedule["first_trading_date"],
            "regular_start_date": schedule["regular_start_date"],
            "window_trading_days": window,
            "market": "cn",
            "verified": verified,
            "verified_by": verified_by,
            "conflict": conflict,
            "conflict_detail": conflict_detail,
            "first_bar_date": first_bar,
            "bars_count": candidate.get("bars"),
            "ipo_date": ipo_date,
            "sources_json": json.dumps(sources, ensure_ascii=False),
            "review_status": "pending" if conflict else "none",
            "last_computed_at": datetime.now(),
        }

    # ------------------------------------------------------------------
    # 刷新
    # ------------------------------------------------------------------
    def refresh(self, lookback_days: Optional[int] = None) -> Dict[str, Any]:
        """扫描近端上市候选，多源校验后写入台账。"""
        started = time.monotonic()
        effective_date = get_effective_trading_date("cn")
        window = self._window()
        days = int(lookback_days) if lookback_days else DEFAULT_LOOKBACK_DAYS

        exchange_listings, _exchange_state = self._exchange_loader(days)
        warehouse_candidates, _warehouse_ok = self._warehouse_loader(days)
        candidates = _merge_candidates(exchange_listings, warehouse_candidates)
        scanned = len(candidates)
        upserted = verified = conflicts = 0

        for candidate in candidates:
            code = candidate.get("code")
            if not code:
                continue
            existing = self.repo.get_by_code(code)
            if existing is not None and existing.review_status in ("confirmed", "rejected"):
                # 人工复核结论优先，自动刷新不覆盖
                continue
            # 交易所名录已给出权威上市日时不再逐票调用 baostock（黑名单账号会重试阻塞）；
            # 需要调试时可用 DSA_NEW_STOCK_BAOSTOCK=1 强制开启。
            if _should_query_baostock(candidate):
                baostock = self._baostock_loader(code)
            else:
                baostock = _empty_baostock_result("交易所名录已给出上市日")
            index_info = self._index_lookup(code)
            fields = self._evaluate_candidate(
                candidate, effective_date, baostock, index_info, window
            )
            if fields is None:
                continue
            row, _created = self.repo.upsert_registry(code, fields)
            if row is None:
                continue
            upserted += 1
            if fields["verified"]:
                verified += 1
            if fields["conflict"]:
                conflicts += 1

        return {
            "scanned": scanned,
            "upserted": upserted,
            "conflicts": conflicts,
            "verified": verified,
            "durationMs": int((time.monotonic() - started) * 1000),
            "tradingDate": effective_date.isoformat(),
        }

    def refresh_if_stale(self, trading_date: Optional[Any] = None) -> Optional[Dict[str, Any]]:
        """同一交易日只刷新一次（进程内去重）。"""
        trading_day = _as_date(trading_date) or get_effective_trading_date("cn")
        if trading_day in _REFRESHED_TRADING_DATES:
            return None
        result = self.refresh()
        _REFRESHED_TRADING_DATES.add(trading_day)
        return result

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def list_items(self, status: str = "all", limit: int = 100) -> Dict[str, Any]:
        """按状态过滤返回台账列表。"""
        rows = self.repo.list_registry(limit=limit)
        effective_date = get_effective_trading_date("cn")
        window = self._window()
        items = [self._serialize_item(row, effective_date) for row in rows]

        if status == "in_window":
            items = [item for item in items if item["state"] == "in_window"]
        elif status == "regular":
            items = [item for item in items if item["state"] == "regular"]
        elif status == "review":
            items = [item for item in items if item["conflict"]]

        updated = max(
            (row.last_computed_at for row in rows if row.last_computed_at), default=None
        )
        return {
            "items": items,
            "updatedAt": _iso_dt(updated),
            "windowTradingDays": window,
        }

    def get_item(self, code: str) -> Dict[str, Any]:
        """获取单只新股台账，不存在抛 NewStockNotFoundError。"""
        row = self.repo.get_by_code(code)
        if row is None:
            raise NewStockNotFoundError(f"新股记录不存在: {code}")
        return self._serialize_item(row, get_effective_trading_date("cn"))

    # ------------------------------------------------------------------
    # 提醒
    # ------------------------------------------------------------------
    def detect_today_notices(self, trading_date: Optional[Any] = None) -> Dict[str, Any]:
        """检测并去重写入当日窗口提醒，返回当日提醒列表。"""
        trading_day = _as_date(trading_date) or get_effective_trading_date("cn")
        rows = self.repo.list_registry(limit=1000)
        name_map = {row.code: row.name for row in rows}

        for row in rows:
            first_trading_date = row.first_trading_date
            if first_trading_date is None or first_trading_date > trading_day:
                continue
            board = _resolve_board(row.code)
            rule = BOARD_RULES[board]
            no_limit_days = int(rule["no_limit_trading_days"])
            after_limit_pct = rule["after_limit_pct"]
            window_days = _board_window_days(no_limit_days)
            elapsed = count_trading_days("cn", first_trading_date, trading_day)
            name = row.name or row.code
            if elapsed == window_days:
                # 无涨跌幅期的最后一个交易日（创业板/科创板=第 5 日；主板/北交所=上市首日）
                notice_type = "window_last_day"
                if board == "main":
                    title = "新股上市首日（±44%/−36%）"
                    message = (
                        f"⚠ {name}({row.code}) 今天是上市首日（±44%/−36%），"
                        f"明天起 ±{after_limit_pct}%"
                    )
                elif board == "bse":
                    title = "北交所新股上市首日（无涨跌幅）"
                    message = (
                        f"⚠ {name}({row.code}) 今天是上市首日（无涨跌幅），"
                        f"明天起 ±{after_limit_pct}%"
                    )
                else:
                    title = "新股无涨跌幅期最后一日"
                    message = (
                        f"⚠ {name}({row.code}) 今天是 {no_limit_days} 天无涨跌幅期最后一日，"
                        f"明天起 ±{after_limit_pct}%"
                    )
            elif window_days > 1 and elapsed == window_days - 1:
                # 仅创业板/科创板（窗口 5 日）存在倒计时 T-1，主板/北交所窗口只有 1 天
                notice_type = "window_t_minus_1"
                title = "新股无涨跌幅期倒计时 T-1"
                message = (
                    f"⚠ {name}({row.code}) 明天是 {no_limit_days} 天无涨跌幅期最后一日"
                    f"（即将恢复 ±{after_limit_pct}% 涨跌限制）"
                )
            elif elapsed == window_days + 1:
                notice_type = "promoted"
                title = "新股进入常规交易"
                message = (
                    f"ℹ {name}({row.code}) 已进入首个常规交易日，"
                    f"涨跌幅限制 ±{after_limit_pct}%"
                )
            else:
                continue

            self.repo.create_notice_if_absent(
                {
                    "code": row.code,
                    "notice_type": notice_type,
                    "trading_date": trading_day,
                    "title": title,
                    "message": message,
                    "severity": _NOTICE_SEVERITY[notice_type],
                    "created_at": datetime.now(),
                }
            )

        return {
            "tradingDate": trading_day.isoformat(),
            "notices": self._list_notice_items(trading_day, name_map),
        }

    def _list_notice_items(
        self, trading_day: date, name_map: Optional[Dict[str, Optional[str]]] = None
    ) -> List[Dict[str, Any]]:
        if name_map is None:
            name_map = {row.code: row.name for row in self.repo.list_registry(limit=1000)}
        notices = []
        for row in self.repo.list_notices(trading_day):
            notices.append(
                {
                    "key": f"{row.code}:{row.notice_type}:{row.trading_date.isoformat()}",
                    "code": row.code,
                    "name": name_map.get(row.code) or row.code,
                    "noticeType": row.notice_type,
                    "title": row.title,
                    "message": row.message,
                    "severity": row.severity,
                }
            )
        return notices

    # ------------------------------------------------------------------
    # 统计
    # ------------------------------------------------------------------
    def stats(self) -> Dict[str, Any]:
        """聚合台账统计并 upsert 当日准确率快照。"""
        counts = self.repo.count_by_flags()
        corrected = self.repo.count_corrections()
        total = counts["total"]
        accuracy = round(counts["verified"] / total * 100, 1) if total else 0.0
        suggestions = self._build_suggestions(counts, corrected)

        self.repo.upsert_snapshot(
            _market_today(),
            {
                "total": total,
                "verified": counts["verified"],
                "conflicts": counts["conflicts"],
                "unverified": counts["unverified"],
                "reviewed": counts["reviewed"],
                "corrected": corrected,
                "accuracy_pct": accuracy,
            },
        )

        return {
            "total": total,
            "verified": counts["verified"],
            "conflicts": counts["conflicts"],
            "unverified": counts["unverified"],
            "reviewed": counts["reviewed"],
            "corrected": corrected,
            "accuracyPct": accuracy,
            "windowDays": self._window(),
            "generatedAt": datetime.now().isoformat(),
            "suggestions": suggestions,
        }

    @staticmethod
    def _build_suggestions(counts: Dict[str, int], corrected: int) -> List[str]:
        suggestions: List[str] = []
        if counts["conflicts"] > 0:
            suggestions.append(f"存在 {counts['conflicts']} 只上市日多源冲突，建议逐条复核")
        total = counts["total"]
        if total > 0 and counts["unverified"] / total > 0.3:
            if counts.get("warehouse_uncovered", 0) > 0:
                # 未验证主要来自「交易所名录有数据、本地日线仓库没有这些新股的行情」，
                # 不再提示去检查已熔断的 baostock。
                suggestions.append("本地日线仓库未覆盖近期上市个股，建议扩大仓库股票池更新范围")
            else:
                suggestions.append("未验证占比偏高，建议刷新本地股票索引并确认交易所名录可用")
        if corrected > 0:
            suggestions.append(
                f"已人工纠正 {corrected} 只，建议把纠正结果回灌到数据源刷新流程"
            )
        if not suggestions:
            suggestions.append("各源一致，识别状态健康")
        return suggestions

    # ------------------------------------------------------------------
    # 人工复核
    # ------------------------------------------------------------------
    def review(
        self,
        code: str,
        decision: str,
        listing_date: Optional[Any] = None,
        note: Optional[str] = None,
    ) -> Dict[str, Any]:
        """人工复核：confirm / reject / correct。"""
        if decision not in ("confirm", "reject", "correct"):
            raise NewStockValidationError("decision 必须为 confirm/reject/correct")
        row = self.repo.get_by_code(code)
        if row is None:
            raise NewStockNotFoundError(f"新股记录不存在: {code}")

        now = datetime.now()
        fields: Dict[str, Any] = {"review_note": note, "reviewed_at": now}

        if decision == "confirm":
            fields["review_status"] = "confirmed"
        elif decision == "reject":
            fields["review_status"] = "rejected"
        else:
            new_listing = _parse_iso_date(listing_date)
            if new_listing is None:
                raise NewStockValidationError("correct 决策必须提供合法的 YYYY-MM-DD 上市日")
            schedule = self._compute_schedule(
                code, new_listing, get_effective_trading_date("cn")
            )
            fields.update(
                {
                    "listing_date": new_listing,
                    "first_trading_date": schedule["first_trading_date"],
                    "regular_start_date": schedule["regular_start_date"],
                    "review_status": "confirmed",
                    "last_computed_at": now,
                }
            )
            self.repo.add_review_log(
                {
                    "code": code,
                    "decision": "correct",
                    "previous_listing_date": row.listing_date,
                    "new_listing_date": new_listing,
                    "note": note,
                    "created_at": now,
                }
            )

        self.repo.upsert_registry(code, fields)
        updated = self.repo.get_by_code(code)
        return self._serialize_item(updated, get_effective_trading_date("cn"))

    # ------------------------------------------------------------------
    # 后台调度
    # ------------------------------------------------------------------
    def start_background_scheduler(self, interval_seconds: int = 600) -> threading.Thread:
        """启动守护线程：交易日 15:05 后每 interval_seconds 秒检查一次。

        启动即先 sleep，避免服务启动路径同步执行全量仓库扫描等重活。
        """

        def _loop() -> None:
            logger.info("[NewStock] 新股提醒调度线程已启动，间隔 %d 秒", interval_seconds)
            while True:
                time.sleep(interval_seconds)
                try:
                    market_now = get_market_now("cn")
                    today = market_now.date()
                    if is_market_open("cn", today) and market_now.time() >= SCHEDULER_READY_TIME:
                        self.refresh_if_stale(today)
                        self.detect_today_notices(today)
                except Exception as exc:  # noqa: BLE001 - 调度循环永不退出
                    logger.warning("[NewStock] 调度检查异常: %s", exc)

        thread = threading.Thread(target=_loop, daemon=True, name="NewStockScheduler")
        thread.start()
        return thread
