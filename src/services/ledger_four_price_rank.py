# -*- coding: utf-8 -*-
"""「四价强弱榜」：从生产台账里挑出四价最优涨幅 / 最差跌幅的标的（只读）。

口径（写死在这里，避免前端另算一套）
    · 数据源：`data/kronos_next_day_ledger.db → next_day_forecasts`（**只读**，与全量四价同源）；
    · 目标交易日：默认取**最近一个达到全市场覆盖**的批次（见 `_resolve_target_date`），
      跳过盘中监控写入的小批次；可显式指定，用于回看；
    · 同一只票可能有多次写入（盘中重算）→ **每只票只取 `MAX(predicted_at)` 那一行**，
      避免拿旧批次的价格去排名；
    · 涨幅 = `(pred_close − anchor_close) / anchor_close × 100`（用**已校准**的 pred_close）；
    · 过滤：`anchor_close > 0`、`pred_close > 0`、`unavailable_reason IS NULL`；
    · 再剔除 `actual_quality_reason` 非空的行：回填阶段已判定「真实值与预测不同口径」
      （除权/行情错位，见 `next_day_ledger._is_quality_excluded`），其 dev_* 不是预测误差，
      留在榜面/导出里会误导事后核验；
    · 输出：涨幅前 N 与跌幅前 N（默认 5），每行带开/高/低/收、振幅、概率、目标日与写入时间，
      若已有实际值则附 `dev_*`（让榜单**自带事后可核验**的偏差）。
"""

from __future__ import annotations

import logging
import math
import sqlite3
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.db.sqlite_connect import connect_sqlite

logger = logging.getLogger(__name__)

DEFAULT_LIMIT = 5

#: 台账快照缓存（按「文件 mtime+size + 目标日 + 档位」失效）。
#:
#: 为什么需要：一次 ``rank`` 要扫 5300+ 行（自连接取每票最新写入）+ 逐行归一 + 自检，
#: 线上实测首次 ~1.5s、热态 ~0.45s。而调用方很多（面板三种口径、模拟盘选股、CSV 导出），
#: 它们读的是**同一份不可变台账**——只有写入新批次时文件才会变。按文件签名缓存后，
#: 同一版本台账只解析一次，后续口径切换/多个调用方都是毫秒级，且不引入任何过期窗口。
_SNAPSHOT_CACHE: Dict[tuple, Dict[str, Any]] = {}
_SNAPSHOT_LOCK = threading.Lock()
_SNAPSHOT_MAX_ENTRIES = 4

#: 榜单/导出口径，写在一处（前端与 CSV 都直接引用这句，避免各写一套说法）
CALIBER = "每只票取最新一次写入；涨幅=(预测收盘−锚定价)/锚定价；已剔除不可用行与除权/行情错位行"

#: 候选代码形态：**裸 6 位数字**（沪深京个股/北交所都是 6 位）。
#:
#: 为什么要把这条写死：2026-10-17 线上核对发现台账里混进了 `SH000001`（上证指数，kronos 档
#: +0.61%）—— 它是"有预测的非个股"，会污染样本量与档位统计（选股榜不该出现指数）。
#: 只收 6 位数字是安全的下界：台账写入侧用的就是裸码，指数的 `SH…/SZ…` 一律被挡在外面。
STOCK_CODE_GLOB = "[0-9][0-9][0-9][0-9][0-9][0-9]"

#: 按档位过滤：``all`` 全收（默认，兜底档带徽标）；``strict`` 只要引擎/面板两档
TIER_FILTERS = ("all", "strict")
_STRICT_TIER_SQL = "LOWER(COALESCE(t.engine_tier, '')) IN ('engine', 'kronos')"
_FALLBACK_TIER_SQL = (
    "LOWER(COALESCE(t.engine_tier, '')) NOT IN ('engine', 'kronos', 'listing-prior')"
)
#: 「新股统计先验」是降级档（上市 1~19 日），**不参与**四价强弱榜排名：
#: 它没有引擎/面板的方向信息，混进榜单会让「最小样本先验」冒充当日最强/最弱。
_EXCLUDE_PRIOR_TIER_SQL = "LOWER(COALESCE(t.engine_tier, '')) <> 'listing-prior'"

#: 精度口径过滤：``all`` 全收（默认）；``high`` 只保留近 3 期「准确率 + 精准率」都达标的票
ACCURACY_FILTERS = ("all", "high")

#: 高精度门槛（用户 2026-11-24：榜单要能把「预测得准」的票单独拎出来看）：
#:   · 近 3 期至少核对 2 期 —— 只核对 1 期时命中无法区分能力与运气；
#:   · 准确率 = (精准 + 标准) / 已核对 ≥ 2/3 —— 方向和幅度大体可用；
#:   · 精准率 = 精准 / 已核对 ≥ 1/2 —— 至少一半是「精准」，不能全凭「标准」凑数。
#: 两个率必须同时达标：只看准确率会让「三期全标准」的票留下来，而它对幅度几乎没预测力。
HIGH_ACCURACY_MIN_VERIFIED = 2
HIGH_ACCURACY_MIN_ACCURATE_RATIO = 2 / 3
HIGH_ACCURACY_MIN_PRECISE_RATIO = 0.5
#: 门槛文案由后端下发，前端（含悬停说明 / 空态）直接展示，避免两处口径各说一套
HIGH_ACCURACY_RULE = "近 3 期已核对 ≥2 期，准确率（精准+标准）≥2/3，精准率（精准）≥1/2"

#: 排序口径 → 参与排序的字段名（字段在 `_row_to_item` 里算好，排名与展示同源）
#: ``low_to_close`` 按**原始低→收涨幅**排序（用户 2026-11-11 确认：榜单要的是「LC 前 N」，
#: 与 T+0 预LC 直接对照），`low_to_close_adj_pct`（LC × 可成交概率）仅随行展示、
#: 不再决定名次——它只用来提示"这个低点挂得深不深、大概率买不买得到"。
#: ``composite`` 不是原始涨幅，而是三口径**全样本百分位**的等权平均（0~100）：
#: 它不是某个字段，放在这里是为了让 rank / export / 前端切换共用同一套「排序键」契约。
_BASIS_FIELDS = {
    "prev_close": "expected_pct",
    "open_to_close": "open_to_close_pct",
    "low_to_close": "low_to_close_pct",
    "composite": "composite_score",
}

#: 三个原始口径 → 归一化字段名（综合分就是这三列百分位的均值）。
_PERCENTILE_BASES = {
    "prev_close": "expected_pct",
    "open_to_close": "open_to_close_pct",
    "low_to_close": "low_to_close_pct",
}

# Sample / ledger self-check thresholds (see _self_check docstring).
MIN_COHORT_ABS = 4000
#: 全市场口径门槛：默认目标日合并后的样本量必须达到全市场 universe 的该比例，
#: 否则视为「盘中监控小批次」，回退到最近一个达到全市场覆盖的目标日。
UNIVERSE_MIN_RATIO = 0.90
#: 全市场覆盖「ok」阈值：合并样本 / universe 达到该比例才算铺满（与 warn 门槛区分开）。
UNIVERSE_OK_RATIO = 0.98
COHORT_MOM_WARN_RATIO = 0.9
FRESH_OK_HOURS = 36.0
FRESH_WARN_HOURS = 72.0
WRITE_SPAN_WARN_HOURS = 12.0
PROB_MISSING_WARN = 0.20
PROB_MISSING_FAIL = 0.40
AMP_MISSING_WARN = 0.05
AMP_MISSING_FAIL = 0.20
#: 开→收 / 低→收 依赖预测开盘价与预测最低价：它们缺失时该行无法参与日内口径排名，
#: 因此按"全量可用行"的比例单独设阈值（这两列必须覆盖全部个股，不能抽样）。
PATH_MISSING_WARN = 0.005
PATH_MISSING_FAIL = 0.05
LOW_PRICE_WARN = 0.01
LOW_PRICE_FAIL = 0.03
EXTREME_WARN = 0.005


def _ledger_path() -> Path:
    import os

    override = os.getenv("KRONOS_NEXT_DAY_LEDGER_PATH")
    if override:
        return Path(override)
    from src.services.kronos.next_day_ledger import ledger_db_path

    return Path(ledger_db_path())


def _connect(path: Path) -> sqlite3.Connection:
    return connect_sqlite(path, readonly=True, row_factory=True)


#: 台账不可用时的语义码：调用方据此区分「还没生成」/「文件坏了」/「读不动」，
#: 而不是只能看到 SQLite 统一抛出的 `unable to open database file`。
LEDGER_MISSING = "ledger_missing"
LEDGER_CORRUPT = "ledger_corrupt"
LEDGER_UNREADABLE = "ledger_unreadable"
LEDGER_QUERY_FAILED = "ledger_query_failed"


def _open_ledger(path: Path) -> sqlite3.Connection:
    """只读打开台账，先把「文件不存在」与「打开了但读不动」区分开。

    SQLite 对文件缺失、目录无权限、WAL 侧文件打不开一律报
    `unable to open database file`，上游无法判断该等首个批次落库，还是该查权限。
    存在性预检后，前者抛 `FileNotFoundError`（语义码 ``ledger_missing``），
    后者仍走原始 ``OperationalError``。
    """
    if not path.exists():
        raise FileNotFoundError(f"台账库不存在: {path}")
    return _connect(path)


def _classify_ledger_error(exc: Exception) -> str:
    """把只读失败的异常归一成语义码，便于前端给出不同文案、便于日志聚合。"""
    if isinstance(exc, FileNotFoundError):
        return LEDGER_MISSING
    if isinstance(exc, sqlite3.DatabaseError):
        text = str(exc).lower()
        if "no such table" in text:
            return LEDGER_MISSING          # 文件在但结构未初始化（空库 / 老库）
        if "not a database" in text or "malformed" in text:
            return LEDGER_CORRUPT
        if "unable to open database file" in text or "readonly database" in text:
            return LEDGER_UNREADABLE
    return LEDGER_QUERY_FAILED


def _fill_prob(anchor: Optional[float], low_px: Optional[float]) -> Optional[float]:
    """按「(锚点 − 预测低点) / 锚点」估计低点可成交概率（0~1）。

    曲线来自 v4 标定（见 ``jiayi_composite_score.estimate_fill_prob``）：低点挂得越深，
    实际行情探到的概率越低。用于给「低-收」信号打折，不改变任何价格字段。
    """
    if not anchor or anchor <= 0 or not low_px or low_px <= 0:
        return None
    try:
        from src.services.quant.jiayi_composite_score import estimate_fill_prob

        return estimate_fill_prob((anchor - low_px) / anchor * 100.0)
    except Exception:  # noqa: BLE001 - 概率缺失只影响排序附加列
        return None


def _row_to_item(row: sqlite3.Row) -> Dict[str, Any]:
    anchor = float(row["anchor_close"] or 0.0)
    pred_close = float(row["pred_close"] or 0.0)
    expected_pct = round((pred_close - anchor) / anchor * 100.0, 2) if anchor > 0 else None

    def _f(name: str) -> Optional[float]:
        value = row[name] if name in row.keys() else None
        return round(float(value), 3) if isinstance(value, (int, float)) else None

    open_px = _f("pred_open")
    low_px = _f("pred_low")

    def _pct(base: Optional[float]) -> Optional[float]:
        """以预测价内部路径为基准的涨幅：开→收 / 低→收。基准缺失或非正时返回 None。"""
        if base is None or base <= 0 or pred_close <= 0:
            return None
        return round((pred_close - base) / base * 100.0, 2)

    low_to_close = _pct(low_px)
    fill_prob = _fill_prob(anchor, low_px)
    low_to_close_adj = (
        round(low_to_close * fill_prob, 2)
        if low_to_close is not None and fill_prob is not None else None
    )

    return {
        "stock_code": str(row["stock_code"]),
        "stock_name": row["stock_name"],
        "anchor_close": round(anchor, 3) if anchor else None,
        "expected_close": round(pred_close, 3) if pred_close else None,
        "expected_pct": expected_pct,
        "open_to_close_pct": _pct(open_px),
        "low_to_close_pct": low_to_close,
        # 可成交概率（0~1）与加权后的低-收：名次按原始低→收涨幅，adj 只作随行参考。
        "fill_prob": fill_prob,
        "low_to_close_adj_pct": low_to_close_adj,
        "open": open_px, "high": _f("pred_high"),
        "low": low_px, "close": _f("pred_close"),
        "amplitude_pct": _f("model_raw_amplitude_pct"),
        "prob_up": _f("prob_up"),
        # L3 收盘区间：榜单只做旁路展示，不参与 expected_pct 排序。
        "range_low": _f("range_low"),
        "range_high": _f("range_high"),
        "engine_tier": row["engine_tier"],
        "target_date": row["target_date"],
        "predicted_at": row["predicted_at"],
        # 已经有实际值的（历史目标日）→ 顺手给出事后偏差，榜单自带核验
        "dev_close_pct": _f("dev_close_pct"),
        "dev_high_pct": _f("dev_high_pct"),
        "dev_low_pct": _f("dev_low_pct"),
    }


def _full_item_to_item(
    code: str,
    raw: Dict[str, Any],
    predicted_at: str,
) -> Optional[Dict[str, Any]]:
    """把「全量四价」文件里的一行转成与台账行同构的榜单结构。

    为什么需要：榜单此前**只读台账**。台账对 ``(code, target_date)`` 幂等，且盘中全量跑
    被时段闸拦下只写文件——于是「全量文件已覆盖 5000+ 只、台账只有盘中写入的零头」时，
    榜单样本会凭空缩水。这里把文件里目标日匹配的行按与台账**完全相同**的字段语义补齐，
    台账已有的票仍然优先（台账带校准值与写入时间，精度更高）。
    """

    def _num(key: str) -> Optional[float]:
        value = raw.get(key)
        return float(value) if isinstance(value, (int, float)) and value == value else None

    anchor = _num("prev_close")
    open_px, high_px, low_px, close_px = _num("open"), _num("high"), _num("low"), _num("close")
    if anchor is None or anchor <= 0 or close_px is None or close_px <= 0:
        return None
    if open_px is None or open_px <= 0 or high_px is None or low_px is None:
        return None

    def _pct(base: Optional[float]) -> Optional[float]:
        if base is None or base <= 0:
            return None
        return round((close_px - base) / base * 100.0, 2)

    fill_prob = raw.get("fill_prob")
    fill_prob = float(fill_prob) if isinstance(fill_prob, (int, float)) and fill_prob == fill_prob else None
    if fill_prob is None:
        fill_prob = _fill_prob(anchor, low_px)
    low_to_close = _pct(low_px)
    low_to_close_adj = (
        round(low_to_close * fill_prob, 2)
        if low_to_close is not None and fill_prob is not None else None
    )

    return {
        "stock_code": str(code),
        "stock_name": raw.get("name") or None,
        "anchor_close": round(anchor, 3),
        "expected_close": round(close_px, 3),
        "expected_pct": _pct(anchor),
        "open_to_close_pct": _pct(open_px),
        "low_to_close_pct": low_to_close,
        "fill_prob": fill_prob,
        "low_to_close_adj_pct": low_to_close_adj,
        "open": round(open_px, 3),
        "high": round(high_px, 3),
        "low": round(low_px, 3),
        "close": round(close_px, 3),
        "amplitude_pct": round((high_px - low_px) / anchor * 100.0, 3),
        # 全量文件现在也带 L3/L4 字段；旧文件没有这些键时按 None 透出（前端不渲染）。
        "prob_up": _num("prob_up"),
        "range_low": _num("range_low"),
        "range_high": _num("range_high"),
        "rel_strength_pct": _num("rel_strength_pct"),
        "rel_strength_rank": _num("rel_strength_rank"),
        "rel_strength_band": raw.get("rel_strength_band"),
        "rel_strength_n": _num("rel_strength_n"),
        # 行业中性分位：与全市场分位并列透出，旧文件没有这些键时为 None。
        "rel_strength_industry_pct": _num("rel_strength_industry_pct"),
        "rel_strength_industry_rank": _num("rel_strength_industry_rank"),
        "rel_strength_industry_band": raw.get("rel_strength_industry_band"),
        "rel_strength_industry_n": _num("rel_strength_industry_n"),
        "rel_strength_industry_name": raw.get("rel_strength_industry_name"),
        "engine_tier": raw.get("source") or "engine",
        "target_date": str(raw.get("target_date") or "")[:10],
        # 文件级生成时间：同一批全量跑写在同一时刻，作为该行的"写入时间"
        "predicted_at": predicted_at,
        "dev_close_pct": None,
        "dev_high_pct": None,
        "dev_low_pct": None,
    }


def _full_file_items(target_date: str, tier_filter: str) -> tuple:
    """全量四价文件里目标日匹配的条目；返回 ``(items, generated_at)``。

    只收 ``target_date`` 完全一致的条目：文件每天整批覆盖，混入其它目标日就等于拿
    旧预测参与当日排名，这正是榜单口径要避免的事。
    """
    try:
        from src.services.quant.next_day_four_price_all import load_payload

        payload = load_payload()
    except Exception as exc:  # noqa: BLE001 - 文件缺失/读坏时退回纯台账口径
        logger.debug("[four-price-rank] 全量四价不可用: %s", exc)
        return [], ""
    raw_items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(raw_items, dict):
        return [], ""
    # 与台账 ``predicted_at`` 保持同一形态（``YYYY-MM-DDTHH:MM:SS``），
    # 否则榜单 ``as_of`` 取 ``max()`` 时会被分隔符差异影响（空格 < "T"）。
    generated_at = str(payload.get("generated_at") or "").strip().replace(" ", "T")[:19]
    out: List[Dict[str, Any]] = []
    for code, raw in raw_items.items():
        if not isinstance(raw, dict):
            continue
        if str(raw.get("target_date") or "")[:10] != target_date:
            continue
        item = _full_item_to_item(code, raw, generated_at)
        if item is None:
            continue
        # 新股统计先验不参与榜单（口径见文件头的 ``_EXCLUDE_PRIOR_TIER_SQL`` 说明）：
        # 文件里虽有这一行，但它是降级档，不能当成当日最强/最弱的样本。
        if str(item.get("engine_tier") or "").lower() == "listing-prior":
            continue
        if tier_filter == "strict" and str(item.get("engine_tier") or "").lower() not in (
            "engine",
            "kronos",
            "panel",
        ):
            continue
        out.append(item)
    return out, generated_at


def _parse_at(value: Any) -> Optional[datetime]:
    """解析台账里的 predicted_at（"2026-10-16T20:31:00" 或空格分隔）。"""
    text = str(value or "").strip()
    if not text:
        return None

    try:
        return datetime.fromisoformat(text.replace("T", " ")[:19])
    except ValueError:
        return None


def _now() -> datetime:
    """当前时间（**服务器本地时间**）。

    对齐口径：台账的 ``predicted_at`` 是写入侧用本地时间写的（实测 2026-10-16T15:00→19:42，
    与服务器 CST 时钟一致），所以新鲜度/跨度必须按本地时间比；用 UTC 会比出"-6 小时前"这种
    负数（2026-10-16 首次上线时踩到）。抽成函数同时便于用例冻结时间。
    """
    return datetime.now()


def _count_trading_days_between(start_day: date, end_day: date) -> Optional[int]:
    """统计两个日期之间（不含首尾）的 A 股交易日数。"""
    try:
        from src.core.trading_calendar import is_market_open

        days = 0
        cursor = start_day + timedelta(days=1)
        while cursor < end_day:
            if is_market_open("cn", cursor):
                days += 1
            cursor += timedelta(days=1)
        return days
    except Exception:  # noqa: BLE001 - 日历不可用时退回自然小时口径
        return None


def _anchor_groups(conn: sqlite3.Connection, target_date: str) -> Optional[List[sqlite3.Row]]:
    """该目标日**可用行**按锚点日（``as_of_date``）分组；库缺该列时返回 ``None``。

    为什么单独查：写入跨度不能只看时间。引擎档（晚间全盘留存）与面板档（收盘后或隔天
    再触发分析）是两条独立链路，同一目标日横跨十几小时是常态；真正该告警的是同一目标日
    混入不同锚点日——那说明部分行基于旧收盘价，排名基准不一致。
    """
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(next_day_forecasts)")}
    except sqlite3.DatabaseError:
        return None
    if "as_of_date" not in columns:
        return None
    return conn.execute(
        f"""
        SELECT as_of_date, COUNT(*) AS n,
               MIN(predicted_at) AS first_at, MAX(predicted_at) AS last_at
        FROM next_day_forecasts t
        WHERE target_date = ? AND stock_code GLOB ?
          AND as_of_date IS NOT NULL
          AND unavailable_reason IS NULL AND anchor_close > 0 AND pred_close > 0
          AND {_EXCLUDE_PRIOR_TIER_SQL}
          {_quality_exclusion_sql(conn, "")}
        GROUP BY as_of_date
        ORDER BY n DESC
        """,
        (target_date, STOCK_CODE_GLOB),
    ).fetchall()


def _self_check(
    conn: sqlite3.Connection,
    target_date: str,
    *,
    merged_codes: int = 0,
    file_generated_at: Optional[str] = None,
    universe_size: int = 0,
) -> Dict[str, Any]:
    """样本 / 台账自检：把"这张榜凭什么可信"逐条量化回传。

    为什么需要：本榜口径是"每只票只取最新一次写入 + 剔除不可用行"。若某次全量写入只跑了一半、
    混进隔夜批次、或字段大量缺失，排名照样会输出（只是悄悄不可信）。这里把前置条件写死在
    服务端（面板不另算一套），逐条给出 ok / warn / fail 与可读细节。

    口径补充：所有聚合都剔除 `actual_quality_reason` 非空的行（除权/行情错位），
    保证 `cohort_size` 与 `rank()` 的样本完全同一口径；因此 ``raw_rows`` 是
    「可参与分析的行数」而非库内全量行数。
    """
    row = conn.execute(
        f"""
        SELECT COUNT(*) AS raw_rows,
               COUNT(DISTINCT stock_code) AS codes,
               COUNT(DISTINCT CASE WHEN unavailable_reason IS NULL
                                    AND anchor_close > 0 AND pred_close > 0
                                    AND LOWER(COALESCE(engine_tier, '')) <> 'listing-prior'
                                   THEN stock_code END) AS usable_codes,
               MIN(predicted_at) AS first_at,
               MAX(predicted_at) AS last_at,
               SUM(CASE WHEN unavailable_reason IS NOT NULL THEN 1 ELSE 0 END) AS unavailable,
               SUM(CASE WHEN unavailable_reason IS NULL AND anchor_close > 0 AND pred_close > 0
                        THEN 1 ELSE 0 END) AS usable,
               SUM(CASE WHEN unavailable_reason IS NULL AND anchor_close > 0 AND pred_close > 0
                        AND prob_up IS NULL THEN 1 ELSE 0 END) AS missing_prob,
               SUM(CASE WHEN unavailable_reason IS NULL AND anchor_close > 0 AND pred_close > 0
                        AND model_raw_amplitude_pct IS NULL THEN 1 ELSE 0 END) AS missing_amp,
               SUM(CASE WHEN unavailable_reason IS NULL AND anchor_close > 0 AND pred_close > 0
                        AND anchor_close < 1 THEN 1 ELSE 0 END) AS low_price,
               SUM(CASE WHEN unavailable_reason IS NULL AND anchor_close > 0 AND pred_close > 0
                        AND ABS((pred_close - anchor_close) / anchor_close * 100.0) > 20
                        THEN 1 ELSE 0 END) AS extreme,
               SUM(CASE WHEN engine_tier = 'engine' AND unavailable_reason IS NULL
                        AND anchor_close > 0 AND pred_close > 0 THEN 1 ELSE 0 END) AS tier_engine,
               SUM(CASE WHEN engine_tier = 'kronos' AND unavailable_reason IS NULL
                        AND anchor_close > 0 AND pred_close > 0 THEN 1 ELSE 0 END) AS tier_kronos
               , SUM(CASE WHEN engine_tier = 'kronos' AND unavailable_reason IS NULL
                          AND anchor_close > 0 AND pred_close > 0 AND prob_up IS NULL THEN 1 ELSE 0 END) AS kronos_missing_prob
               , SUM(CASE WHEN engine_tier = 'kronos' AND unavailable_reason IS NULL
                          AND anchor_close > 0 AND pred_close > 0
                          AND model_raw_amplitude_pct IS NULL THEN 1 ELSE 0 END) AS kronos_missing_amp
               , SUM(CASE WHEN unavailable_reason IS NULL AND anchor_close > 0 AND pred_close > 0
                          AND (pred_open IS NULL OR pred_open <= 0) THEN 1 ELSE 0 END) AS missing_open
               , SUM(CASE WHEN unavailable_reason IS NULL AND anchor_close > 0 AND pred_close > 0
                          AND (pred_low IS NULL OR pred_low <= 0) THEN 1 ELSE 0 END) AS missing_low
        FROM next_day_forecasts WHERE target_date = ? AND stock_code GLOB ?
          {_quality_exclusion_sql(conn, "")}
        """,
        (target_date, STOCK_CODE_GLOB),
    ).fetchone()

    prev = conn.execute(
        "SELECT MAX(target_date) AS d FROM next_day_forecasts WHERE target_date < ?",
        (target_date,),
    ).fetchone()
    prev_date = prev["d"] if prev else None
    prev_cohort = None
    if prev_date:
        prev_cohort = conn.execute(
            f"""SELECT COUNT(DISTINCT stock_code) AS c FROM next_day_forecasts
               WHERE target_date = ? AND unavailable_reason IS NULL
                 AND anchor_close > 0 AND pred_close > 0 AND stock_code GLOB ?
                 AND LOWER(COALESCE(engine_tier, '')) <> 'listing-prior'
                 {_quality_exclusion_sql(conn, "")}""",
            (prev_date, STOCK_CODE_GLOB),
        ).fetchone()["c"]

    codes = int(row["codes"] or 0)
    usable_codes = int(row["usable_codes"] or 0)
    raw_rows = int(row["raw_rows"] or 0)
    usable = int(row["usable"] or 0)
    # 合并后的"榜单实际样本"：台账**可用**票 + 全量四价文件补齐的票。
    # 样本量判定必须按合并后口径，否则台账某次只写了几十行、而全量文件已覆盖全市场时，
    # 会误判"本次写入明显不全"，但榜单其实是完整的。基数用可用票（与 rank 的 cohort 同义），
    # 否则不可用行会被算成样本，自检数字与榜面 cohort_size 对不上。
    combined = usable_codes + max(0, int(merged_codes or 0))
    # 样本量下限：universe 已知时用「universe × 90%」，避免小 universe 被 4000 绝对线误杀；
    # universe 未知（全量文件缺失）时仍用 4000。
    cohort_floor = (
        min(MIN_COHORT_ABS, int(universe_size * UNIVERSE_MIN_RATIO))
        if universe_size > 0 else MIN_COHORT_ABS
    )
    checks: List[Dict[str, Any]] = []

    def add(key: str, label: str, level: str, detail: str) -> None:
        checks.append({"key": key, "label": label, "level": level, "detail": detail})

    # 1) 样本量
    if combined <= 0:
        add("cohort", "样本量", "fail", "该目标日没有任何台账行")
    elif combined < cohort_floor:
        add("cohort", "样本量", "fail",
            f"{combined} 只，低于下限 {cohort_floor}（本次写入明显不全）")
    elif prev_cohort and combined < prev_cohort * COHORT_MOM_WARN_RATIO:
        add("cohort", "样本量", "warn",
            f"{combined} 只，比上一目标日 {prev_date} 的 {prev_cohort} 只少 "
            f"{round((1 - combined / prev_cohort) * 100)}%")
    else:
        extra = f"，上一目标日 {prev_date} 为 {prev_cohort} 只" if prev_cohort else ""
        add("cohort", "样本量", "ok", f"{combined} 只{extra}")

    # 1.1) 全量补齐说明（台账不足时并入全量四价文件；台账优先，不覆盖）
    if merged_codes:
        add("coverage", "全量覆盖", "ok",
            f"台账 {usable_codes} 只不足，已并入全量四价文件 {int(merged_codes)} 只"
            f"（目标日 {target_date}，文件生成 {file_generated_at or '未知'}）；台账行优先")

    # 1.2) 全市场覆盖：合并样本 / 全量四价的 universe。
    #     只看绝对样本量会把「5000 只但 universe 是 5576」当成 ok；这里按比例判定，
    #     让「全市场口径」成为可验收指标，而不是文案承诺。
    if universe_size > 0:
        ratio = combined / universe_size
        pct = f"{ratio * 100:.2f}%"
        if ratio >= UNIVERSE_OK_RATIO:
            add("universe", "全市场覆盖", "ok",
                f"全市场 {universe_size} 只，榜单合并后 {combined} 只（{pct}）")
        elif ratio >= UNIVERSE_MIN_RATIO:
            add("universe", "全市场覆盖", "warn",
                f"全市场 {universe_size} 只，榜单合并后 {combined} 只（{pct}），"
                f"低于 {int(UNIVERSE_OK_RATIO * 100)}% 已覆盖阈值")
        else:
            add("universe", "全市场覆盖", "fail",
                f"全市场 {universe_size} 只，榜单合并后仅 {combined} 只（{pct}），"
                f"未达全市场口径（需 ≥{int(UNIVERSE_MIN_RATIO * 100)}%）")

    # 2) 写入时序（写入日不得晚于目标日）
    # 与写入端 record_forecast 的契约一致：target == write_day 合法。全市场批次可能
    # 跨零点跑完（如 11-12 15:00 → 11-13 00:21），盘中重算也会写同一目标日；
    # 这些都仍是基于同一锚点的有效预测，不能按“写入日必须早于目标日”误杀。
    last_at = _parse_at(row["last_at"])
    first_at = _parse_at(row["first_at"])
    if last_at is None or first_at is None:
        add("sequence", "写入时序", "warn", "台账缺少 predicted_at，无法判断批次时序")
    elif str(last_at.date()) > str(target_date):
        add("sequence", "写入时序", "fail",
            f"最新写入 {last_at.date()} 晚于目标日 {target_date}，属于事后补写批次")
    else:
        add("sequence", "写入时序", "ok",
            f"写入 {first_at.date()} → {last_at.date()}，未晚于目标日 {target_date}")

    # 3) 新鲜度（距现在多久）
    hours = (_now() - last_at).total_seconds() / 3600.0 if last_at else None
    target_day = None
    stale_trading_days = None
    if last_at is not None:
        try:
            target_day = datetime.strptime(str(target_date)[:10], "%Y-%m-%d").date()
            stale_trading_days = _count_trading_days_between(last_at.date(), target_day)
        except (TypeError, ValueError):
            target_day = None
    if hours is None:
        add("freshness", "新鲜度", "warn", "无写入时间")
    elif (
        target_day is not None
        and last_at.date() < target_day
        and stale_trading_days == 0
    ):
        add(
            "freshness",
            "新鲜度",
            "ok",
            f"台账写入 {last_at.date()}，目标日 {target_date} 前无缺失交易日；"
            f"距现在 {hours:.1f} 小时（跨非交易日）",
        )
    elif hours <= FRESH_OK_HOURS:
        add("freshness", "新鲜度", "ok", f"最新写入距现在 {hours:.1f} 小时")
    elif hours <= FRESH_WARN_HOURS:
        add("freshness", "新鲜度", "warn", f"最新写入已 {hours:.1f} 小时前，请注意是否已刷新")
    else:
        add("freshness", "新鲜度", "fail", f"最新写入已 {hours:.1f} 小时前，台账可能未刷新")

    # 4) 写入跨度（批次一致性）
    # 只看时间跨度会误报：引擎档（晚间全盘留存）与面板档（收盘后 / 隔天再触发分析）是两条
    # 独立写入链路，同一目标日横跨十几小时是常态（线上 2026-10-30→10-31 实测 19.1h）。
    # 真正的"混批次"风险是同一目标日混入**不同锚点日**：部分行基于旧收盘价，排名基准不一致。
    anchors = _anchor_groups(conn, target_date)
    if anchors is not None and anchors:
        anchor_days = [str(r["as_of_date"]) for r in anchors]
        firsts = [t for t in (_parse_at(r["first_at"]) for r in anchors) if t]
        lasts = [t for t in (_parse_at(r["last_at"]) for r in anchors) if t]
        if len(anchor_days) > 1:
            parts = "、".join(
                f"{r['as_of_date']}（{int(r['n'])} 只）" for r in anchors[:3]
            )
            add("span", "写入跨度", "warn",
                f"同一目标日混入 {len(anchor_days)} 个锚点日：{parts}，疑似不同批次，排名基准不一致")
        elif firsts and lasts:
            span = (max(lasts) - min(firsts)).total_seconds() / 3600.0
            add("span", "写入跨度", "ok",
                f"写入跨度 {span:.1f} 小时（多链路分批写入，锚点日一致 {anchor_days[0]}）")
    elif last_at and first_at:
        # 老库没有 as_of_date 列：退回纯时间跨度口径（阈值仅作为兜底提示）
        span = (last_at - first_at).total_seconds() / 3600.0
        if span > WRITE_SPAN_WARN_HOURS:
            add("span", "写入跨度", "warn",
                f"同一目标日写入跨度 {span:.1f} 小时（> {WRITE_SPAN_WARN_HOURS:.0f}h，疑似混了多批次）")
        else:
            add("span", "写入跨度", "ok", f"写入跨度 {span:.1f} 小时")

    # 5) 归一化行（重复写入比例，纯信息）
    dup_pct = round((raw_rows - codes) / codes * 100, 1) if codes else 0.0
    add("dedupe", "归一化行", "ok",
        f"原始 {raw_rows} 行 → 去重 {codes} 只（同一票盘中重算 {dup_pct}%）；"
        f"有效 {usable} 行，剔除不可用 {int(row['unavailable'] or 0)} 行")

    # 6) 字段完整性
    # 口径要点（2026-10-16 实测校正）：`prob_up` / `model_raw_amplitude_pct` 只有**面板档(kronos)**
    # 会写（实测 kronos 97/97 全有、fallback 11/11 全有），而引擎档 5265 只**按设计不写**这两项。
    # 所以缺失率必须在"应该有的那一档"里算，否则每天都会误报 98% 缺失。
    tier_engine_n = int(row["tier_engine"] or 0)
    tier_kronos_n = int(row["tier_kronos"] or 0)
    if usable <= 0:
        add("fields", "字段完整性", "fail", "没有可用行，无法统计字段缺失")
    elif tier_kronos_n <= 0:
        add("fields", "字段完整性", "warn",
            f"本轮没有面板档(kronos)行，概率/振幅无从核验；引擎档 {tier_engine_n} 只按设计不写这两项")
    else:
        prob_missing = int(row["kronos_missing_prob"] or 0) / tier_kronos_n
        amp_missing = int(row["kronos_missing_amp"] or 0) / tier_kronos_n
        worst = max(prob_missing / PROB_MISSING_FAIL, amp_missing / AMP_MISSING_FAIL)
        if worst >= 1:
            level = "fail"
        elif prob_missing > PROB_MISSING_WARN or amp_missing > AMP_MISSING_WARN:
            level = "warn"
        else:
            level = "ok"
        engine_note = (
            f"；引擎档 {tier_engine_n} 只按设计不写这两项（占比 {tier_engine_n / usable * 100:.0f}%）"
            if tier_engine_n else ""
        )
        add("fields", "字段完整性", level,
            f"面板档(kronos) {tier_kronos_n} 只：概率缺失 {prob_missing * 100:.1f}%、"
            f"振幅缺失 {amp_missing * 100:.1f}%{engine_note}")

    # 7) 开→收 / 低→收 的数据完整性（日内口径的排序依据）
    # 这两项由预测开盘价 / 预测最低价算出，缺一列该行就无法参与日内口径排名；
    # 基数用"全量可用行"，因此展示的是真正的全市场覆盖率，而不是抽样覆盖率。
    if usable <= 0:
        add("path", "开收/低收完整性", "fail", "没有可用行，无法核验开→收 / 低→收 覆盖")
    else:
        missing_open = int(row["missing_open"] or 0)
        missing_low = int(row["missing_low"] or 0)
        open_ratio = missing_open / usable
        low_ratio_missing = missing_low / usable
        worst_ratio = max(open_ratio, low_ratio_missing)
        path_level = (
            "fail" if worst_ratio > PATH_MISSING_FAIL
            else ("warn" if worst_ratio > PATH_MISSING_WARN else "ok")
        )
        add("path", "开收/低收完整性", path_level,
            f"全量 {usable} 行中：预测开盘缺失 {missing_open} 只（{open_ratio * 100:.2f}%）、"
            f"预测最低缺失 {missing_low} 只（{low_ratio_missing * 100:.2f}%）")

    # 8) 价格合理性
    if usable > 0:
        low_ratio = int(row["low_price"] or 0) / usable
        extreme_ratio = int(row["extreme"] or 0) / usable
        low_level = "fail" if low_ratio > LOW_PRICE_FAIL else ("warn" if low_ratio > LOW_PRICE_WARN else "ok")
        add("price", "价格合理性", low_level,
            f"锚定价 <1 元 {int(row['low_price'] or 0)} 只（{low_ratio * 100:.2f}%，行内已标「低价待核」）")
        add("extreme", "极值分布", "warn" if extreme_ratio > EXTREME_WARN else "ok",
            f"|预期涨幅| >20% 的 {int(row['extreme'] or 0)} 只（{extreme_ratio * 100:.2f}%）")

    # 9) 档位构成（纯信息）
    if usable > 0:
        engine_n = int(row["tier_engine"] or 0)
        kronos_n = int(row["tier_kronos"] or 0)
        add("tier", "档位构成", "ok",
            f"引擎档 {engine_n} 只（{engine_n / usable * 100:.0f}%）／面板档 {kronos_n} 只"
            f"（{kronos_n / usable * 100:.0f}%，实测精度较差，已在面板提示）")

    levels = [c["level"] for c in checks]
    status = "fail" if "fail" in levels else ("warn" if "warn" in levels else "ok")
    passed = sum(1 for c in checks if c["level"] == "ok")
    warns = sum(1 for c in checks if c["level"] == "warn")
    fails = sum(1 for c in checks if c["level"] == "fail")
    return {
        "status": status,
        "checked_at": _now().isoformat(timespec="seconds"),
        "summary": f"{len(checks)} 项：{passed} 通过 / {warns} 告警 / {fails} 未通过",
        "cohort_size": combined,
        "ledger_cohort_size": usable_codes,
        "file_cohort_size": max(0, int(merged_codes or 0)),
        "raw_rows": raw_rows,
        "usable_rows": usable,
        "prev_target_date": prev_date,
        "prev_cohort_size": prev_cohort,
        "checks": checks,
    }


def _latest_ledger_target_date(conn: sqlite3.Connection) -> Optional[str]:
    """台账里最新的目标交易日（可能只是盘中监控写入的小批次）。"""
    row = conn.execute(
        "SELECT target_date FROM next_day_forecasts ORDER BY target_date DESC LIMIT 1"
    ).fetchone()
    return row["target_date"] if row else None


def _ledger_usable_codes(conn: sqlite3.Connection, target_date: str) -> set:
    """该目标日台账里可参与排名的股票代码集合（与 _load_usable_rows 同口径）。"""
    quality_clause = _quality_exclusion_sql(conn, alias="")
    rows = conn.execute(
        f"""
        SELECT DISTINCT stock_code FROM next_day_forecasts
        WHERE target_date = ?
          AND unavailable_reason IS NULL
          AND anchor_close > 0 AND pred_close > 0
          AND stock_code GLOB ?
          AND LOWER(COALESCE(engine_tier, '')) <> 'listing-prior'
          {quality_clause}
        """,
        (target_date, STOCK_CODE_GLOB),
    ).fetchall()
    return {str(row[0]) for row in rows}


def _full_file_codes_by_date() -> tuple:
    """全量四价文件里按目标日分组的代码集合；返回 ``(codes_by_date, universe)``。

    用于默认目标日选择：只有「台账 + 全量文件」合并后达到全市场覆盖的日期才配当默认，
    否则 11-02 这种只写了 28 只盘中监控批次的日期会把榜单缩成小样本。
    """
    try:
        from src.services.quant.next_day_four_price_all import load_payload

        payload = load_payload()
    except Exception as exc:  # noqa: BLE001 - 文件缺失/读坏时退回纯台账口径
        logger.debug("[four-price-rank] 全量四价不可用: %s", exc)
        return {}, 0
    raw_items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(raw_items, dict):
        return {}, int((payload.get("coverage") or {}).get("universe") or 0) if isinstance(payload, dict) else 0
    codes_by_date: Dict[str, set] = {}
    for code, raw in raw_items.items():
        if not isinstance(raw, dict):
            continue
        if str(raw.get("source") or "").lower() == "listing-prior":
            continue
        day = str(raw.get("target_date") or "")[:10]
        if not day:
            continue
        codes_by_date.setdefault(day, set()).add(str(code))
    universe = 0
    if isinstance(payload, dict):
        universe = int((payload.get("coverage") or {}).get("universe") or 0)
    return codes_by_date, universe


def _latest_ledger_gap(
    conn: sqlite3.Connection,
    resolved: Optional[str],
    latest: Optional[str],
) -> tuple:
    """最新目标日距离「全市场覆盖门槛」还差多少。

    用于把前端的回退提示从「样本不足」写实：给出最新日当前的可用只数、门槛与完成进度，
    让用户能判断是次日全市场批次还没跑满，还是数据根本没入库。
    无回退（resolved 就是最新日）时返回 ``(None, None, None)``。
    """
    if not resolved or not latest or str(resolved) == str(latest):
        return None, None, None
    file_codes, universe = _full_file_codes_by_date()
    merged = _ledger_usable_codes(conn, str(latest)) | file_codes.get(str(latest), set())
    threshold = int(universe * UNIVERSE_MIN_RATIO) if universe > 0 else MIN_COHORT_ABS
    progress_pct = round(min(len(merged) / threshold, 1.0) * 100, 1) if threshold > 0 else None
    return len(merged), threshold, progress_pct


def _resolve_target_date(conn: sqlite3.Connection, target_date: Optional[str]) -> Optional[str]:
    """默认目标日：优先选「达到全市场覆盖」的最近批次，而不是台账最新日期。

    背景（2026-10-31）：盘中 T+0 监控会为少量标的（如 28 只）写入下一目标日，
    而全量四价文件覆盖的是上一个完整批次。若默认只取 ``MAX(target_date)``，
    榜单就从 5000+ 只的全市场样本缩成 28 只的「监控小批次」，与全市场口径不符。

    规则：
      · 显式 ``target_date`` 一律尊重（回测/回看场景）；
      · 候选日 = 台账目标日 ∪ 全量文件目标日，按日期倒序；
      · 最新台账日：台账可用代码 ≥ universe × 0.85 即可通过（不依赖全量四价文件
        补数）——盘中监控小批次（≈28 只）远达不到这个比例，会继续回退；
      · 更老日期：沿用原 merged ≥ 0.90 × universe 门槛，让全量四价文件补历史批次；
      · 全都不达标才退回台账最新日期。

    2026-11-23 问题复盘：全量四价文件只跑到 11-23，11-24 台账有 4905 只（少了
    674 只，可能盘后还在跑），被 0.90 × 5579 = 5021 阈值挡回了 11-23 批次，
    导致榜单显示的是 11-23 预测 11-24 会跌的分布（涨 549 / 跌 4207），与用户
    预期严重不符。
    """
    if target_date:
        return str(target_date)
    latest = _latest_ledger_target_date(conn)
    file_codes, universe = _full_file_codes_by_date()
    candidates = set(file_codes)
    if latest:
        candidates.add(str(latest))
    if not candidates:
        return latest
    latest_str = str(latest) if latest else None
    # 最新日阈值放宽（0.85），不依赖全量四价文件补数；老日期保持 0.90
    latest_threshold = (
        int(universe * 0.85) if universe > 0 else MIN_COHORT_ABS
    )
    old_threshold = (
        int(universe * UNIVERSE_MIN_RATIO) if universe > 0 else MIN_COHORT_ABS
    )
    for day in sorted(candidates, reverse=True):
        ledger_codes = _ledger_usable_codes(conn, day)
        if day == latest_str:
            # 最新日：只要台账本身就够大，直接接受
            if len(ledger_codes) >= latest_threshold:
                return day
            # 台账不够，但全量四价文件补后够，也接受
            merged = ledger_codes | file_codes.get(day, set())
            if len(merged) >= old_threshold:
                return day
        else:
            # 老日期：merged ≥ 0.90 门槛
            merged = ledger_codes | file_codes.get(day, set())
            if len(merged) >= old_threshold:
                return day
    return latest_str or max(candidates)


def resolve_universe(target_date: Optional[str] = None) -> Dict[str, Any]:
    """全市场口径的「目标日 + 合并代码」，榜单与公共池共用这一条解析。

    为什么必须共用：公共池的覆盖率分母原先取台账 ``MAX(target_date)`` 的全部代码，
    盘中 T+0 监控只写了几十只时，分母会跟着缩成几十只（覆盖率虚高），预热也跟着
    只围监控池转。这里让池子和榜单用同一个「全市场覆盖优先」的结果。

    返回 ``{"target_date", "codes", "universe_size", "error"}``：
      · ``codes`` = 台账可用代码 ∪ 全量四价文件同目标日代码（剔除 ``listing-prior``）；
      · ``universe_size`` = max(全量文件 ``coverage.universe``, ``len(codes)``)：分母不得
        小于合并样本，否则覆盖率会出现 >100%（2026-11-01 与公共池口径对齐）；
        文件缺失或未声明 universe 时为 0（调用方按未知处理）。
    """
    path = _ledger_path()
    try:
        conn = _open_ledger(path)
    except Exception as exc:  # noqa: BLE001 - 台账不可用时由调用方降级
        return {"target_date": None, "codes": [], "universe_size": 0,
                "error": _classify_ledger_error(exc)}
    try:
        resolved = _resolve_target_date(conn, target_date)
        if not resolved:
            return {"target_date": None, "codes": [], "universe_size": 0, "error": LEDGER_MISSING}
        file_codes, universe = _full_file_codes_by_date()
        codes = _ledger_usable_codes(conn, str(resolved)) | file_codes.get(str(resolved), set())
        declared_universe = int(universe or 0)
        return {
            "target_date": str(resolved),
            "codes": sorted(codes),
            # 分母与榜单同源：不得小于合并样本，避免覆盖率 >100%；
            # 文件未声明 universe 时返回 0，调用方按未知处理。
            "universe_size": max(declared_universe, len(codes)) if declared_universe > 0 else 0,
        }
    finally:
        conn.close()


def _quality_exclusion_sql(conn: sqlite3.Connection, alias: str = "t") -> str:
    """``actual_quality_reason IS NULL`` 的 SQL 片段（老库缺列时返回空串）。

    只读接口不跑迁移（``mode=ro``），少数尚未升级的老库可能没有这一列；
    探测列是否存在后再决定追加条件，避免直接抛 ``no such column`` 让整张榜失败。
    """
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(next_day_forecasts)")}
    except sqlite3.DatabaseError:
        return ""
    if "actual_quality_reason" not in columns:
        return ""
    prefix = f"{alias}." if alias else ""
    return f" AND COALESCE({prefix}actual_quality_reason, '') = ''"


def _load_usable_rows(
    conn: sqlite3.Connection,
    target_date: str,
    tier: str = "all",
) -> List[sqlite3.Row]:
    """该目标日的**可用行**：每只票只取最新一次写入，剔除非可用、零价与已判残行。

    `rank()` 与 `export_rows()` 共用这一段，保证"榜单前 5"和"导出的全量"永远是同一口径。
    ``tier='strict'`` 时只要引擎/面板两档（兜底/未标档不进榜）。

    任何档位都剔除 ``listing-prior``：新股统计先验是「日线不足 20 根」的降级档，
    混进强弱榜会把统计中位数当成当日方向信号，也让 cohort_size 与引擎覆盖口径不一致。
    除权/行情错位的行（``actual_quality_reason`` 非空）同样剔除：它们的实际值不可比。
    """
    tier_clause = f" AND {_EXCLUDE_PRIOR_TIER_SQL}"
    if _normalize_tier(tier) == "strict":
        tier_clause += f" AND {_STRICT_TIER_SQL}"
    quality_clause = _quality_exclusion_sql(conn)
    return conn.execute(
        f"""
        SELECT t.* FROM next_day_forecasts t
        JOIN (
            SELECT stock_code, MAX(predicted_at) AS latest
            FROM next_day_forecasts WHERE target_date = ?
            GROUP BY stock_code
        ) newest
          ON newest.stock_code = t.stock_code AND newest.latest = t.predicted_at
        WHERE t.target_date = ?
          AND t.unavailable_reason IS NULL
          AND t.anchor_close > 0 AND t.pred_close > 0
          AND t.stock_code GLOB ?
          {quality_clause}
          {tier_clause}
        """,
        (target_date, target_date, STOCK_CODE_GLOB),
    ).fetchall()


def _normalize_tier(tier: Optional[str]) -> str:
    """档位过滤参数归一：只认 ``all`` / ``strict``，其余回落到 ``all``。"""
    value = str(tier or "").strip().lower()
    return value if value in TIER_FILTERS else "all"


def _normalize_basis(basis: Optional[str]) -> str:
    """排序口径归一：只认已定义口径（含 ``composite``），其余回落到 ``prev_close``。"""
    value = str(basis or "").strip().lower()
    return value if value in _BASIS_FIELDS else "prev_close"


def _normalize_accuracy(accuracy: Optional[str]) -> str:
    """精度口径归一：``all`` / ``high``，其余回落到 ``all``。"""
    value = str(accuracy or "").strip().lower()
    return value if value in ACCURACY_FILTERS else "all"


def _accuracy_rates(acc: Optional[Dict[str, Any]]) -> Optional[tuple]:
    """把「最近 3 期」摘要折成 (准确率, 精准率)，取值 0~1；没有已核对样本时为 None。"""
    if not acc:
        return None
    verified = int(acc.get("verified") or 0)
    if verified <= 0:
        return None
    grades = acc.get("grades") or {}
    precise = float(grades.get("精准") or 0)
    standard = float(grades.get("标准") or 0)
    return (precise + standard) / verified, precise / verified


def _is_high_accuracy(acc: Optional[Dict[str, Any]]) -> bool:
    """是否同时满足高精度门槛（见 ``HIGH_ACCURACY_*``）。

    用比例而非四舍五入后的百分比比较：2/3 = 66.666…%，若先 round 成 66.7 再比较，
    「3 期里 2 期达标」会被误判为不达标（正好踩在门槛上）。
    """
    rates = _accuracy_rates(acc)
    if rates is None:
        return False
    accurate, precise = rates
    return (
        int(acc.get("verified") or 0) >= HIGH_ACCURACY_MIN_VERIFIED
        and accurate >= HIGH_ACCURACY_MIN_ACCURATE_RATIO - 1e-9
        and precise >= HIGH_ACCURACY_MIN_PRECISE_RATIO - 1e-9
    )


def _lookup_accuracy(
    accuracy_map: Dict[str, Dict[str, Any]],
    code: Any,
) -> Optional[Dict[str, Any]]:
    """按台账口径取精度摘要（全量文件里的代码可能带 ``.SH`` / ``.SZ`` 后缀）。"""
    key = str(code or "").strip().upper()
    if not key:
        return None
    hit = accuracy_map.get(key)
    if hit is None and "." in key:
        hit = accuracy_map.get(key.split(".")[0])
    return hit


#: 全市场精度摘要缓存（按「台账文件签名 + 目标日」失效），rank / 导出共用
_ACCURACY_CACHE: Dict[tuple, Dict[str, Dict[str, Any]]] = {}
_ACCURACY_CACHE_MAX_ENTRIES = 4


def _all_ledger_codes(path: Path) -> List[str]:
    conn = _open_ledger(path)
    try:
        return [
            str(row[0])
            for row in conn.execute(
                "SELECT DISTINCT stock_code FROM next_day_forecasts"
            ).fetchall()
            if str(row[0] or "").strip()
        ]
    finally:
        conn.close()


def _accuracy_map(path: Path, target_date: str) -> Dict[str, Dict[str, Any]]:
    """整市场「最近 3 期」精度摘要（按台账版本 + 目标日缓存，读失败返回空）。

    高精度过滤必须在**全量样本**上判，不能只算榜单前 N 行：那样“精度高”会与
    “涨幅高”绑死，过滤后往往只剩零星几行，看起来像功能坏了。全市场约 5400 只、
    实测 ~1s，按文件签名缓存后同一版台账只算一次（rank / 导出 / 档位切换共用）。
    """
    key = (*_ledger_signature(path), str(target_date))
    with _SNAPSHOT_LOCK:
        hit = _ACCURACY_CACHE.get(key)
    if hit is not None:
        return hit
    try:
        from src.services.kronos.next_day_ledger import recent_accuracy_by_code

        result = recent_accuracy_by_code(_all_ledger_codes(path), anchor_date=target_date)
    except Exception as exc:  # noqa: BLE001 - 精度摘要不可用不影响榜单
        logger.warning("[four-price-rank] 全市场精度摘要不可用: %s", exc)
        return {}
    with _SNAPSHOT_LOCK:
        if len(_ACCURACY_CACHE) >= _ACCURACY_CACHE_MAX_ENTRIES:
            _ACCURACY_CACHE.clear()
        _ACCURACY_CACHE[key] = result
    return result


def _median(values: List[float]) -> Optional[float]:
    """中位数（偶数个取中间两值均值）；空样本返回 ``None``。"""
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[mid])
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def _quantile(values: List[float], q: float) -> Optional[float]:
    """线性插值分位数（``q`` 取 0~1）；单样本时退回该值。"""
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    pos = (len(ordered) - 1) * max(0.0, min(1.0, q))
    low, high = math.floor(pos), math.ceil(pos)
    if low == high:
        return float(ordered[low])
    return ordered[low] + (ordered[high] - ordered[low]) * (pos - low)


def _round2(value: Optional[float]) -> Optional[float]:
    return round(value, 2) if value is not None else None


def _aggregate_stats(
    rankable: List[Dict[str, Any]],
    basis: str,
    sort_key: str,
    gainers: List[Dict[str, Any]],
    losers: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """全市场分布 + 榜单聚合，全部在**当前 basis 的同一样本**上算。

    为什么必须放在服务端：榜单只回传前 N 行，前端拿不到全市场分布；若前端自己按
    当前口径重算，口径一切换就会与名次错位（低→收 名次按原始低→收涨幅，前端却只拿到前 N 行）。
    这里与排序共用 ``rankable`` / ``sort_key``，保证「名次、分布、榜单聚合」三者同源。

    聚合口径：
      · 涨/跌/平 固定按「前收→收」（``expected_pct``）统计，与调用方传入的
        ``basis`` 无关——低→收 天然恒正（低点必低于收盘），用它算会得到
        「涨 100% / 跌 0」的假宽度；因此结果里显式回传 ``breadth_basis``，
        避免前端把「综合强度中位」和「前收→收 涨跌家数」读成同一口径；
        ``flat`` 是预测收盘价等于昨收（四舍五入后 0.00%），不是占位值；
      · ``median/mean/p10/p90`` 按当前排序口径；
      · ``low_to_close_median_pct`` / ``fill_prob_median`` / ``amplitude_median_pct`` 是
        与 basis 无关的旁路读数，用于判断「今天低点整体挂得深不深、区间宽不宽」；
        振幅优先取台账值，引擎档该列为空时由预测高/低与锚点现算；
      · ``gainers_multiple`` = 榜单中位 / 全市场中位，仅在全市场中位为正时有意义（否则为 ``None``）。
    """
    values = [
        float(it[sort_key]) for it in rankable
        if it.get(sort_key) is not None and math.isfinite(float(it[sort_key]))
    ]
    # 涨跌家数固定按「前收→收」统计：低→收 天然恒正（低点必低于收盘），用它算会得到
    # 「涨 100% / 跌 0」的假宽度；方向必须反映收盘相对昨收的涨跌。
    direction = [
        float(it["expected_pct"]) for it in rankable
        if it.get("expected_pct") is not None and math.isfinite(float(it["expected_pct"]))
    ]
    up = sum(1 for v in direction if v > 0)
    down = sum(1 for v in direction if v < 0)
    flat = len(direction) - up - down
    market_median = _median(values)

    def _basis_values(rows: List[Dict[str, Any]]) -> List[float]:
        return [
            float(it[sort_key]) for it in rows
            if it.get(sort_key) is not None and math.isfinite(float(it[sort_key]))
        ]

    gainer_values = _basis_values(gainers)
    loser_values = _basis_values(losers)
    gainers_median = _median(gainer_values)
    losers_median = _median(loser_values)

    tier_counts = {"engine": 0, "kronos": 0, "random": 0, "fallback": 0}
    for item in rankable:
        tier = str(item.get("engine_tier") or "").strip().lower()
        if tier == "engine":
            tier_counts["engine"] += 1
        elif tier == "kronos":
            tier_counts["kronos"] += 1
        elif tier == "random":
            tier_counts["random"] += 1
        else:
            # 兜底 / 未标档（listing-prior 已在样本层剔除）
            tier_counts["fallback"] += 1

    def _side_median(field: str) -> Optional[float]:
        return _median([
            float(it[field]) for it in rankable
            if it.get(field) is not None and math.isfinite(float(it[field]))
        ])

    def _amplitude(item: Dict[str, Any]) -> Optional[float]:
        """振幅优先取台账值；引擎档按设计不写该列，改用预测高/低与锚点现算。"""
        raw = item.get("amplitude_pct")
        if raw is not None:
            try:
                value = float(raw)
            except (TypeError, ValueError):
                value = float("nan")
            if math.isfinite(value):
                return value
        high, low, anchor = item.get("high"), item.get("low"), item.get("anchor_close")
        try:
            high, low, anchor = float(high), float(low), float(anchor)
        except (TypeError, ValueError):
            return None
        if not anchor or not math.isfinite(high) or not math.isfinite(low):
            return None
        return (high - low) / anchor * 100.0

    amplitudes = [a for a in (_amplitude(it) for it in rankable) if a is not None]
    n = len(values)

    return {
        "basis": basis,
        "n": n,
        # 涨跌家数的口径是恒定的，不随排序 basis 变化；显式下发避免前端靠猜。
        "breadth_basis": "prev_close",
        "up": up,
        "down": down,
        "flat": flat,
        "median_pct": _round2(market_median),
        "mean_pct": _round2(sum(values) / n) if n else None,
        "p10_pct": _round2(_quantile(values, 0.10)),
        "p90_pct": _round2(_quantile(values, 0.90)),
        "low_to_close_median_pct": _round2(_side_median("low_to_close_pct")),
        "fill_prob_median": _round2(_side_median("fill_prob")),
        "amplitude_median_pct": _round2(_median(amplitudes)),
        "tier_counts": tier_counts,
        # 榜单聚合：只统计本次实际回传的 TOP N（与 gainers / losers 完全同一批行）
        "top_n": max(len(gainers), len(losers)),
        "gainers_median_pct": _round2(gainers_median),
        "gainers_mean_pct": _round2(sum(gainer_values) / len(gainer_values)) if gainer_values else None,
        "losers_median_pct": _round2(losers_median),
        "losers_mean_pct": _round2(sum(loser_values) / len(loser_values)) if loser_values else None,
        # 榜单相对全市场的超额（pp）：>0 说明榜头确实强于市场中枢，而不是全市场普涨
        "gainers_excess_pct": _round2(gainers_median - market_median)
        if gainers_median is not None and market_median is not None else None,
        "gainers_multiple": (
            round(gainers_median / market_median, 2)
            if gainers_median is not None and market_median is not None and market_median > 0
            else None
        ),
    }


def _count_fallback_rows(conn: sqlite3.Connection, target_date: str) -> int:
    """该目标日里"不是引擎/面板档"的可用行数（兜底 + 未标档）——给前端说明过滤掉多少。"""
    row = conn.execute(
        f"""
        SELECT COUNT(*) AS n FROM next_day_forecasts t
        JOIN (
            SELECT stock_code, MAX(predicted_at) AS latest
            FROM next_day_forecasts WHERE target_date = ?
            GROUP BY stock_code
        ) newest
          ON newest.stock_code = t.stock_code AND newest.latest = t.predicted_at
        WHERE t.target_date = ?
          AND t.unavailable_reason IS NULL
          AND t.anchor_close > 0 AND t.pred_close > 0
          AND t.stock_code GLOB ?
          {_quality_exclusion_sql(conn)}
          AND {_FALLBACK_TIER_SQL}
        """,
        (target_date, target_date, STOCK_CODE_GLOB),
    ).fetchone()
    return int(row["n"] or 0)


def _ledger_signature(path: Path) -> tuple:
    """台账文件签名：不读内容，只看 mtime+size；文件被写入即换 key。"""
    try:
        stat = path.stat()
        return (str(path), stat.st_mtime_ns, stat.st_size)
    except OSError:
        return (str(path), 0, 0)


def _full_file_signature() -> tuple:
    """全量四价文件签名：并入缓存的 key，文件刷新后榜单样本需重新解析。"""
    try:
        from src.services.quant.next_day_four_price_all import data_path

        path = data_path()
        stat = path.stat()
        return (str(path), stat.st_mtime_ns, stat.st_size)
    except Exception:  # noqa: BLE001 - 文件不存在时按"无补齐"处理
        return ("", 0, 0)


def _annotate_composite(items: List[Dict[str, Any]]) -> Dict[str, int]:
    """为每行补三口径**全样本百分位**与综合分（0~100），返回各口径有效样本量。

    为什么需要：三张榜单原本各自按原始涨幅排序，名次无法跨口径对照（开→收 的
    「第 1」和低→收 的「第 1」不是同一把尺子）。先把每个口径归一成「该口径全样本
    百分位」，再等权平均，得到一个与口径无关的强度刻度，综合榜与单口径榜才能互相比较。

    百分位定义 ``(升序平均名次 − 0.5) / N × 100``：
      · 越高越强，取值 (0, 100)，同值取平均名次（不因并列把后面的票整体推后）；
      · 缺该口径字段（如缺预测开盘）的票不参与该口径统计，但仍可用其余口径算综合分；
      · 三个口径的有效样本量可能不同，所以 ``pct_*`` 之间比较的是「名次位置」而不是原始涨幅。
    """
    percentiles: Dict[str, Dict[int, float]] = {}
    sizes: Dict[str, int] = {}
    for name, field in _PERCENTILE_BASES.items():
        pairs = [
            (idx, float(it[field]))
            for idx, it in enumerate(items)
            if it.get(field) is not None and math.isfinite(float(it[field]))
        ]
        sizes[name] = len(pairs)
        if not pairs:
            continue
        pairs.sort(key=lambda pair: pair[1])
        mapping: Dict[int, float] = {}
        total = len(pairs)
        start = 0
        while start < total:
            end = start
            while end + 1 < total and pairs[end + 1][1] == pairs[start][1]:
                end += 1
            # 升序 1-based 平均名次 → 0~100 百分位
            avg_rank = (start + end) / 2.0 + 1.0
            pct = (avg_rank - 0.5) / total * 100.0
            for pos in range(start, end + 1):
                mapping[pairs[pos][0]] = pct
            start = end + 1
        percentiles[name] = mapping

    for idx, it in enumerate(items):
        available: List[float] = []
        for name in _PERCENTILE_BASES:
            value = percentiles.get(name, {}).get(idx)
            it[f"pct_{name}"] = round(value, 2) if value is not None else None
            if value is not None:
                available.append(value)
        it["composite_score"] = round(sum(available) / len(available), 2) if available else None
        it["composite_rank"] = None

    ranked = sorted(
        (it for it in items if it.get("composite_score") is not None),
        key=lambda it: (-float(it["composite_score"]), str(it["stock_code"])),
    )
    for position, it in enumerate(ranked, 1):
        it["composite_rank"] = position
    return sizes


def _load_snapshot(
    path: Path,
    target_date: str,
    tier_filter: str,
) -> Dict[str, Any]:
    """解析一份「目标日 + 档位」的可用样本，并按文件签名缓存（rank / export 共用）。

    返回 ``{items, excluded_fallback, self_check, file_cohort}``；``items`` 已归一成
    展示/排序同源结构，**不在这里排序**——不同 ``basis`` 只是排序键不同，样本本身完全一致。

    样本口径 = 台账可用行（每票最新一次）+ 全量四价文件里目标日匹配的行（按 code 去重，
    台账优先）。后者保证「全量预测已生成、台账只写了盘中零头」时榜单仍基于全市场样本。
    """
    key = (*_ledger_signature(path), *_full_file_signature(), target_date, tier_filter)
    with _SNAPSHOT_LOCK:
        hit = _SNAPSHOT_CACHE.get(key)
    if hit is not None:
        return hit

    conn = _open_ledger(path)
    try:
        rows = _load_usable_rows(conn, target_date, tier_filter)
        excluded_fallback = _count_fallback_rows(conn, target_date)
        ledger_items = [_row_to_item(r) for r in rows]
        file_items, file_generated_at = _full_file_items(target_date, tier_filter)
        # 全市场分母必须与公共池同源（2026-11-01 对齐）：
        #   分母 = max(文件声明的 universe, 台账可用代码 ∪ 文件同目标日代码)
        #   · 不能只用文件的 ``coverage.universe``：它是文件生成时的量化 universe，
        #     可能小于合并样本（台账里有文件没覆盖到的票），线上会出现
        #     ``5375/5373=100.04%`` 这种「覆盖率超过全市场」的读数；
        #   · 也不能只用合并样本数：文件里若有真正算不出来的票，universe 会大于样本，
        #     保留较大值才能如实显示「尚未铺满」，而不是把分母缩到已成功样本。
        file_codes_by_date, file_universe = _full_file_codes_by_date()
        aligned_codes = _ledger_usable_codes(conn, target_date) | file_codes_by_date.get(
            str(target_date), set()
        )
        # universe 未知（文件缺失/未声明）时保持 0：自检要退回绝对下限，不能拿纯台账
        # 样本数冒充全市场分母。
        declared_universe = int(file_universe or 0)
        universe_size = (
            max(declared_universe, len(aligned_codes)) if declared_universe > 0 else 0
        )
        seen = {str(it["stock_code"]) for it in ledger_items}
        merged: List[Dict[str, Any]] = list(ledger_items)
        for item in file_items:
            code = str(item["stock_code"])
            if code in seen:
                continue
            seen.add(code)
            merged.append(item)
        file_cohort = len(merged) - len(ledger_items)
        # 三口径百分位 / 综合分在样本加载时算一次（与排序无关、只依赖样本本身），
        # rank / export / 所有口径切换共用，避免每次请求重复排序归一。
        basis_sizes = _annotate_composite(merged)
        self_check = _self_check(
            conn,
            target_date,
            merged_codes=file_cohort,
            file_generated_at=file_generated_at,
            universe_size=universe_size,
        )
    finally:
        conn.close()

    snapshot = {
        "items": merged,
        "excluded_fallback": excluded_fallback,
        "self_check": self_check,
        "file_cohort": file_cohort,
        "universe_size": universe_size,
        "basis_sizes": basis_sizes,
    }
    with _SNAPSHOT_LOCK:
        if len(_SNAPSHOT_CACHE) >= _SNAPSHOT_MAX_ENTRIES:
            _SNAPSHOT_CACHE.clear()
        _SNAPSHOT_CACHE[key] = snapshot
    return snapshot


def rank(
    target_date: Optional[str] = None,
    limit: int = DEFAULT_LIMIT,
    tier: str = "all",
    basis: str = "prev_close",
    accuracy: str = "all",
) -> Dict[str, Any]:
    """返回 `{target_date, as_of, cohort_size, stats, gainers, losers, caliber}`；库不可用时 `error`。

    ``basis`` 决定**排序依据**，必须与前端展示的列一致，否则会出现"标签写开→收、
    实际按前收→收排"的错位：
      · ``prev_close``   前收→收盘（默认，持仓口径）
      · ``open_to_close`` 开→收（日内口径）
      · ``low_to_close`` 低→收
      · ``composite``    综合强度：三口径全样本百分位（0~100）的等权平均
    ``accuracy='high'`` 时只在**近 3 期准确率与精准率都达标**的票里排名
    （门槛见 ``HIGH_ACCURACY_RULE``）；全市场分布 ``stats`` 仍按未过滤样本统计，
    避免把「全市场」悄悄换成「高精度子集」。
    排名始终在**该目标日全量可用样本**上完成，再截取前 N；`limit` 只影响返回条数，
    不影响名次（无抽样）。每行都带 ``pct_*`` / ``composite_score`` / ``composite_rank``，
    因此单口径榜也能直接读到「同一把尺子」下的综合名次。
    """
    size = max(1, min(int(limit or DEFAULT_LIMIT), 50))
    tier_filter = _normalize_tier(tier)
    accuracy_filter = _normalize_accuracy(accuracy)
    path = _ledger_path()
    auto_target = target_date is None
    latest_ledger_target = None
    latest_ledger_samples = None
    latest_ledger_threshold = None
    latest_ledger_progress = None
    try:
        conn = _open_ledger(path)
        try:
            latest_ledger_target = _latest_ledger_target_date(conn)
            target_date = _resolve_target_date(conn, target_date)
            latest_ledger_samples, latest_ledger_threshold, latest_ledger_progress = _latest_ledger_gap(
                conn, target_date, latest_ledger_target
            )
        finally:
            conn.close()
        if not target_date:
            return {"target_date": None, "cohort_size": 0, "gainers": [], "losers": [],
                    "caliber": "台账为空", "tier": tier_filter, "excluded_fallback": 0,
                    "accuracy": accuracy_filter, "accuracy_rule": HIGH_ACCURACY_RULE,
                    "accuracy_excluded": 0, "accuracy_filtered_size": 0,
                    "self_check": {"status": "fail", "checked_at": _now().isoformat(timespec="seconds"),
                                   "summary": "台账为空，无样本可自检", "cohort_size": 0, "raw_rows": 0,
                                   "usable_rows": 0, "prev_target_date": None, "prev_cohort_size": None,
                                   "checks": [{"key": "cohort", "label": "样本量", "level": "fail",
                                               "detail": "台账里没有任何目标日"}]}}
        snapshot = _load_snapshot(path, target_date, tier_filter)
    except Exception as exc:  # noqa: BLE001 - 只读失败不抛给前端
        error_code = _classify_ledger_error(exc)
        logger.warning("[four-price-rank] 读取台账失败(%s): %s", error_code, exc)
        return {"target_date": target_date, "cohort_size": 0, "gainers": [], "losers": [],
                "error": str(exc), "error_code": error_code, "tier": tier_filter,
                "excluded_fallback": 0,
                "accuracy": accuracy_filter, "accuracy_rule": HIGH_ACCURACY_RULE,
                "accuracy_excluded": 0, "accuracy_filtered_size": 0,
                "self_check": {"status": "fail", "checked_at": _now().isoformat(timespec="seconds"),
                               "summary": "台账读取失败，自检未执行", "cohort_size": 0, "raw_rows": 0,
                               "usable_rows": 0, "prev_target_date": None, "prev_cohort_size": None,
                               "checks": [{"key": "ledger", "label": "台账读取", "level": "fail",
                                           "detail": str(exc)[:200]}]}}

    items: List[Dict[str, Any]] = snapshot["items"]
    excluded_fallback: int = snapshot["excluded_fallback"]
    self_check: Dict[str, Any] = snapshot["self_check"]
    basis_name = _normalize_basis(basis)
    sort_key = _BASIS_FIELDS.get(basis_name, _BASIS_FIELDS["prev_close"])
    # 排序依据缺失的行无法参与该口径排名（例如缺预测开盘），单独计数并排除，
    # 避免它们被当成 0% 挤进涨/跌榜两端。
    rankable_all = [it for it in items if it.get(sort_key) is not None]
    rankable = rankable_all
    accuracy_excluded = 0
    accuracy_map: Dict[str, Dict[str, Any]] = {}
    if accuracy_filter == "high":
        # 门槛在全量样本上判，再在剩下的票里取涨幅前 N / 跌幅前 N；
        # 精度只覆盖可核对的历史批次，新上市 / 从未回填的票会被剔除（这是预期行为）。
        accuracy_map = _accuracy_map(path, target_date)
        rankable = [
            it for it in rankable_all
            if _is_high_accuracy(_lookup_accuracy(accuracy_map, it["stock_code"]))
        ]
        accuracy_excluded = len(rankable_all) - len(rankable)
    ordered = sorted(rankable, key=lambda it: float(it[sort_key]))
    gainers = list(reversed(ordered[-size:]))     # 涨幅最大在前
    losers = ordered[:size]                       # 跌幅最大在前
    # 「最近 3 期」精度摘要：每行附带该票最近 3 个目标日的定级分布 / MAPE / 区间覆盖，
    # 让「预期涨得最猛」与「最近预测准不准」能同屏判断，而不是只能看单日预期涨幅。
    # 摘要读失败不回滚榜单：排名本身与台账同源，精度列只是附加信息。
    try:
        from src.services.kronos.next_day_ledger import recent_accuracy_by_code

        recent_map = recent_accuracy_by_code(
            [it["stock_code"] for it in (*gainers, *losers)],
            anchor_date=target_date,
        )
    except Exception as exc:  # noqa: BLE001 - 精度摘要不可用不影响榜单
        logger.warning("[four-price-rank] 最近3期精度摘要不可用: %s", exc)
        recent_map = {}
    if accuracy_map:
        # 高精度模式已算过全市场摘要（含这 20 行），直接复用，避免重复查台账
        recent_map = accuracy_map
    for it in (*gainers, *losers):
        # 全量四价文件里的代码可能带 .SH/.SZ 后缀，台账口径是 6 位裸代码
        it["recent_accuracy"] = _lookup_accuracy(recent_map, it["stock_code"])
    return {
        "target_date": target_date,
        "as_of": max((it["predicted_at"] or "" for it in items), default=None),
        "cohort_size": len(items),
        "ranked_size": len(rankable_all),
        "basis": basis_name,
        "accuracy": accuracy_filter,
        "accuracy_rule": HIGH_ACCURACY_RULE,
        "accuracy_excluded": accuracy_excluded,
        "accuracy_filtered_size": len(rankable),
        # 全市场分布 + 榜单聚合：与上面名次同一份 rankable / sort_key，前端不再另算
        "stats": _aggregate_stats(rankable_all, basis_name, sort_key, gainers, losers),
        "gainers": gainers,
        "losers": losers,
        "caliber": CALIBER,
        "tier": tier_filter,
        "excluded_fallback": excluded_fallback,
        # 样本来源：台账不足时已并入全量四价文件；前端据此说明"为什么样本变全了"
        "cohort_source": "ledger+full" if snapshot.get("file_cohort") else "ledger",
        "file_cohort_size": int(snapshot.get("file_cohort") or 0),
        # 全市场口径：universe 来自全量四价文件；coverage 是合并样本对 universe 的占比。
        "universe_size": int(snapshot.get("universe_size") or 0),
        # 各口径的有效样本量：三口径可比较名次都基于各自的全样本百分位，
        # 前端悬停/导出要把「第 X 名 / N」的 N 说清楚（缺开盘/最低价的票会少算）。
        "basis_sizes": snapshot.get("basis_sizes") or {},
        "coverage_pct": (
            round(len(items) / snapshot["universe_size"] * 100.0, 2)
            if int(snapshot.get("universe_size") or 0) > 0 else None
        ),
        # 默认目标日若跳过了台账里更小的批次（如盘中监控仅 28 只），显式回传原因，
        # 避免前端把「目标日不是最新」误读成数据陈旧。
        "latest_ledger_target_date": latest_ledger_target,
        "latest_ledger_cohort_size": latest_ledger_samples,
        "latest_ledger_threshold": latest_ledger_threshold,
        "latest_ledger_progress_pct": latest_ledger_progress,
        "target_date_source": "explicit" if not auto_target else "auto",
        "target_date_fallback": bool(
            auto_target
            and latest_ledger_target
            and str(target_date) != str(latest_ledger_target)
        ),
        "self_check": self_check,
    }


#: 导出 CSV 的列（顺序即展示顺序；全部走 `_row_to_item` 的字段名）
_CSV_COLUMNS = [
    "stock_code", "stock_name", "target_date", "predicted_at", "engine_tier",
    "anchor_close", "open", "high", "low", "close", "expected_pct",
    # 日内两条路径单独成列：开→收与低→收各自可排序、可筛选，不再只存在于展示文案里
    "open_to_close_pct", "low_to_close_pct",
    # 三口径全样本百分位与综合分/综合名次：跨口径可比较的同一把尺子
    "pct_prev_close", "pct_open_to_close", "pct_low_to_close",
    "composite_score", "composite_rank",
    "amplitude_pct", "prob_up", "dev_close_pct", "dev_high_pct", "dev_low_pct",
    # 近 3 期精度（高精度过滤的依据）：导出后可直接按这两率复核/二次筛选
    "recent_verified", "recent_precise_pct", "recent_accurate_pct",
]


def render_csv(rows: List[Dict[str, Any]]) -> str:
    """把导出行渲染成 CSV 文本（BOM 由调用方决定加不加，与 `next_day_ledger.render_csv` 一致）。"""
    import csv
    import io

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=_CSV_COLUMNS, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return buf.getvalue()


def export_rows(
    target_date: Optional[str] = None,
    tier: str = "all",
    basis: str = "prev_close",
    accuracy: str = "all",
) -> Dict[str, Any]:
    """返回**全量**可用标的（每只票取最新一次写入），按 ``basis`` 从高到低。

    为什么单独给一个出口：``rank()`` 的 ``limit`` 上限是 50（面板只展示前 5/后 5），
    但"想看全市场 5373 只的预期涨跌"是合理诉求（导出后自己排、自己过滤档位）。
    口径与 ``rank()`` **完全一致**（同一段 SQL / 同一个 `_row_to_item`），不另算一套。
    ``tier='strict'`` 时同样只导引擎/面板两档。

    ``basis`` 与榜单的排序口径同源：``prev_close``（默认）/ ``open_to_close`` /
    ``low_to_close`` / ``composite``（三口径百分位等权平均）。导出文件同时包含
    三列原始涨幅与 ``pct_*`` / ``composite_score`` / ``composite_rank``，便于在 Excel
    里独立复核任一排序，也能直接按综合名次筛选。

    ``accuracy='high'`` 时只导满足 ``HIGH_ACCURACY_RULE`` 的票；每行都会带上
    ``recent_verified`` / ``recent_precise_pct`` / ``recent_accurate_pct``，
    让文件本身能解释「为什么这只票算准」，不必回面板核对。
    """
    tier_filter = _normalize_tier(tier)
    basis_filter = _normalize_basis(basis)
    accuracy_filter = _normalize_accuracy(accuracy)
    path = _ledger_path()
    latest_ledger_target = None
    latest_ledger_samples = None
    latest_ledger_threshold = None
    latest_ledger_progress = None
    try:
        conn = _open_ledger(path)
        try:
            latest_ledger_target = _latest_ledger_target_date(conn)
            resolved = _resolve_target_date(conn, target_date)
            latest_ledger_samples, latest_ledger_threshold, latest_ledger_progress = _latest_ledger_gap(
                conn, resolved, latest_ledger_target
            )
        finally:
            conn.close()
        if not resolved:
            return {"target_date": None, "cohort_size": 0, "as_of": None, "rows": [],
                    "caliber": "台账为空", "tier": tier_filter, "basis": basis_filter,
                    "accuracy": accuracy_filter, "accuracy_rule": HIGH_ACCURACY_RULE,
                    "accuracy_excluded": 0}
        # 复制一份再排序：缓存里的 items 是多个口径共享的，不能被原地排序污染
        snapshot = _load_snapshot(path, resolved, tier_filter)
        items = list(snapshot["items"])
    except Exception as exc:  # noqa: BLE001 - 只读失败不抛给调用方
        error_code = _classify_ledger_error(exc)
        logger.warning("[four-price-rank] 导出读取台账失败(%s): %s", error_code, exc)
        return {"target_date": target_date, "cohort_size": 0, "as_of": None, "rows": [],
                "error": str(exc), "error_code": error_code, "caliber": "台账读取失败",
                "tier": tier_filter, "basis": basis_filter,
                "accuracy": accuracy_filter, "accuracy_rule": HIGH_ACCURACY_RULE,
                "accuracy_excluded": 0}

    # 精度两率来自整市场摘要（台账里没有现成列），按台账版本缓存，与 rank() 共用。
    # 即使没开高精度过滤也算：导出文件要能自证「准不准」，否则筛完也说不清依据。
    accuracy_map = _accuracy_map(path, resolved)
    accuracy_excluded = 0
    if accuracy_filter == "high":
        kept = [
            it for it in items
            if _is_high_accuracy(_lookup_accuracy(accuracy_map, it["stock_code"]))
        ]
        accuracy_excluded = len(items) - len(kept)
        items = kept
    for it in items:
        acc = _lookup_accuracy(accuracy_map, it["stock_code"])
        rates = _accuracy_rates(acc)
        it["recent_verified"] = int(acc.get("verified") or 0) if acc else ""
        it["recent_precise_pct"] = round(rates[1] * 100, 1) if rates else ""
        it["recent_accurate_pct"] = round(rates[0] * 100, 1) if rates else ""

    # 与 rank() 共用 `_BASIS_FIELDS`：排序依据缺失的行沉底，不折成 0% 混进榜首/榜尾。
    sort_key = _BASIS_FIELDS[basis_filter]
    items.sort(
        key=lambda it: it.get(sort_key) if it.get(sort_key) is not None else float("-inf"),
        reverse=True,
    )
    return {
        "target_date": resolved,
        "cohort_size": len(items),
        "as_of": max((it["predicted_at"] or "" for it in items), default=None),
        "rows": items,
        "caliber": CALIBER,
        "tier": tier_filter,
        "basis": basis_filter,
        "accuracy": accuracy_filter,
        "accuracy_rule": HIGH_ACCURACY_RULE,
        "accuracy_excluded": accuracy_excluded,
        "cohort_source": "ledger+full" if snapshot.get("file_cohort") else "ledger",
        "file_cohort_size": int(snapshot.get("file_cohort") or 0),
        "universe_size": int(snapshot.get("universe_size") or 0),
        "basis_sizes": snapshot.get("basis_sizes") or {},
        "coverage_pct": (
            round(len(items) / snapshot["universe_size"] * 100.0, 2)
            if int(snapshot.get("universe_size") or 0) > 0 else None
        ),
        "latest_ledger_target_date": latest_ledger_target,
        "latest_ledger_cohort_size": latest_ledger_samples,
        "latest_ledger_threshold": latest_ledger_threshold,
        "latest_ledger_progress_pct": latest_ledger_progress,
        "target_date_fallback": bool(
            target_date is None
            and latest_ledger_target
            and str(resolved) != str(latest_ledger_target)
        ),
    }
