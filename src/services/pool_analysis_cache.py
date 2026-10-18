# -*- coding: utf-8 -*-
"""公共池报告：**任何账户点开个股都能直接看到**的分析（跨用户共享）。

为什么需要单独一层（2026-10-16 用户反馈）：分析历史按用户分库
（``DatabaseManager.for_user``），别的账户跑过的报告对本账户不可见 ——
点开个股只能重新提交任务，于是用户看到"正在分析 / 进度 启动中"。

这里做三件事：
  1. **写回**：任意用户的分析完成后，用 ``HistoryService`` 生成与
     ``/api/v1/history/{id}`` 同构的详情，再 upsert 进全局库的 ``pool_analysis``；
  2. **读取**：``/api/v1/pool/analysis?code=`` 直接返回池里的报告（前端点开即渲染）；
  3. **预热**：按优先级挑"池里没有 / 已过期"的代码批量提交分析，滚动把池子铺满。

吞吐提醒（很重要）：任务队列 ``max_workers`` 默认 3，单只深度分析约 2~5 分钟，
因此"全市场 5000+ 只一次跑完"在现有并发下需要数十小时。预热按"有的先跑、
过期的重跑、每轮只提交一小批"滚动推进，可用环境变量放大并发/批量（见 warmup 注释）。
"""

from __future__ import annotations

import logging
import os
import re
import json
import sqlite3
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.storage import DatabaseManager

logger = logging.getLogger(__name__)

# 池报告保鲜期：超过就该重跑（预热），但**点开仍能先看旧的**，不等新结果
DEFAULT_MAX_AGE_HOURS = float(os.getenv("POOL_ANALYSIS_MAX_AGE_HOURS", "12") or 12)
# 单跳预热**最多**提交多少只（上限，不是每跳一定灌这么多）。
# 实际提交量还要过 ``queue_warmup_snapshot`` 的预算闸：池子占满自己那几个 worker 就不再补，
# 队列里一旦有用户分析在排队，这一跳直接让路（见 submit_warmup）。
DEFAULT_WARMUP_BATCH = int(os.getenv("POOL_ANALYSIS_WARMUP_BATCH", "20") or 20)
# 池子最多占几个 worker（默认 max_workers-1）：**永远给"用户点开"留一个能立刻开跑的空位**。
# 2026-10-17 线上实测教训：老闸门要求队列 pending+processing 全为 0 才补池 ——
# 池子上一跳提交的那批任务自己就把闸门焊死了（单只 5~10 分钟 × 一批 >> 一跳间隔），
# 再加上服务器上还有用户分析与别的定时任务，队列几乎不会真正空 → 每跳都是 queue_busy，
# 池子于是停在 248 只不动。按"份额"限流才既不影响用户、又能持续爬坡。
WARMUP_RESERVE_WORKERS = int(os.getenv("POOL_ANALYSIS_WARMUP_RESERVE_WORKERS", "1") or 1)
# 队列里**用户**的分析排队数超过这个值就直接让路（默认 0：用户一排队，这一跳不补池）
WARMUP_MAX_USER_PENDING = int(os.getenv("POOL_ANALYSIS_WARMUP_MAX_USER_PENDING", "0") or 0)
# 后台自动预热开关与间隔（默认开：这是"公共池全量补全"的驱动器）
WARMUP_ENABLED = (os.getenv("POOL_ANALYSIS_WARMUP_ENABLED", "1") or "1").strip().lower() not in {"0", "false", "no", "off"}

# 只收个股：大盘复盘的伪代码（MARKET 等）不进池
_STOCK_CODE_RE = re.compile(r"^[A-Z]{0,2}\d{4,6}(\.(SH|SZ|BJ))?$|^\d{6}\.(SH|SZ|BJ)$")

# 「最近点开过、但池里还没有报告」的票（新的在前，带时间戳）。预热时排最优先 ——
# 即"用户浏览即预热"：任何账户点开一只没有池报告的票，下一跳预热就优先补上。
# 带时间窗的原因：昨天点过一次、今天早就不关心的票不该长期占着最优先位（默认 2 小时内有效）。
RECENT_MISS_WINDOW_SECONDS = float(os.getenv("POOL_ANALYSIS_MISS_WINDOW_SECONDS", "7200") or 7200)
_RECENT_MISSES: "deque[tuple[str, float]]" = deque(maxlen=300)


def _miss_file_path() -> Path:
    """跨进程的「最近点开过」台账文件。

    为什么要落盘：这份优先级原本只在 API 进程内存里，而公共池预热现在**也在独立进程里跑**
    （见 scripts/pool_report_warmup.py），独立进程的 deque 永远是空的 → "浏览即预热"在那边失效。
    """
    raw = os.getenv("POOL_ANALYSIS_MISS_FILE")
    if raw:
        return Path(raw)
    return Path(__file__).resolve().parents[2] / "data" / "pool_recent_misses.json"


def _load_miss_file() -> Dict[str, float]:
    try:
        import json as _json

        path = _miss_file_path()
        if not path.exists():
            return {}
        data = _json.loads(path.read_text(encoding="utf-8") or "{}")
        if not isinstance(data, dict):
            return {}
        return {str(k).strip().upper(): float(v) for k, v in data.items() if str(k).strip()}
    except Exception:  # noqa: BLE001 - 台账读不到就当没有（不影响主链路）
        return {}


def _save_miss_file(items: Dict[str, float]) -> None:
    try:
        import json as _json

        path = _miss_file_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(_json.dumps(items, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:  # noqa: BLE001
        pass


def _writeback_path() -> Path:
    """写回失败台账（跨进程）：API 进程与独立预热进程都往里记，统计接口一处读。"""
    raw = os.getenv("POOL_ANALYSIS_WRITEBACK_LEDGER")
    if raw:
        return Path(raw)
    return Path(__file__).resolve().parents[2] / "data" / "pool_writeback_failures.json"


def _load_writeback_events() -> List[Dict[str, Any]]:
    try:
        import json as _json
        import time as _time

        path = _writeback_path()
        if not path.exists():
            return []
        data = _json.loads(path.read_text(encoding="utf-8") or "{}")
        events = data.get("events") if isinstance(data, dict) else None
        if not isinstance(events, list):
            return []
        cutoff = _time.time() - 7 * 86400          # 只留一周，文件不会无限长
        out: List[Dict[str, Any]] = []
        for item in events:
            if not isinstance(item, dict) or not item.get("at"):
                continue
            try:
                if float(item["at"]) >= cutoff:
                    out.append(item)
            except (TypeError, ValueError):
                continue
        return out[-100:]
    except Exception:  # noqa: BLE001
        return []


def _load_writeback_success() -> Dict[str, Any]:
    """写回**成功**次数（按小时桶）：失败率的分母（2026-10-17 用户诉求 ②）。"""
    try:
        import json as _json
        import time as _time

        path = _writeback_path()
        if not path.exists():
            return {"count": 0, "hourly": {}}
        data = _json.loads(path.read_text(encoding="utf-8") or "{}")
        raw = data.get("success") if isinstance(data, dict) else None
        if not isinstance(raw, dict):
            return {"count": 0, "hourly": {}}
        cutoff = _time.time() - 7 * 86400
        hourly: Dict[str, int] = {}
        for hour, count in (raw.get("hourly") or {}).items():
            try:
                stamp = datetime.strptime(str(hour), "%Y-%m-%dT%H:00").timestamp()
            except ValueError:
                continue
            if stamp >= cutoff:
                hourly[str(hour)] = int(count or 0)
        return {"count": int(raw.get("count") or 0), "hourly": hourly}
    except Exception:  # noqa: BLE001
        return {"count": 0, "hourly": {}}


def record_writeback_success() -> None:
    """记一次成功的写回（只累加计数，不存明细）—— 给失败率当分母。"""
    try:
        import json as _json

        events = _load_writeback_events()
        success = _load_writeback_success()
        hour = datetime.now().strftime("%Y-%m-%dT%H:00")
        hourly = dict(success.get("hourly") or {})
        hourly[hour] = int(hourly.get(hour) or 0) + 1
        payload = {
            "events": events[-100:],
            "success": {"count": int(success.get("count") or 0) + 1, "hourly": hourly},
        }
        path = _writeback_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(_json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:  # noqa: BLE001 - 记账失败绝不能影响主链路
        pass


def record_writeback_failure(
    *,
    reason: str,
    record_id: Optional[int] = None,
    code: Optional[str] = None,
) -> None:
    """记一次"分析成功但没能写进公共池"（2026-10-17 用户诉求：别只留在 worker 日志里）。

    为什么单独记账：写回失败以前只在 `save_analysis_history` 的 warning 和独立预热的
    `pooled=False` 里可见，用户侧完全看不到；而这类失败会**自愈**（池里仍算过期，
    下一跳会重挑），所以"有多少、最近一次是什么原因"才是要盯的指标。
    """
    try:
        import json as _json
        import time as _time

        events = _load_writeback_events()
        events.append(
            {
                "at": _time.time(),
                "ts": datetime.now().isoformat(timespec="seconds"),
                "reason": str(reason or "unknown")[:200],
                "record": int(record_id) if record_id else None,
                "code": (str(code).strip().upper() or None) if code else None,
            }
        )
        path = _writeback_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        # 保留成功计数（失败率的分母），别把它写没了
        tmp.write_text(
            _json.dumps({"events": events[-100:], "success": _load_writeback_success()}, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(tmp, path)
    except Exception:  # noqa: BLE001 - 记账失败绝不能影响主链路
        pass


def writeback_stats(window_hours: float = 24.0) -> Dict[str, Any]:
    """写回失败统计（统计接口用）：窗口内条数 + 最近一次的原因/记录。"""
    import time as _time

    events = _load_writeback_events()
    success = _load_writeback_success()
    cutoff = _time.time() - max(0.0, float(window_hours)) * 3600
    recent = [e for e in events if float(e.get("at") or 0) >= cutoff]
    last = recent[-1] if recent else (events[-1] if events else None)
    by_reason: Dict[str, int] = {}
    for event in recent:
        key = str(event.get("reason") or "unknown").split(":")[0][:40]
        by_reason[key] = by_reason.get(key, 0) + 1
    # 小时级趋势（用户诉求 ②）：只回 24 个桶，够看"是尖峰还是持续异常"
    hourly: Dict[str, Dict[str, Any]] = {}
    for event in events:
        try:
            hour = datetime.fromtimestamp(float(event.get("at") or 0)).strftime("%Y-%m-%dT%H:00")
        except (TypeError, ValueError, OSError):
            continue
        bucket = hourly.setdefault(hour, {"hour": hour, "total": 0, "by_reason": {}})
        bucket["total"] += 1
        key = str(event.get("reason") or "unknown").split(":")[0][:40]
        bucket["by_reason"][key] = bucket["by_reason"].get(key, 0) + 1
    hourly_series = [hourly[key] for key in sorted(hourly.keys())][-24:]
    # 失败率（用户诉求 ②）：分母 = 窗口内的写回成功次数（同一份台账里记）
    success_in_window = 0
    for hour, count in (success.get("hourly") or {}).items():
        try:
            stamp = datetime.strptime(str(hour), "%Y-%m-%dT%H:00").timestamp()
        except ValueError:
            continue
        if stamp >= cutoff:
            success_in_window += int(count or 0)
    attempts = success_in_window + len(recent)
    rate = (len(recent) / attempts * 100) if attempts else 0.0
    threshold = int(os.getenv("POOL_WRITEBACK_ALERT_THRESHOLD", "3") or 3)
    return {
        "window_hours": float(window_hours),
        "failed_in_window": len(recent),
        "failed_all_time": len(events),
        "success_in_window": success_in_window,
        "attempts_in_window": attempts,
        "failure_rate_pct": round(rate, 1),
        # 按原因分组（2026-10-17 用户诉求 ②）：一眼看出是"详情构造挂了"还是"只是写池偶发"
        "by_reason": dict(sorted(by_reason.items(), key=lambda item: item[1], reverse=True)),
        "hourly": hourly_series,
        "alert_threshold": threshold,
        "alerting": len(recent) > threshold,
        "last_failure_at": (last or {}).get("ts"),
        "last_failure_reason": (last or {}).get("reason"),
        "last_failure_code": (last or {}).get("code"),
        "last_failure_record": (last or {}).get("record"),
    }


def note_pool_miss(stock_code: str) -> None:
    """记录一次"池里没有"的点击（由 /pool/analysis 的未命中分支调用）。"""
    code = str(stock_code or "").strip().upper()
    if not code:
        return
    try:
        import time as _time

        for item in list(_RECENT_MISSES):
            if item[0] == code:
                _RECENT_MISSES.remove(item)
        _RECENT_MISSES.appendleft((code, _time.time()))
        # 落盘一份给独立进程（只留窗口内的，文件不会无限长）
        now = _time.time()
        window = RECENT_MISS_WINDOW_SECONDS
        merged = {
            k: v for k, v in _load_miss_file().items()
            if window <= 0 or now - v <= window
        }
        merged[code] = now
        _save_miss_file(merged)
    except Exception:  # noqa: BLE001 - 记录失败无副作用
        pass


def recent_miss_codes(limit: int = 60, window_seconds: Optional[float] = None) -> List[str]:
    """最近点开过但池里没有的票（按点击新鲜度排序，只取时间窗内的）。"""
    import time as _time

    window = RECENT_MISS_WINDOW_SECONDS if window_seconds is None else float(window_seconds)
    now = _time.time()
    # 内存（本进程刚点的）+ 落盘台账（别的进程点的，比如独立预热进程）合并，按新鲜度排序
    merged: Dict[str, float] = {}
    for code, ts in _load_miss_file().items():
        merged[code] = float(ts)
    for code, ts in list(_RECENT_MISSES):
        merged[code] = max(float(ts), merged.get(code, 0.0))
    fresh = [
        (code, ts) for code, ts in merged.items()
        if window <= 0 or now - ts <= window
    ]
    fresh.sort(key=lambda item: item[1], reverse=True)
    return [code for code, _ts in fresh[: max(1, int(limit))]]


def derive_action_fields(payload: Dict[str, Any]) -> Dict[str, Any]:
    """给池 payload 补一份 action / action_label（**卡面一致性**，2026-10-17 用户诉求）。

    为什么需要：本账户「个股栏」的卡片走 ``/history/stocks``，那里会在 action 缺失时
    **从 advice 文本反推**（``build_action_fields(..., align_with_score=True)``）；
    而历史详情（池 payload 就是它）只带记录里显式写过的 action —— 于是池卡片经常没有
    动作徽章，和本账户记录长得不一样。写池时补一次同样的解析，两边就一致了。

    只在**原本为空**时补：已有值一律不动（不做"按分数纠偏"，避免悄悄改掉模型给的结论）。
    """
    summary = payload.get("summary")
    if not isinstance(summary, dict) or summary.get("action"):
        return payload
    try:
        from src.report_language import normalize_report_language
        from src.schemas.decision_action import build_display_action_fields
        from src.utils.data_processing import extract_guardrail_reason

        meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
        details = payload.get("details") if isinstance(payload.get("details"), dict) else {}
        raw_result = details.get("raw_result") if isinstance(details.get("raw_result"), dict) else None
        # 与本账户「个股栏」共用同一个入口（文本判定 + 情绪分兜底）→ 两边徽章口径一致
        fields = build_display_action_fields(
            operation_advice=summary.get("operation_advice"),
            explicit_action=summary.get("action"),
            report_type=meta.get("report_type"),
            report_language=normalize_report_language(meta.get("report_language")),
            sentiment_score=summary.get("sentiment_score"),
            guardrail_reason=extract_guardrail_reason(raw_result) if raw_result else None,
        )
        if not fields.get("action"):
            return payload
        enriched = dict(payload)
        enriched["summary"] = {
            **summary,
            "action": fields["action"],
            "action_label": fields.get("action_label"),
        }
        return enriched
    except Exception as exc:  # noqa: BLE001 - 补徽章失败不该影响写池
        logger.info("[pool] action 派生失败（保持原样）: %s", exc)
        return payload


def cache_report_from_history(
    record_id: int,
    *,
    source: str = "user",
    db_manager: Optional[DatabaseManager] = None,
) -> bool:
    """把一条分析记录写回公共池（payload 与该用户 ``/history/{id}`` 详情完全同构）。

    失败只记日志：写池是"锦上添花"，绝不能影响分析主链路。
    """
    rid = int(record_id or 0)
    if rid <= 0:
        return False
    try:
        # 复用 `/api/v1/history/{id}` 的**同一个构造函数**：meta/summary/strategy/details
        # 都是端点层拼出来的，直接调 HistoryService 拿到的是数据库层扁平结构（meta 为空）——
        # 2026-10-16 首版就是这么静默失败的。这里调用端点函数，保证池里的 payload 与
        # 前端 `historyApi.getDetail()` 拿到的一模一样（后续 toCamelCase 也一致）。
        from api.v1.endpoints.history import get_history_detail

        user_db = db_manager or DatabaseManager.get_instance()
        report = get_history_detail(str(rid), db_manager=user_db)
        if report is None:
            logger.warning("[pool] 详情为空，跳过写回 record=%s", rid)
            record_writeback_failure(reason="detail_empty", record_id=rid)
            return False
        payload = report.model_dump() if hasattr(report, "model_dump") else dict(report)
        meta = payload.get("meta") or {}
        code = str(meta.get("stock_code") or meta.get("stockCode") or "").strip()
        if not code or not _STOCK_CODE_RE.match(code.upper()):
            logger.info("[pool] 跳过非个股记录 record=%s code=%r", rid, code)
            return False
        # 关键：原始记录 id 属于**别的账户的库**，前端拿到会去查本账户的
        # /history/{id}/diagnostics|news（必然 404）。把 id 归零并另存来源 id 备查。
        meta = dict(meta)
        meta["pool_source_record_id"] = meta.get("id")
        meta["id"] = 0
        payload["meta"] = meta
        # 卡面一致：补一份 action（见 derive_action_fields 的说明）
        payload = derive_action_fields(payload)
        written = DatabaseManager.get_global_instance().upsert_pool_analysis(
            code,
            payload,
            stock_name=str(meta.get("stock_name") or meta.get("stockName") or ""),
            model=str(meta.get("model_used") or meta.get("modelUsed") or ""),
            source=source,
            report_id=rid,
        )
        if not written:
            record_writeback_failure(reason="upsert_false", record_id=rid, code=code)
        else:
            record_writeback_success()
        return bool(written)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[pool] 报告写回公共池失败 record=%s: %s", record_id, exc)
        record_writeback_failure(
            reason=f"{type(exc).__name__}: {str(exc)[:150]}",
            record_id=record_id,
        )
        return False


def backfill_action_fields(limit: int = 300) -> Dict[str, Any]:
    """给历史池条目补 action（一次性维护口，可重复跑）。

    只动 payload、保留 generated_at：这是"修补卡面"，不是"重跑报告"。
    """
    import json as _json

    db = DatabaseManager.get_global_instance()
    rows = db.pool_rows_missing_action(limit=limit)
    updated = skipped = failed = 0
    for code, raw in rows:
        try:
            payload = _json.loads(raw or "{}")
        except Exception:  # noqa: BLE001
            failed += 1
            continue
        enriched = derive_action_fields(payload)
        if enriched is payload:
            skipped += 1
            continue
        if db.update_pool_analysis_payload(code, enriched):
            updated += 1
        else:
            failed += 1
    result = {"ok": True, "scanned": len(rows), "updated": updated, "skipped": skipped, "failed": failed}
    logger.info("[pool] action 回填：%s", result)
    return result


def get_pool_report(stock_code: str) -> Optional[Dict[str, Any]]:
    """读公共池报告；顺带给出"多旧"（前端用来决定要不要提示更新）。"""
    row = DatabaseManager.get_global_instance().get_pool_analysis(stock_code)
    if not row:
        return None
    generated_at = row.get("generated_at")
    age_seconds: Optional[int] = None
    if generated_at:
        try:
            age_seconds = int((datetime.now() - datetime.fromisoformat(generated_at)).total_seconds())
        except Exception:  # noqa: BLE001
            age_seconds = None
    row["age_seconds"] = age_seconds
    row["stale"] = bool(age_seconds is None or age_seconds > DEFAULT_MAX_AGE_HOURS * 3600)
    return row


def pool_stats() -> Dict[str, Any]:
    """池覆盖情况（预热进度/新鲜度）。"""
    stats = DatabaseManager.get_global_instance().pool_analysis_stats()
    stats["max_age_hours"] = DEFAULT_MAX_AGE_HOURS
    coverage = _coverage_snapshot()
    stats["universe_size"] = coverage["universe_size"]
    # 三个口径都给（前端按需展示，避免"分子分母不同源"越描越糊）：
    #   total         池表行数（原样，其它调用方还在用）
    #   distinct_total 去后缀去重后的池内只数
    #   matched_total  其中**属于本次台账样本**的只数 —— 覆盖率只用它算
    stats["distinct_total"] = coverage["distinct_total"]
    stats["matched_total"] = coverage["matched_total"]
    stats["outside_sample"] = coverage["outside_sample"]
    stats["coverage_pct"] = coverage["coverage_pct"]
    # 最近"点开却没有"的票数（下一跳预热会优先补它们）
    stats["recent_misses"] = len(_RECENT_MISSES)
    # 爬坡观察口：这一跳的预算怎么算出来的（谁在占 worker、池子还能占几个）
    stats["warmup_batch"] = DEFAULT_WARMUP_BATCH
    stats["miss_window_seconds"] = RECENT_MISS_WINDOW_SECONDS
    # 写回失败可见性（用户 2026-10-17 诉求）：以前只在 warning / worker 的 pooled=False 里
    stats["writeback"] = writeback_stats()
    # 「按优先级取 N」开关状态（用户诉求 ④：覆盖率到 20% 自动打开）
    stats["bar_priority"] = bar_priority_status()
    stats["queue"] = queue_warmup_snapshot(_safe_task_queue())
    return stats


def _safe_task_queue() -> Optional[Any]:
    """拿任务队列单例；拿不到就返回 None（统计接口不该因为队列异常而 500）。"""
    try:
        from src.services.task_queue import get_task_queue

        return get_task_queue()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[pool] 读取任务队列失败: %s", exc)
        return None


def pool_bar_items(
    limit: int = 120,
    keyword: Optional[str] = None,
    codes: Optional[List[str]] = None,
    priority: bool = False,
) -> Dict[str, Any]:
    """公共池里的个股（「个股栏」用），形状对齐 ``GET /history/stocks`` 的 items。

    为什么要有这一条（2026-10-16 用户诉求）：点开一只池里的票能在右边看到报告，
    但左边「个股栏」还是本账户历史 —— 用户对不上号。这里把池子本身当列表源，
    前端按代码合并（本账户记录优先，池报告只补"本账户没有的"）。

    ``codes``：本账户**看过的池报告**（前端本地台账），作为第二路来源一起取回 ——
    池子长大后"最新 N 只"窗口装不下看过的老条目（2026-10-17 用户诉求 ④）。

    ``priority=True``：再并上"预热优先级头"（榜单 → 选股成果 → 自选 → 最近点开过），
    即"**按榜单/价值优先级取 N**"那条路（默认关闭，等覆盖率上来再开，见用户诉求 ④）。
    """
    merged_codes = list(codes or [])
    if priority:
        for code in priority_head_codes():
            if code not in merged_codes:
                merged_codes.append(code)
    rows = DatabaseManager.get_global_instance().list_pool_analysis(limit=limit, codes=merged_codes)
    needle = str(keyword or "").strip().lower()
    items: List[Dict[str, Any]] = []
    for row in rows:
        code = str(row.get("stock_code") or "").strip()
        name = str(row.get("stock_name") or "").strip()
        if needle and needle not in code.lower() and needle not in name.lower():
            continue
        items.append(
            {
                # 池行 id 取负：个股栏里 id 恒为正（本账户历史记录主键），
                # 负数天然分区，前端一眼就能看出"这条不是我的记录，点开要走池读取"
                "id": -int(row.get("pool_id") or 0),
                "pool_id": int(row.get("pool_id") or 0),
                "stock_code": code,
                "stock_name": name,
                "report_type": row.get("report_type"),
                "sentiment_score": row.get("sentiment_score"),
                "operation_advice": row.get("operation_advice"),
                "action": row.get("action"),
                "action_label": row.get("action_label"),
                "analysis_count": 1,
                "last_analysis_time": row.get("generated_at"),
                "model_used": row.get("model"),
                # 与 /history/stocks 的卡面字段对齐（缺了它池卡片上会少一个「市场阶段」角标）
                "market_phase_summary": row.get("market_phase_summary"),
                "pool_source": row.get("source"),
            }
        )
    return {"total": len(items), "items": items}


def _latest_records(db: Any, limit: int) -> List[Any]:
    """某个库里最近的分析记录（只取主键/代码/时间，避免拉正文）。"""
    from src.storage import AnalysisHistory

    with db.get_session() as session:
        return (
            session.query(AnalysisHistory.id, AnalysisHistory.code, AnalysisHistory.created_at)
            .filter(AnalysisHistory.code.isnot(None), AnalysisHistory.code != "MARKET")
            .order_by(AnalysisHistory.created_at.desc(), AnalysisHistory.id.desc())
            .limit(int(limit))
            .all()
        )


def _user_db_targets() -> List[tuple[str, Any]]:
    """全局库 + 每个用户库（用户库按 `<user_data_dir>/user_<id>.db` 约定枚举）。"""
    targets: List[tuple[str, Any]] = [("global", DatabaseManager.get_global_instance())]
    try:
        from src.stock_platform.user_data import _user_data_dir

        for path in sorted(_user_data_dir().glob("user_*.db")):
            try:
                uid = int(path.stem.split("_")[-1])
            except ValueError:
                continue
            try:
                targets.append((f"user_{uid}", DatabaseManager.for_user(uid)))
            except Exception as exc:  # noqa: BLE001
                logger.warning("[pool] 打开用户库失败 %s: %s", path, exc)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[pool] 枚举用户库失败: %s", exc)
    return targets


def backfill_from_existing(*, max_codes: int = 400, per_db_limit: int = 400) -> Dict[str, Any]:
    """把**各用户库 / 全局库里已经有的**分析搬进公共池（每只票只搬最新一条）。

    这是"用户中已经有的先移到公共池"的落地：不用等重新分析，历史报告直接进池，
    其它账户点开同一只票立刻就能看。
    """
    cap = max(1, int(max_codes))
    written = 0
    scanned = 0
    skipped = 0
    seen: set[str] = set()
    per_db: List[Dict[str, Any]] = []
    for label, db in _user_db_targets():
        try:
            rows = _latest_records(db, per_db_limit)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[pool] 读取 %s 的历史失败: %s", label, exc)
            per_db.append({"db": label, "error": str(exc)[:120]})
            continue
        db_written = 0
        for rid, code, _created in rows:
            scanned += 1
            key = str(code or "").strip().upper()
            if not key or key in seen:
                skipped += 1
                continue
            if written >= cap:
                break
            if cache_report_from_history(int(rid), source="backfill", db_manager=db):
                seen.add(key)
                written += 1
                db_written += 1
            else:
                skipped += 1
        per_db.append({"db": label, "records": len(rows), "written": db_written})
        if written >= cap:
            break
    result = {
        "ok": True,
        "written": written,
        "scanned": scanned,
        "skipped": skipped,
        "capped_at": cap,
        "per_db": per_db,
    }
    logger.info("[pool] 回填完成：写入 %d 只（扫描 %d 条）", written, scanned)
    return result


def _ledger_stock_code_glob() -> str:
    """台账候选池的代码形态：与「四价强弱榜」共用同一条规则（指数代码不算候选）。"""
    try:
        from src.services.ledger_four_price_rank import STOCK_CODE_GLOB

        return STOCK_CODE_GLOB
    except Exception:  # noqa: BLE001 - 拿不到就退回同一条字面量，行为不变
        return "[0-9][0-9][0-9][0-9][0-9][0-9]"


def _ledger_universe_codes() -> List[str]:
    """候选池：四价台账最新目标日的全部代码（就是"公共池"里那批样本）。"""
    try:
        from src.services.kronos.next_day_ledger import ledger_db_path

        path = os.getenv("KRONOS_NEXT_DAY_LEDGER_PATH") or str(ledger_db_path())
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            row = conn.execute(
                "SELECT target_date FROM next_day_forecasts ORDER BY target_date DESC LIMIT 1"
            ).fetchone()
            if not row:
                return []
            rows = conn.execute(
                """SELECT DISTINCT stock_code FROM next_day_forecasts
                   WHERE target_date = ? AND unavailable_reason IS NULL
                     AND anchor_close > 0 AND pred_close > 0
                     AND stock_code GLOB ?""",
                (row[0], _ledger_stock_code_glob()),
            ).fetchall()
        finally:
            conn.close()
        return [str(r[0]).strip().upper() for r in rows if r and r[0]]
    except Exception as exc:  # noqa: BLE001
        logger.warning("[pool] 读取台账候选池失败: %s", exc)
        return []


# 台账全量只数缓存（10 分钟）：/pool/analysis/stats 每次都要算覆盖率，别每次都扫 5 千行
_UNIVERSE_CACHE: Dict[str, Any] = {"at": 0.0, "size": 0, "codes": []}


def _priority_head_path() -> Path:
    """预热优先级头（独立进程每跳刷新）—— 给"按榜单/价值优先级取 N"用（用户诉求 ④）。"""
    raw = os.getenv("POOL_ANALYSIS_PRIORITY_FILE")
    if raw:
        return Path(raw)
    return Path(__file__).resolve().parents[2] / "data" / "pool_priority_codes.json"


def save_priority_head(codes: List[str], *, limit: int = 200) -> Dict[str, Any]:
    """把本轮预热的优先级顺序落盘（只留头部，供列表接口"按优先级取 N"）。"""
    head = [str(c).strip().upper() for c in (codes or []) if str(c or "").strip()][: max(1, int(limit))]
    payload = {
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "count": len(head),
        "codes": head,
    }
    try:
        path = _priority_head_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except Exception as exc:  # noqa: BLE001 - 落盘失败不影响预热
        logger.info("[pool] 优先级头落盘失败（忽略）: %s", exc)
    return payload


def priority_head_codes(limit: int = 200) -> List[str]:
    """读预热优先级头（列表接口用）；没有/读坏了就返回空表（调用方退回"最新 N 只"）。"""
    try:
        path = _priority_head_path()
        if not path.exists():
            return []
        data = json.loads(path.read_text(encoding="utf-8") or "{}")
        codes = data.get("codes") if isinstance(data, dict) else None
        if not isinstance(codes, list):
            return []
        return [str(c).strip().upper() for c in codes if str(c or "").strip()][: max(1, int(limit))]
    except Exception:  # noqa: BLE001
        return []


def bar_priority_enabled() -> bool:
    """个股栏是否"按榜单/价值优先级取 N"（用户诉求 ④）。

    两种打开方式：
      1. `.env: POOL_BAR_PRIORITY_ENABLED=1` —— 手动强制开；
      2. **覆盖率自动开关**：池覆盖 ≥ ``POOL_BAR_PRIORITY_MIN_COVERAGE``（默认 20%）时自动打开
         （2026-10-17 用户诉求 ④ 的原话就是"覆盖率到 20% 时打开"，这里让它自己到点就开）。
    默认关的原因：覆盖率低的时候优先级头里绝大多数代码池里没有报告，开了只会白搭请求。
    """
    raw = (os.getenv("POOL_BAR_PRIORITY_ENABLED", "") or "").strip().lower()
    if raw in {"0", "false", "no", "off"}:
        return False
    if raw in {"1", "true", "yes", "on"}:
        return True
    return bool(bar_priority_status()["enabled"])


def bar_priority_status() -> Dict[str, Any]:
    """给 stats 看的开关状态：手动/自动、当前覆盖率、阈值。"""
    raw = (os.getenv("POOL_BAR_PRIORITY_ENABLED", "") or "").strip().lower()
    try:
        threshold = float(os.getenv("POOL_BAR_PRIORITY_MIN_COVERAGE", "20") or 20)
    except ValueError:
        threshold = 20.0
    coverage = 0.0
    total = 0
    universe = 0
    try:
        # 直接用底层的计数查询：**不能**调 pool_stats()（它会回头问本函数 → 递归）
        snapshot = _coverage_snapshot()
        coverage = float(snapshot["coverage_pct"] or 0.0)
        # 分子是"能与候选池对上"的池内只数（去后缀去重后），不是池表行数：
        # 旧口径把带 .SZ 后缀的回填行和重复行都算进去，覆盖率会虚高。
        total = int(snapshot["matched_total"] or 0)
        universe = int(snapshot["universe_size"] or 0)
    except Exception:  # noqa: BLE001
        coverage = 0.0
    if raw in {"1", "true", "yes", "on"}:
        mode = "env_on"
        enabled = True
    elif raw in {"0", "false", "no", "off"}:
        mode = "env_off"
        enabled = False
    else:
        mode = "auto"
        # 注意：这里**不能**回头调 bar_priority_enabled()（它会再调本函数 → 递归）
        enabled = coverage >= threshold
    return {
        "mode": mode,
        "coverage_pct": coverage,
        "threshold_pct": threshold,
        "enabled": enabled,
        # 留痕用（用户诉求 ③）：把分母也带上，才能解释"覆盖率为什么在那天跨过阈值"
        "pool_total": total,
        "universe_size": universe,
    }


def _cached_universe_codes() -> List[str]:
    """候选池代码（台账最新目标日的可用标的），进程内缓存 10 分钟。

    覆盖率要用它跟池内代码求交集，所以这里缓存的是**代码本身**（不只个数）；
    ``_UNIVERSE_CACHE["at"]`` 仍是失效判据，单测里把它置 0 即可强制重算。
    """
    import time as _time

    now = _time.time()
    if _UNIVERSE_CACHE["codes"] and now - float(_UNIVERSE_CACHE["at"]) < 600:
        return list(_UNIVERSE_CACHE["codes"])
    codes = _ledger_universe_codes()
    _UNIVERSE_CACHE["at"] = now
    _UNIVERSE_CACHE["codes"] = codes
    _UNIVERSE_CACHE["size"] = len(codes)
    return list(codes)


def _cached_universe_size() -> int:
    return len(_cached_universe_codes())


def _coverage_snapshot() -> Dict[str, Any]:
    """池覆盖率的口径账（唯一算一次，``pool_stats`` 与 ``bar_priority_status`` 共用）。

    口径（2026-10-17 修正）：**去后缀去重后的池内代码 ∩ 台账候选池 / 候选池**。
    旧口径是"池表行数 / 候选池"，把带 `.SZ` 后缀的历史回填行和同一只票的重复行都算进分子，
    覆盖率会虚高（线上实测 284 行 → 实际只有 279 只落在样本里，其中还有 10 对重复）。
    """
    manager = DatabaseManager.get_global_instance()
    universe = set(_cached_universe_codes())
    try:
        keys = set(manager.pool_analysis_code_keys())
    except Exception as exc:  # noqa: BLE001 - 覆盖率算不出来不该影响接口
        logger.warning("[pool] 读取池内代码失败: %s", exc)
        keys = set()
    matched = keys & universe
    return {
        "universe_size": len(universe),
        "distinct_total": len(keys),
        "matched_total": len(matched),
        "outside_sample": len(keys) - len(matched),
        "coverage_pct": round(len(matched) / len(universe) * 100, 1) if universe else None,
    }


def _four_price_rank_codes(limit: int = 60) -> List[str]:
    """优先级 1：四价强弱榜（涨幅前 N + 跌幅前 N）—— 用户在榜单上最可能点开这些。"""
    try:
        from src.services.ledger_four_price_rank import rank as rank_four_price

        board = rank_four_price(limit=max(1, int(limit)))
        codes = [
            str(item.get("stock_code") or "").strip().upper()
            for item in (board.get("gainers") or []) + (board.get("losers") or [])
        ]
        return [c for c in codes if c]
    except Exception as exc:  # noqa: BLE001
        logger.warning("[pool] 读取榜单候选失败: %s", exc)
        return []


def _screening_codes(limit: int = 60) -> List[str]:
    """优先级 2：选股成果（最近一次**已完成**筛选任务的 final_stocks）。

    筛选结果在 MongoDB 的 ``screening_tasks``（跨用户共享），这里在新事件循环里同步取一次。
    """
    try:
        import asyncio

        async def _fetch() -> List[str]:
            from src.agent_core.managers import mongo_manager

            cursor = (
                mongo_manager.db["screening_tasks"]
                .find({"status": "completed"}, {"final_stocks": 1, "completed_at": 1})
                .sort("completed_at", -1)
                .limit(3)
            )
            docs = await cursor.to_list(length=3)
            codes: List[str] = []
            for doc in docs:
                for item in doc.get("final_stocks") or []:
                    code = str(item.get("code") or "").strip().upper()
                    if code and code not in codes:
                        codes.append(code)
                    if len(codes) >= limit:
                        return codes
            return codes

        return asyncio.run(_fetch())
    except Exception as exc:  # noqa: BLE001
        logger.warning("[pool] 读取选股成果候选失败: %s", exc)
        return []


def _watched_codes(limit: int = 120) -> List[str]:
    """优先级 3：自选 / 留存（本地库）—— 用户明确关注过的票。"""
    try:
        from src.storage import StockWatchlist, TrackedPrediction

        db = DatabaseManager.get_global_instance()
        codes: List[str] = []
        with db.get_session() as session:
            for (value,) in session.query(TrackedPrediction.code).limit(limit).all():
                code = str(value or "").strip().upper()
                if code and code not in codes:
                    codes.append(code)
            for (value,) in session.query(StockWatchlist.symbol).limit(limit).all():
                code = str(value or "").strip().upper()
                if code and code not in codes:
                    codes.append(code)
        return codes
    except Exception as exc:  # noqa: BLE001
        logger.warning("[pool] 读取自选/留存候选失败: %s", exc)
        return []


def warmup_priority_codes(rank_limit: int = 60) -> List[str]:
    """预热候选的**优先级顺序**：榜单 → 选股成果 → 自选/留存 → 台账其余样本。

    为什么排序：队列一轮只能补一小批，先铺"用户最可能点开的票"，
    点开即有的命中率提升最快；台账其余样本作为兜底继续滚动补全。
    """
    ordered: List[str] = []
    for group in (
        recent_miss_codes(),      # 优先级 0：刚刚有人点开过、池里还没有 —— 浏览即预热
        _four_price_rank_codes(rank_limit),
        _screening_codes(),
        _watched_codes(),
        _ledger_universe_codes(),
    ):
        for code in group:
            if code and code not in ordered:
                ordered.append(code)
    return ordered


def submit_warmup(
    *,
    codes: Optional[List[str]] = None,
    limit: int = DEFAULT_WARMUP_BATCH,
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
    analysis_phase: str = "auto",
    notify: bool = False,
    # 注意：selection_source 受白名单校验（manual/autocomplete/import/image），
    # 溯源改用 query_source='pool_warmup'（见下面 submit_tasks_batch 调用）
    selection_source: str = "manual",
    force: bool = False,
) -> Dict[str, Any]:
    """把"池里没有 / 已过期"的代码提交深度分析（后台跑，接口不等待）。

    - 候选来自 ``codes``（显式指定）或四价台账最新目标日的全量样本（默认）；
    - 已新鲜（< ``max_age_hours``）的直接跳过，避免重复烧模型；
    - 每轮最多提交 ``limit`` 只，**并且**受队列预算约束：池子最多占
      ``max_workers - WARMUP_RESERVE_WORKERS`` 个 worker，用户一排队就让路；
    - 预算不足时**在算候选之前就返回**：建候选列表要读台账/榜单/Mongo，
      一跳没必要为"反正也提交不了"付这笔开销。
    - ``force=True``（运维手动预热用）绕过预算闸，只按 ``limit`` 提交。
    """
    batch = max(1, min(int(limit or DEFAULT_WARMUP_BATCH), 500))
    explicit = [str(c).strip().upper() for c in (codes or []) if str(c or "").strip()]

    queue = _safe_task_queue()
    snapshot = queue_warmup_snapshot(queue) if queue is not None else {"budget": 0, "reason": "queue_unavailable"}
    budget = batch if force else min(batch, int(snapshot.get("budget") or 0))
    if budget <= 0:
        reason = snapshot.get("reason")
        if reason == "user_waiting":
            message = "队列里有用户分析在排队，本跳让路"
        elif reason == "queue_not_idle":
            message = "队列里还有任务在跑（单 worker 机器只在队列真空时借一次），本跳让路"
        else:
            message = "池子已占满自己的 worker 份额（永远留一个给用户），等下一跳"
        return {
            "ok": True,
            "skipped": reason or "no_budget",
            "submitted": 0,
            "queue": snapshot,
            "message": message,
        }

    if not explicit:
        # 显式指定 codes 时按用户给的顺序；否则走优先级（最近点开 → 榜单 → 选股成果 → 自选 → 台账其余）
        universe = warmup_priority_codes()
    else:
        universe = explicit
    if not universe:
        return {"ok": False, "message": "候选池为空（台账不可用且未显式指定 codes）", "submitted": 0}

    global_db = DatabaseManager.get_global_instance()
    stale = global_db.pool_analysis_stale_codes(universe, max_age_hours)
    picked = stale[:budget]
    if not picked:
        return {
            "ok": True,
            "universe": len(universe),
            "stale": 0,
            "submitted": 0,
            "queue": snapshot,
            "message": "候选池内都还新鲜，无需预热",
        }

    accepted, duplicate_errors = queue.submit_tasks_batch(
        stock_codes=picked,
        analysis_phase=analysis_phase,
        notify=notify,
        selection_source=selection_source,
        query_source="pool_warmup",
    )
    result = {
        "ok": True,
        "universe": len(universe),
        "stale": len(stale),
        "submitted": len(accepted),
        "duplicates": len(duplicate_errors),
        "remaining_stale": max(0, len(stale) - len(accepted)),
        "sample": picked[:5],
        "queue": snapshot,
    }
    logger.info(
        "[pool] 预热提交 %d 只（候选 %d / 过期 %d / 重复 %d / 池占 %d 用户排队 %d 预算 %d）",
        result["submitted"], result["universe"], result["stale"], result["duplicates"],
        int(snapshot.get("pool_pending") or 0) + int(snapshot.get("pool_processing") or 0),
        int(snapshot.get("user_pending") or 0),
        budget,
    )
    return result


def queue_warmup_snapshot(queue: Optional[Any]) -> Dict[str, Any]:
    """队列里"谁在占位"：把池子自己的任务与用户任务分开数，算出这一跳的补池预算。

    2026-10-17 线上实测（这是池子爬不动的**第二个**根因）：老闸门要求
    ``pending + processing == 0`` 才补池 —— 池子上一跳提交的那批任务自己就把闸门焊死了
    （单只 5~10 分钟 × 一批 10~20 只，远大于 900s 一跳），日志里每跳都是 ``queue_busy``。
    再加上服务器上永远有用户分析和别的定时任务，队列几乎不会真正空。

    新规则：
      · 池子最多占 ``max_workers - WARMUP_RESERVE_WORKERS`` 个位子（默认留 1 个给用户）；
      · 只要**用户**还有分析在排队（> ``WARMUP_MAX_USER_PENDING``，默认 0），这一跳完全不补；
      · 已经在跑的用户任务不算排队，不为此停摆（停也拦不住，它已经在占 worker 了）。
      · **单 worker 机器**（线上 `.env: MAX_WORKERS=1`）没有份额可让：只在队列真空时借 1 只，
        借完即还（下一跳重新判）。这类机器上池子只能靠"空场"爬坡；要更快得加 worker
        或把 `POOL_ANALYSIS_WARMUP_RESERVE_WORKERS` 设为 0（池子常驻占位、用户排队更久）。
    """
    try:
        workers = int(getattr(queue, "max_workers", 0) or 0) or 3
    except Exception:  # noqa: BLE001
        workers = 3
    cap = max(0, workers - max(0, int(WARMUP_RESERVE_WORKERS)))
    snapshot: Dict[str, Any] = {
        "max_workers": workers,
        "pool_cap": cap,
        "idle_only": cap <= 0,
        "user_pending": 0,
        "user_processing": 0,
        "pool_pending": 0,
        "pool_processing": 0,
        "budget": 0,
        "reason": None,
    }
    if queue is None:
        snapshot["reason"] = "queue_unavailable"
        return snapshot
    try:
        tasks = queue.list_pending_tasks()
    except Exception as exc:  # noqa: BLE001 - 读不到队列状态就保守跳过
        logger.warning("[pool] 读取队列状态失败，本跳不补池: %s", exc)
        snapshot["reason"] = "queue_unavailable"
        return snapshot

    for task in tasks or []:
        status = str(getattr(getattr(task, "status", None), "value", getattr(task, "status", "")) or "").lower()
        if status not in ("pending", "processing"):
            continue
        is_pool = str(getattr(task, "query_source", "") or "").lower() == "pool_warmup"
        key = ("pool_" if is_pool else "user_") + status
        snapshot[key] += 1

    snapshot["pool_busy"] = snapshot["pool_pending"] + snapshot["pool_processing"]
    if snapshot["user_pending"] > max(0, int(WARMUP_MAX_USER_PENDING)):
        snapshot["reason"] = "user_waiting"
    elif cap <= 0:
        # 没有可让的份额（单 worker 机器）：只在"队列真空"时借一次，
        # 借到的这只跑完，下一跳再重新判 —— 用户排队/在跑时一律不补。
        idle = snapshot["pool_busy"] == 0 and snapshot["user_processing"] == 0
        snapshot["budget"] = 1 if idle else 0
        snapshot["reason"] = None if idle else "queue_not_idle"
    else:
        snapshot["budget"] = max(0, cap - snapshot["pool_busy"])
        if snapshot["budget"] <= 0:
            snapshot["reason"] = "pool_full"
    return snapshot


def scheduler_tick() -> Dict[str, Any]:
    """后台定时器的一跳：按"池子份额"补池（用户一排队就让路，见 queue_warmup_snapshot）。"""
    if not WARMUP_ENABLED:
        return {"ok": True, "skipped": "disabled"}
    return submit_warmup(limit=DEFAULT_WARMUP_BATCH)


def warmup_interval_seconds() -> float:
    """后台自动预热的间隔（0 = 关闭）。"""
    try:
        return float(os.getenv("POOL_ANALYSIS_WARMUP_INTERVAL_SECONDS", "900") or 0)
    except (TypeError, ValueError):
        return 900.0


def start_background_scheduler(*, initial_delay_seconds: float = 120.0) -> Optional[Any]:
    """启动"公共池滚动预热"后台线程（与 PreMarket / NewStock 调度同一风格）。

    - 启动后先等 ``initial_delay_seconds``（别和服务启动抢资源），之后每
      ``POOL_ANALYSIS_WARMUP_INTERVAL_SECONDS``（默认 900s）跑一跳；
    - 每跳都走 ``scheduler_tick()``：池子最多占 ``max_workers-1`` 个 worker（永远给用户留一个），
      用户有分析在排队就整跳让路 —— 绝不把用户的分析排到预热任务后面；
    - 返回线程对象（便于测试/关闭）；``POOL_ANALYSIS_WARMUP_ENABLED=0`` 或间隔 0 时不启动。
    """
    if not WARMUP_ENABLED:
        logger.info("[pool] 自动预热已关闭（POOL_ANALYSIS_WARMUP_ENABLED=0）")
        return None
    interval = warmup_interval_seconds()
    if interval <= 0:
        logger.info("[pool] 自动预热间隔为 0，未启动定时器")
        return None
    import threading
    import time as _time

    def _loop() -> None:
        _time.sleep(max(5.0, float(initial_delay_seconds)))
        while True:
            try:
                result = scheduler_tick()
                logger.info(
                    "[pool] 预热一跳：%s",
                    {k: result.get(k) for k in ("submitted", "skipped", "stale", "universe", "queue")},
                )
            except Exception as exc:  # noqa: BLE001 - 定时器绝不因单次失败退出
                logger.warning("[pool] 预热失败（下一跳重试）: %s", exc)
            _time.sleep(interval)

    thread = threading.Thread(target=_loop, daemon=True, name="pool-analysis-warmup")
    thread.start()
    logger.info("[pool] 公共池滚动预热已启动（每 %.0fs 一跳，队列忙则跳过）", interval)
    return thread
