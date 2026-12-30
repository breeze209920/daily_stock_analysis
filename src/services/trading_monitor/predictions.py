# -*- coding: utf-8 -*-
"""读取「当日预测四价」，作为偏差率对比的基准。

数据来源与全量四价完全同源（``src/services/quant/next_day_four_price_all.py``），
不另建一份预测文件、也不在监控进程里重新跑预测：
    - 文件由离线任务预生成，API 侧只读；
    - 只收裸 6 位 A 股代码，避免把指数/港股混进全市场样本；
    - 目标日优先取「今天」，今天不存在时回退到文件里的最大目标日，并标记 ``stale``，
      让面板明确显示「用的是哪一天的预测」，而不是默默拿旧值当今日预测。
"""

from __future__ import annotations

import os
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

_CN_TZ = timezone(timedelta(hours=8))

#: 进程内结果缓存：盯盘线程 1s 一轮、全市场强信号按 TTL 重扫都会重复调用
#: ``load_predictions``，而四价预测按日盘后写入、盘中不变。缓存键覆盖
#: 「数据源 + 目标日 + 台账库/产物文件签名 + 连接/读取函数身份」：
#:   · 文件变化（mtime_ns/size，含 SQLite -wal）→ 自动失效；
#:   · 测试把 ``_connect_readonly`` / ``load_payload`` 换成桩 → 函数对象不同 → 不命中；
#: 命中时 5400 只的 SQL 查询 + 逐行归一化（~100ms）降为 3 次 stat（~20µs）。
_PRED_CACHE_LOCK = threading.Lock()
_PRED_CACHE: Dict[str, Any] = {"key": None, "value": None}


def _file_sig(path: str) -> Tuple[int, int]:
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return (0, 0)

#: 预测真源（2026-12-14 全链路对齐，二轮打磨后默认收敛到 ledger）。
#:   · ``ledger``（默认）：读「次日预测台账」``next_day_forecasts``，与四价强弱榜同一真源；
#:   · ``artifact``：读全量四价产物 JSON —— 旧行为，保留作一键回滚。
#: 为什么要收敛默认：目标日 12-14 实测，台账 pred_close 与产物 close 在 5389 只交集中
#: 94.9% 不一致（锚点 100% 一致、model_raw 99.8% 一致）——根因是两个批次用不同配置
#: 分别生成（台账 15:01 盘后批次 CLOSE_MODE=blend/BAND_MODE=v4；产物 21:39 批次无口径
#: 留痕），不是同一函数的两套实现。强改写入路径会改写历史台账、污染全回测定级，
#: 因此在**消费端**收敛：盯盘默认读台账，与选股榜同源（产物仅补台账缺失票）。
#: 覆盖评估：台账目标日覆盖 5389/5410（99.6%）、四价字段 100% 非空、无未来数据；
#: 缺失票自动由产物补齐。回滚：设 ``DSA_TRADING_MONITOR_PRED_SOURCE=artifact`` 即完全回到旧行为。
_PRED_SOURCE_ENV = "DSA_TRADING_MONITOR_PRED_SOURCE"


def _pred_source() -> str:
    return (os.getenv(_PRED_SOURCE_ENV, "ledger") or "ledger").strip().lower()


def today_cn() -> str:
    return datetime.now(_CN_TZ).strftime("%Y-%m-%d")


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:  # NaN
        return None
    return number


def _normalize_item(code: str, raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    prev_close = _num(raw.get("prev_close"))
    pred_close = _num(raw.get("close"))
    pred_open = _num(raw.get("open"))
    pred_high = _num(raw.get("high"))
    pred_low = _num(raw.get("low"))
    if prev_close is None or prev_close <= 0:
        return None
    if pred_close is None or pred_close <= 0:
        return None
    if pred_low is None or pred_low <= 0:
        # 低点是 LC 的分母，缺失时无法给出有效的低→收/低→高口径，宁可跳过
        return None
    return {
        "stock_code": code,
        "stock_name": str(raw.get("name") or ""),
        "prev_close": prev_close,
        "open": pred_open,
        "high": pred_high,
        "low": pred_low,
        "close": pred_close,
        "target_date": str(raw.get("target_date") or "")[:10],
        "engine_tier": str(raw.get("source") or raw.get("engine_tier") or ""),
    }


def _load_predictions_from_ledger(
    target_date: Optional[str],
) -> Tuple[str, Dict[str, Dict[str, Any]], bool, str]:
    """opt-in 真源：按目标日从台账一次性批量读四价（与四价强弱榜同源）。

    口径与 ``next_day_ledger.forecast_for_day`` 完全一致：每票取该目标日
    ``MAX(predicted_at)`` 的可用行（unavailable 为空、anchor/pred_close>0）。
    ``stale`` 语义保持：目标日取不到时回退到台账里最近的目标日并标记。
    台账不可用/无数据时返回空，由调用方 ``load_predictions`` 回退到产物 JSON。
    """
    from src.services.kronos import next_day_ledger as ledger

    conn = ledger._connect_readonly()
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(next_day_forecasts)")}
        tier_col = "t.engine_tier" if "engine_tier" in cols else "'' AS engine_tier"
        where_t = "t.anchor_close > 0 AND t.pred_close > 0"
        where_p = "anchor_close > 0 AND pred_close > 0"
        if "unavailable_reason" in cols:
            where_t += " AND t.unavailable_reason IS NULL"
            where_p += " AND unavailable_reason IS NULL"
        # 每票取最新写入（与 forecast_for_day / 四价榜口径一致）：
        # 用 GROUP BY 子查询一次算出 (stock_code, MAX(predicted_at)) 再 JOIN，与四价榜同构。
        # 不要写成相关子查询 `t.predicted_at = (SELECT MAX(...) WHERE p.stock_code = t.stock_code ...)`：
        # 台账 16 万行宽表且无 target_date 索引，相关子查询会按外层 5000+ 行逐行回扫（实测 ~1.1s/次），
        # 而 GROUP BY + 覆盖索引 idx_ndl_target（target_date, stock_code, predicted_at, ...）仅 ~30ms/次。
        sql = (
            "SELECT t.stock_code, t.stock_name, t.target_date, t.anchor_close, "
            "t.pred_open, t.pred_high, t.pred_low, t.pred_close, " + tier_col + " "
            "FROM next_day_forecasts AS t "
            "JOIN (SELECT stock_code, MAX(predicted_at) AS latest FROM next_day_forecasts "
            "      WHERE target_date = ? AND " + where_p + " GROUP BY stock_code) AS newest "
            "  ON newest.stock_code = t.stock_code AND newest.latest = t.predicted_at "
            "WHERE t.target_date = ? AND " + where_t
        )

        def _fetch(day: str) -> Dict[str, Dict[str, Any]]:
            out: Dict[str, Dict[str, Any]] = {}
            # 按位取值 + 内联校验：全市场 5400 行，逐行 _num/字典下标调用是主要 Python 开销
            for row in conn.execute(sql, (day, day)):
                code = str(row[0] or "").strip()
                if len(code) != 6 or not code.isdigit():
                    continue
                prev_close = row[3]
                pred_low = row[6]
                pred_close = row[7]
                if not (
                    isinstance(prev_close, (int, float))
                    and prev_close > 0
                    and isinstance(pred_close, (int, float))
                    and pred_close > 0
                    and isinstance(pred_low, (int, float))
                    and pred_low > 0
                ):
                    continue
                pred_open = row[4]
                pred_high = row[5]
                out[code] = {
                    "stock_code": code,
                    "stock_name": str(row[1] or ""),
                    "prev_close": float(prev_close),
                    "open": float(pred_open) if isinstance(pred_open, (int, float)) else None,
                    "high": float(pred_high) if isinstance(pred_high, (int, float)) else None,
                    "low": float(pred_low),
                    "close": float(pred_close),
                    "target_date": str(row[2] or "")[:10],
                    "engine_tier": str(row[8] or ""),
                }
            return out

        today = target_date or today_cn()
        dated = _fetch(today)
        if dated:
            return today, dated, False, "ledger:" + today

        # stale 回退：台账里最近的目标日。
        # 先走覆盖索引的裸 MAX（~12ms）；带 anchor_close/pred_close/unavailable 过滤的 MAX 必须
        # 回表读宽行（~300ms），只在「最近目标日整批不可用」这一罕见分支才回退到它，语义不变。
        row = conn.execute(
            "SELECT MAX(target_date) AS d FROM next_day_forecasts"
        ).fetchone()
        fallback = str(row["d"])[:10] if row and row["d"] else ""
        if fallback and fallback != today:
            dated = _fetch(fallback)
            if dated:
                return fallback, dated, True, "ledger:" + fallback
        row = conn.execute(
            "SELECT MAX(target_date) AS d FROM next_day_forecasts WHERE " + where_p
        ).fetchone()
        fallback = str(row["d"])[:10] if row and row["d"] else ""
        if fallback and fallback != today:
            dated = _fetch(fallback)
            if dated:
                return fallback, dated, True, "ledger:" + fallback
        return today, {}, False, ""
    except Exception:  # noqa: BLE001 - 台账不可用时由调用方回退产物
        return "", {}, False, ""
    finally:
        conn.close()


def _predictions_cache_key(source: str, day_hint: str) -> tuple:
    """缓存键：任一底层文件签名或读取函数变化都会产生新键。"""
    from src.services.kronos import next_day_ledger as ledger
    from src.services.quant import next_day_four_price_all as artifact

    lpath = str(ledger._ledger_path())
    apath = str(artifact._path())
    return (
        source,
        day_hint,
        ledger._connect_readonly,
        lpath,
        _file_sig(lpath),
        _file_sig(lpath + "-wal"),
        artifact.load_payload,
        apath,
        _file_sig(apath),
    )


def _cacheable() -> bool:
    """只有走真实读取函数时才启用缓存。

    测试/外部把 ``_connect_readonly`` 或 ``load_payload`` 换成桩时（桩可能读任意
    临时库），文件签名无法反映其数据源，直接绕过缓存保证结果永远最新。
    """
    from src.services.kronos import next_day_ledger as ledger
    from src.services.quant import next_day_four_price_all as artifact

    ro = ledger._connect_readonly
    lp = artifact.load_payload
    return (
        getattr(ro, "__module__", None) == ledger.__name__
        and getattr(ro, "__name__", "") == "_connect_readonly"
        and getattr(lp, "__module__", None) == artifact.__name__
        and getattr(lp, "__name__", "") == "load_payload"
    )


def load_predictions(
    target_date: Optional[str] = None,
) -> Tuple[str, Dict[str, Dict[str, Any]], bool, str]:
    """返回 ``(target_date, predictions, stale, generated_at)``。

    ``predictions`` 以裸 6 位代码为键；``stale`` 表示目标日不是今天（用了回退批次）。

    真源由 ``DSA_TRADING_MONITOR_PRED_SOURCE`` 决定（默认 ``ledger``）：
    ``ledger`` 时从台账读四价，与四价强弱榜同源；台账无数据则自动回退到产物 JSON。

    合并口径与四价强弱榜 ``ledger_four_price_rank._load_snapshot`` 严格同构：
    **台账优先，产物补充同目标日缺失票**。台账覆盖全市场约 99.6%，少数票（如停牌/
    新股）只有产物行——这些票若只看台账会在盯盘里消失，故用产物补齐。补齐票天然
    与四价榜同源（榜单对它们同样取产物行），因此整批样本两模块 100% 一致。

    结果按文件签名缓存（见 ``_PRED_CACHE``）；返回的 dict 为只读共享视图，
    调用方需要改写时自行浅拷贝（service 层已按此约定处理）。
    """
    source = _pred_source()
    day_hint = target_date or today_cn()
    if not _cacheable():
        return _load_predictions_uncached(source, day_hint)
    key = _predictions_cache_key(source, day_hint)
    with _PRED_CACHE_LOCK:
        if _PRED_CACHE["key"] == key:
            return _PRED_CACHE["value"]
    value = _load_predictions_uncached(source, day_hint)
    with _PRED_CACHE_LOCK:
        _PRED_CACHE["key"] = key
        _PRED_CACHE["value"] = value
    return value


def _load_predictions_uncached(
    source: str, day_hint: str
) -> Tuple[str, Dict[str, Dict[str, Any]], bool, str]:
    if source == "ledger":
        day, from_ledger, stale, generated_at = _load_predictions_from_ledger(day_hint)
        if from_ledger:
            # 与四价榜同构：产物补充台账缺失的同目标日票（台账优先，不覆盖）。
            from src.services.quant.next_day_four_price_all import load_payload

            payload = load_payload() or {}
            for code, raw in (payload.get("items") or {}).items():
                if not isinstance(raw, dict):
                    continue
                text = str(code).strip()
                if len(text) != 6 or not text.isdigit() or text in from_ledger:
                    continue
                if str(raw.get("target_date") or "")[:10] != day:
                    continue
                normalized = _normalize_item(text, raw)
                if normalized is not None:
                    from_ledger[text] = normalized
            return day, from_ledger, stale, generated_at

    from src.services.quant.next_day_four_price_all import load_payload

    payload = load_payload() or {}
    items = payload.get("items")
    if not isinstance(items, dict) or not items:
        return "", {}, False, str(payload.get("generated_at") or "")

    today = day_hint
    dated: Dict[str, Dict[str, Any]] = {}
    available_dates = set()
    for code, raw in items.items():
        if not isinstance(raw, dict):
            continue
        text = str(code).strip()
        if len(text) != 6 or not text.isdigit():
            continue
        item_date = str(raw.get("target_date") or "")[:10]
        if not item_date:
            continue
        available_dates.add(item_date)
        if item_date != today:
            continue
        normalized = _normalize_item(text, raw)
        if normalized is not None:
            dated[text] = normalized

    stale = False
    if not dated and available_dates:
        fallback = max(available_dates)
        for code, raw in items.items():
            if not isinstance(raw, dict):
                continue
            text = str(code).strip()
            if len(text) != 6 or not text.isdigit():
                continue
            if str(raw.get("target_date") or "")[:10] != fallback:
                continue
            normalized = _normalize_item(text, raw)
            if normalized is not None:
                dated[text] = normalized
        stale = True
        today = fallback

    return today, dated, stale, str(payload.get("generated_at") or "")
