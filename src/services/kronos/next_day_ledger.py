# -*- coding: utf-8 -*-
"""「下一交易日预测」历史留存台账（不可修改 + 滚动保留一月 + 偏离核对）。

设计要点
--------
1. **独立 SQLite 文件**（默认 ``data/kronos_next_day_ledger.db``）：不参与主库
   SQLAlchemy 元数据与迁移，避免与服务端 107 张表耦合。
2. **不可修改**：预测字段只在首次写入时落库（``UNIQUE(stock_code, target_date)`` +
   ``INSERT OR IGNORE``）；同一标的同一目标日重复生成时**保留首条**，绝不覆盖。
   因此盘中重算不会篡改当日已留存的预测，日后核对的是「当时到底给了什么」。
3. **滚动保留一月**：写入后自动清理 ``as_of_date`` 早于 N 天（默认 30）的行。
4. **偏离核对**：目标交易日收盘后，从本地仓库 ``warehouse.duckdb`` 回填真实
   OHLC，并计算逐字段偏离（预测−实际）/实际×100，指出偏离最大的字段。
   回填只写 ``actual_*``/``dev_*``，且只在该列尚为空时写一次（二次校验不覆盖）。
   **基准口径 = 面板四价优先**（``base_*``/``base_source``）：同一 (标的, 目标日)
   上只要有评分快照的面板档（融合台账），就用它作为对比基准；没有面板档的标的
   才退回本行自身留存口径。留存在先、展示在后时（例如每夜全盘留存的引擎行先落库、
   面板档后生成），这一条保证「表里显示的四价」与「偏离/定级/统计用的四价」同源。
5. **诊断模式不写库**：``KRONOS_NEXT_DAY_LEDGER_DISABLE_WRITE=1`` 时 ``record_forecast``
   直接跳过写入。复现类排查（例如 monkeypatch 历史数据后重跑 ``forecast_klines``）
   必须打开该开关，否则会把不可能在线上出现的记录混进生产留存、污染回测统计。
6. **入库校验状态**：每条留存行带 ``validation_status``（``passed``/``warning``/
   ``failed``/``pending``/``skipped``）。写入时按四价静态合规性定 ``passed``/``failed``；
   盘后回测与 ``validate`` 命令按偏离定级刷新，并产出四价收缩系数建议
   （:func:`suggest_model_params`，仅建议、不自动改写配置）。

CLI（便于日后核对与调参）::

    .venv/bin/python -m src.services.kronos.next_day_ledger verify
    .venv/bin/python -m src.services.kronos.next_day_ledger list --code 600641
    .venv/bin/python -m src.services.kronos.next_day_ledger stats --days 30
    .venv/bin/python -m src.services.kronos.next_day_ledger validate --days 30
    .venv/bin/python -m src.services.kronos.next_day_ledger export --days 30
    .venv/bin/python -m src.services.kronos.next_day_ledger backtest
    .venv/bin/python -m src.services.kronos.next_day_ledger prune

注意：台账按设计**不可修改**，模块刻意不提供删除接口。确需清理误写入的记录时，
请走显式的人工 SQL（见文档说明），不要为此新增对外删除 API。
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import sqlite3
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional
from zoneinfo import ZoneInfo

from src.db.sqlite_connect import connect_sqlite
from src.services.kronos.anchor_guard import anchor_guard_enabled, check_anchor
from src.services.ledger_base import connect_ledger, prune_ledger, round_number
from src.utils.duckdb_read import open_duckdb_readonly
from src.utils.env import env_float_bounded as _env_float
from src.utils.env import env_int

logger = logging.getLogger("KronosNextDayLedger")


def _env_int(name: str, default: int, *, minimum: int, maximum: int) -> int:
    # 薄委托：私有历史语义（int(raw) 严格解析）由公共 env_int(strict=True) 承载。
    return env_int(name, default, minimum=minimum, maximum=maximum, strict=True)


# ── 时间倒挂拒写告警节流（2026-12-24）────────────────────────────────────────
# 批量落库跨午夜后会整批触发「目标日早于写入日」，逐只 WARNING 曾在最近 20MB
# 服务日志里占到 86%（88,663/102,021 行），把真正需要关注的告警淹没，也把
# server_guard.log 撑到 600MB+。这里把同一 (写入日, 目标日) 组合收敛为：
# 首次完整打印一条，之后每间隔 N 秒（默认 60s）汇总一次拒写条数。
# 置 0 可关闭节流恢复逐条告警（排障时使用）。
_INVERSION_LOG_INTERVAL_SEC = _env_float(
    "KRONOS_NDL_INVERSION_LOG_INTERVAL_SEC", 60.0, minimum=0.0, maximum=3600.0
)
_inversion_log_lock = threading.Lock()
_inversion_log_state: Dict[str, Any] = {
    "key": None,      # 当前聚合的 (write_day, target)
    "pending": 0,     # 自上次输出以来折叠的拒写条数
    "last_ts": 0.0,   # 上次输出时刻（monotonic）
}


def _log_inversion_rejected(code: str, target: str, write_day: str) -> None:
    """记录一次时间倒挂拒写；同一 (写入日, 目标日) 按间隔聚合，避免刷屏。"""
    if _INVERSION_LOG_INTERVAL_SEC <= 0:
        logger.warning(
            "[NDL] 拒绝写入时间倒挂记录 %s：目标日 %s 早于写入日 %s（台账只记下一交易日预测）",
            code, target, write_day,
        )
        return

    key = (write_day, target)
    now = time.monotonic()
    with _inversion_log_lock:
        state = _inversion_log_state
        if state["key"] != key:
            prev_key = state["key"]
            prev_pending = int(state["pending"])
            if prev_key is not None and prev_pending > 0:
                logger.warning(
                    "[NDL] 时间倒挂拒写汇总：写入日 %s / 目标日 %s 另有 %d 条已折叠",
                    prev_key[0], prev_key[1], prev_pending,
                )
            state["key"] = key
            state["pending"] = 0
            state["last_ts"] = now
            logger.warning(
                "[NDL] 拒绝写入时间倒挂记录 %s：目标日 %s 早于写入日 %s（台账只记下一交易日预测）；"
                "同一批次后续拒写将每 %ds 汇总一次",
                code, target, write_day, int(_INVERSION_LOG_INTERVAL_SEC),
            )
            return
        state["pending"] += 1
        if now - float(state["last_ts"]) < _INVERSION_LOG_INTERVAL_SEC:
            return
        pending = int(state["pending"])
        state["pending"] = 0
        state["last_ts"] = now
    logger.warning(
        "[NDL] 时间倒挂拒写持续中：目标日 %s 早于写入日 %s，近 %ds 内又拒写 %d 条（明细已折叠）",
        target, write_day, int(_INVERSION_LOG_INTERVAL_SEC), pending,
    )


# 保留天数（「最多一月」）与台账文件路径，均可用环境变量覆盖。
_LEDGER_KEEP_DAYS = _env_int("KRONOS_NEXT_DAY_LEDGER_DAYS", 30, minimum=1, maximum=3650)


def _today() -> date:
    """台账保留窗口的基准日（默认真实今天）。

    单独抽成函数是为了让「窗口相关」用例能固定时钟：保留窗口、列表查询和统计
    都按同一基准日计算，避免夹具日期随真实日期推移滑出窗口后无声失效。
    """
    return date.today()


# ── 收盘后自动回测的定级阈值（收盘价相对偏离绝对值，%）───────────────────────
# 精准 / 标准 / 偏离 / 错误 四档；方向反转（预测涨实际跌，或反之）一律判「错误」。
# 阈值取自实盘精度基线：验收 MAPE ≈ 2.2%，故 1% 内算精准、2.5% 内算标准。
_GRADE_EXACT_PCT = _env_float(
    "KRONOS_NEXT_DAY_GRADE_EXACT_PCT", 1.0, minimum=0.0, maximum=100.0
)
_GRADE_NORMAL_PCT = _env_float(
    "KRONOS_NEXT_DAY_GRADE_NORMAL_PCT", 2.5, minimum=0.0, maximum=100.0
)
_GRADE_DEVIATED_PCT = _env_float(
    "KRONOS_NEXT_DAY_GRADE_DEVIATED_PCT", 5.0, minimum=0.0, maximum=100.0
)

# 方向判定的中性死区（%）：预测收盘与昨收差得比它还近，就不构成方向判断。
# 为什么需要（2026-10-29 首次调优实验 D1b）：收盘改用「锚点优先」后预测值≈昨收，
# 若仍按「预测涨/跌」判方向，会把所有真实上涨日误判成「方向反转·错误」；
# 反过来，预测本身几乎持平却不判方向，也避免旧口径把噪声算成命中。
_GRADE_FLAT_PCT = _env_float(
    "KRONOS_NEXT_DAY_GRADE_FLAT_PCT", 0.05, minimum=0.0, maximum=5.0
)

# 「有效方向日」阈值（%）：真实收盘相对锚点变动小于它时算平盘噪声，不计方向能力。
# 定级与汇总必须共用同一个值，否则基线分母与定级分母会悄悄错开。
_DIRECTION_EFFECTIVE_MOVE_PCT = 0.2

# ── 入库校验状态与批量偏离校验（2026-10-30）──────────────────────────────────
# 每条新写入的预测 OHLC 都带一个校验状态标识（``validation_status``）：
#   passed   合规：四价齐全/为正、high/low 包络、未越过涨跌停、振幅合理；核对后定级为精准/标准
#   warning  偏离预警：核对后定级为「偏离」（|收盘偏离| ≤ KRONOS_NEXT_DAY_GRADE_DEVIATED_PCT）
#   failed   不合规：静态校验失败，或核对后定级为「错误」（超阈值 / 方向反转）
#   pending  待校验：真实四价尚未回填
#   skipped  不可核对：停牌/退市（见 ``unavailable_reason``）
VALIDATION_PASSED = "passed"
VALIDATION_WARNING = "warning"
VALIDATION_FAILED = "failed"
VALIDATION_PENDING = "pending"
VALIDATION_SKIPPED = "skipped"
VALIDATION_STATUSES = (
    VALIDATION_PASSED, VALIDATION_WARNING, VALIDATION_FAILED,
    VALIDATION_PENDING, VALIDATION_SKIPPED,
)
_GRADE_TO_VALIDATION = {
    "精准": VALIDATION_PASSED,
    "标准": VALIDATION_PASSED,
    "偏离": VALIDATION_WARNING,
    "错误": VALIDATION_FAILED,
}
#: 四价振幅上限（%）：与 ``acceptance.checks.MAX_AMPLITUDE_PCT`` 同口径，
#: 主板 10% / 创业板·科创板 20% / 北交所 30%，留 2.5 个点容差。
_VALIDATION_MAX_AMPLITUDE_PCT = 22.5
#: 参数建议准入样本量：与调优文档「n ≥ 20 才允许固化系数」一致。
_VALIDATION_MIN_SAMPLES = _env_int(
    "KRONOS_NEXT_DAY_VALIDATION_MIN_SAMPLES", 20, minimum=1, maximum=100000
)
#: 收缩系数的环境变量口径（值语义：pred = 锚点 + k × (raw − 锚点)，k 只允许 ≤ 1）。
_VALIDATION_SHRINK_ENVS = {
    "open": "KRONOS_NEXT_DAY_OPEN_ANCHOR",
    "high": "KRONOS_NEXT_DAY_HIGH_SHRINK",
    "low": "KRONOS_NEXT_DAY_LOW_SHRINK",
    "close": "KRONOS_NEXT_DAY_SHRINK",
}

# 自动回测窗口：仓库在 15:35 增量刷新、18:30 重试，故默认 18:40 之后跑。
_BACKTEST_START_MINUTE = _env_int(
    "KRONOS_NEXT_DAY_BACKTEST_START_MINUTE", 1120, minimum=0, maximum=1439
)
_BACKTEST_INTERVAL_SECONDS = _env_int(
    "KRONOS_NEXT_DAY_BACKTEST_INTERVAL_SECONDS", 300, minimum=5, maximum=86400
)
# 回测前置检查：仓库里「最近一个已收盘交易日」的日线行数低于该值即视为**尚未刷新**，
# 此时回填只能逐只走行情快照（慢且要反复打行情源），还会把「取不到当日 bar」误记成留白，
# 故整轮回测延后重试（不写 last_backtest_date）。默认 1000 行 ≈ 全市场 1/5。
_BACKTEST_MIN_BARS = _env_int(
    "KRONOS_NEXT_DAY_BACKTEST_MIN_BARS", 1000, minimum=0, maximum=100000
)

# ── 当日真实四价：本地仓库缺 bar 时的行情快照兜底 ───────────────────────────────
# 仓库（data/warehouse.duckdb）要等盘后增量刷新才落当日 K 线；一旦全市场刷新被上游限流/风控
# 拖住（2026-10-12 就是六源全挂、整轮 0 行入库），当日 bar 会一直缺位，台账就永远卡在
# 「待核对」——而那一格的真实值其实早就到手了（次日预测的锚点 close 就是它）。
# 兜底只在「target_day == 最近一个已收盘交易日」时启用：行情快照只代表最近一个交易日，
# 往更早的日期上套就是张冠李戴，宁可留白。
_LIVE_ACTUAL_ENABLED = str(os.getenv("KRONOS_NEXT_DAY_LIVE_ACTUAL", "1")).strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)
_LIVE_ACTUAL_CACHE_SECONDS = _env_int(
    "KRONOS_NEXT_DAY_LIVE_ACTUAL_CACHE_SECONDS", 600, minimum=0, maximum=86400
)
# 回填一轮就是几十上百条，快照取数之间留最小间隔，别再自己把行情源打到冷却。
_LIVE_ACTUAL_MIN_INTERVAL_SECONDS = _env_float(
    "KRONOS_NEXT_DAY_LIVE_ACTUAL_MIN_INTERVAL_SECONDS", 0.15, minimum=0.0, maximum=10.0
)
# 缓存条目上限：越过就顺手清掉过期的，长驻进程不会按天无限堆。
_LIVE_ACTUAL_CACHE_MAX_ENTRIES = _env_int(
    "KRONOS_NEXT_DAY_LIVE_ACTUAL_CACHE_MAX_ENTRIES", 2000, minimum=1, maximum=100000
)
_live_actual_cache: Dict[str, tuple] = {}
_live_actual_lock = threading.Lock()
_live_actual_last_call = 0.0

# 写次日预测的那一刻（锚点日刚收盘）顺手回填锚点日那一行，不必干等 18:40 的盘后回测。
_VERIFY_ON_RECORD = str(os.getenv("KRONOS_NEXT_DAY_VERIFY_ON_RECORD", "1")).strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)

# ⚠️ 重要（勿删）：pred_* / raw_* / model_raw_* / calibrated 系列字段是三层归因的
# 唯一历史凭证（旧校准口径 + 真实模型原始值）。融合方案只新增字段，不得删除或改名。
_SCHEMA = """
CREATE TABLE IF NOT EXISTS next_day_forecasts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    stock_code    TEXT    NOT NULL,
    stock_name    TEXT,
    as_of_date    TEXT    NOT NULL,   -- 数据截止日（预测锚点日）
    target_date   TEXT    NOT NULL,   -- 预测目标交易日
    predicted_at  TEXT    NOT NULL,   -- 预测生成时间
    market        TEXT,
    anchor_close  REAL    NOT NULL,   -- 锚点收盘（实时/收盘）
    shrink_k      REAL    NOT NULL,   -- 当时的幅度收缩系数
    pred_open     REAL, pred_high REAL, pred_low REAL, pred_close REAL,
    raw_open      REAL, raw_high  REAL, raw_low  REAL, raw_close  REAL,
    model_raw_open REAL, model_raw_high REAL, model_raw_low REAL, model_raw_close REAL,
    model_raw_physical_invalid INTEGER,
    model_raw_limit_clipped INTEGER,
    model_raw_gap_pct REAL,
    model_raw_amplitude_pct REAL,
    model_raw_first_bar_dispersion_pct REAL,
    consensus_score REAL,
    path_calibration_factor REAL,
    regime        TEXT,
    confidence    REAL,
    range_low     REAL, range_high REAL,
    range_risk    TEXT,
    engine_tier   TEXT,               -- 预测口径：kronos / engine / random（系统设置单选）
    validation_status TEXT,           -- 入库校验状态：passed / warning / failed / pending / skipped
    prob_up       REAL,               -- 次日收涨概率（%，展示口径；启用校准时为校准后值）
    prob_raw      REAL,               -- 校准前的原始概率（%），供再拟合与回滚归因
    prob_source   TEXT,               -- sample-frequency = 采样频率 / model-band = 模型自身区间口径
    prob_sigma_pct REAL,              -- 该概率使用的单日相对 σ（%），供逐日核对与再校准
    prob_market_prior REAL,           -- 次日大盘预报给出的市场先验概率（%），仅留痕
    sample_high   REAL,               -- 样本分位口径的次日最高（采样档才有），仅留痕对照
    sample_low    REAL,               -- 样本分位口径的次日最低（采样档才有），仅留痕对照
    sample_band_n INTEGER,            -- 参与分位计算的采样路径条数
    band_mode     TEXT,               -- 出库带宽口径：v3 / legacy / v2 / override；空 = 未加宽（面板/先验档）
    band_width_pre_pct REAL,          -- 加宽前预测带宽（占锚点 %）；空 = 未加宽或旧行
    -- 口径契约（2026-11-06）：锚点是否新鲜、这一行是正式档还是临时档、生成参数快照。
    -- 目的：让「预测为什么偏」可归因到锚点/参数，而不是只能看最终四价。
    anchor_source TEXT,               -- fresh / stale / unknown，见 anchor_freshness()
    row_state     TEXT,               -- canonical（锚点新鲜）/ provisional（锚点陈旧，可被覆盖）
    model_version TEXT,               -- 生成侧版本标识（panel / engine / 具体模型名）
    params_json   TEXT,               -- 生成时参数快照（JSON），供日后复现
    source_path   TEXT,               -- 产物来源（api / fourprice-all / panel / ...）
    -- 9:25 盘面重判留痕（2026-12-30）：竞价数据等级与重判四价，只更新既有预测行，
    -- 不新建预测行；用于按 auction_level 分层评估固定预测与重判的开盘精度。
    auction_level     TEXT,           -- real / proxy / missing
    auction_source    TEXT,           -- 竞价数据来源（auction_data / realtime_quote / ...）
    rejudge_method    TEXT,           -- rejudge_v1 / closed
    rejudge_checkpoint TEXT,          -- 9:25 / closed
    rejudge_open      REAL, rejudge_high REAL, rejudge_low REAL, rejudge_close REAL,
    rejudge_confidence REAL,
    rejudge_gap_pct   REAL,
    rejudge_overnight TEXT,           -- real / proxy / missing
    rejudge_at        TEXT,           -- 留痕写入时间（ISO）
    actual_open   REAL, actual_high REAL, actual_low REAL, actual_close REAL,
    dev_open_pct  REAL, dev_high_pct REAL, dev_low_pct REAL, dev_close_pct REAL,
    dev_close_abs REAL,
    verified_at   TEXT,
    unavailable_reason TEXT,          -- 非空 = 该行已判定「无法核对」（停牌/退市），不再计入待核对
    created_at    TEXT    NOT NULL,
    UNIQUE(stock_code, target_date)
);
CREATE INDEX IF NOT EXISTS idx_ndl_as_of ON next_day_forecasts(as_of_date);
CREATE TABLE IF NOT EXISTS ledger_meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
-- 覆盖审计（2026-11-06）：stale 锚点写入的行被新鲜锚点覆盖时，旧值不删除，
-- 原样留在这里。这样既修复「早批错误值永久锁定」，又保住「当时到底给了什么」。
CREATE TABLE IF NOT EXISTS next_day_supersedes (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    stock_code      TEXT NOT NULL,
    target_date     TEXT NOT NULL,
    superseded_at   TEXT NOT NULL,
    old_as_of_date  TEXT,
    old_anchor_close REAL,
    old_pred_close  REAL,
    old_predicted_at TEXT,
    old_engine_tier TEXT,
    old_anchor_source TEXT,
    reason          TEXT
);
"""

#: 写入列顺序（与 record_forecast 的 ``row`` 元组严格一一对应）。
_INSERT_COLUMNS = (
    "stock_code", "stock_name", "as_of_date", "target_date", "predicted_at", "market",
    "anchor_close", "shrink_k",
    "pred_open", "pred_high", "pred_low", "pred_close",
    "raw_open", "raw_high", "raw_low", "raw_close",
    "model_raw_open", "model_raw_high", "model_raw_low", "model_raw_close",
    "model_raw_physical_invalid", "model_raw_limit_clipped",
    "model_raw_gap_pct", "model_raw_amplitude_pct", "model_raw_first_bar_dispersion_pct",
    "consensus_score", "path_calibration_factor", "regime",
    "confidence", "range_low", "range_high", "range_risk", "engine_tier", "pred_direction",
    "validation_status",
    "prob_up", "prob_raw", "prob_source", "prob_sigma_pct", "prob_market_prior",
    "sample_high", "sample_low", "sample_band_n",
    "band_mode", "band_width_pre_pct", "created_at",
)


_DEFAULT_LEDGER_PATH = Path(__file__).resolve().parents[3] / "data" / "kronos_next_day_ledger.db"


def _ledger_path() -> Path:
    override = os.getenv("KRONOS_NEXT_DAY_LEDGER_PATH")
    if override:
        return Path(override)
    return _DEFAULT_LEDGER_PATH


def ledger_db_path() -> Path:
    """台账库路径的**公开口径**（供其他模块只读查询用，避免各自拼路径拼错）。

    为什么需要它：台账已独立成库，而 2026-10-16 线上核对发现公共池的
    ``get_stock_snapshot_readonly`` / ``is_predicted_up_day`` 仍在**池库**里查
    ``next_day_forecasts``（池库 67 张表里根本没有它），查询报错被静默吞掉，
    于是「池内行情 + 最近一次次日四价」这条设计长期只有行情那半截。
    """
    return _ledger_path()


def _warehouse_path() -> Path:
    override = os.getenv("MARKET_QUANT_WAREHOUSE_PATH")
    if override:
        return Path(override)
    here = Path(__file__).resolve()
    return here.parents[3] / "data" / "warehouse.duckdb"


# 增量列迁移：老库升级时 CREATE TABLE IF NOT EXISTS 不会补列，这里按需 ALTER。
_MIGRATION_COLUMNS = {
    "model_raw_open": "REAL",
    "model_raw_high": "REAL",
    "model_raw_low": "REAL",
    "model_raw_close": "REAL",
    "model_raw_physical_invalid": "INTEGER",
    "model_raw_limit_clipped": "INTEGER",
    "model_raw_gap_pct": "REAL",
    "model_raw_amplitude_pct": "REAL",
    "model_raw_first_bar_dispersion_pct": "REAL",
    "consensus_score": "REAL",
    "path_calibration_factor": "REAL",
    "regime": "TEXT",
    "engine_tier": "TEXT",
    "validation_status": "TEXT",
    "unavailable_reason": "TEXT",
    "prob_up": "REAL",
    # 2026-11-06：概率再校准上线后，prob_up 是校准后的展示值；没有 prob_raw 就无法
    # 区分「模型原始输出」与「校准结果」，再拟合会自我强化。旧库由 _ensure_columns 补列。
    "prob_raw": "REAL",
    "prob_source": "TEXT",
    "prob_sigma_pct": "REAL",
    "prob_market_prior": "REAL",
    "sample_high": "REAL",
    "sample_low": "REAL",
    "sample_band_n": "INTEGER",
    # 2026-10-29：这两列此前只存在于线上库、不在代码声明里（ad-hoc ALTER 遗留的孤儿列），
    # 结果是 pred_direction 永远为空、actual_quality_reason 只能靠手工写。
    # 现在收进正式 schema，由写入/核对路径自己维护。
    "pred_direction": "TEXT",
    "actual_quality_reason": "TEXT",
    # 2026-10-30：加宽前带宽与生效口径。此前只能从最终四价按 legacy 表反推，而该表在
    # 带宽 4.5%~6% 区间存在两组解（实测 3,282/6,692 行），walk-forward 复核有歧义。
    "band_mode": "TEXT",
    "band_width_pre_pct": "REAL",
    # 2026-11-06：锚点新鲜度 / 行状态 / 生成参数快照（口径契约，见 _SCHEMA 注释）。
    "anchor_source": "TEXT",
    "row_state": "TEXT",
    "model_version": "TEXT",
    "params_json": "TEXT",
    "source_path": "TEXT",
    # 2026-12-30：9:25 重判结果与竞价等级留痕
    "auction_level": "TEXT",
    "auction_source": "TEXT",
    "rejudge_method": "TEXT",
    "rejudge_checkpoint": "TEXT",
    "rejudge_open": "REAL",
    "rejudge_high": "REAL",
    "rejudge_low": "REAL",
    "rejudge_close": "REAL",
    "rejudge_confidence": "REAL",
    "rejudge_gap_pct": "REAL",
    "rejudge_overnight": "TEXT",
    "rejudge_at": "TEXT",
}


# 「无法核对」判定：仓库在该目标日至少要有这么多条日线，才认为仓库已覆盖该交易日。
# 低于此数说明仓库还没刷新到那天（或只有零星几根），此时绝不能判定个股无数据。
_UNAVAILABLE_MARKET_MIN_BARS = 1000
_UNAVAILABLE_REASON_SUSPENDED = "停牌/无数据"


_EXCHANGE_SUFFIXES = (".SH", ".SZ", ".BJ", ".SS")


def _canonical_code(raw: Any) -> str:
    """统一台账代码口径：6 位股票代码去掉交易所后缀（600623.SH → 600623）。

    审计 M10：kronos 台账领域键（剥尾缀但保留指数前缀式），行为基线见
    tests/test_next_day_ledger_code_normalization.py，有意独立。

    保留前缀式代码（如指数 SH000001）原样，避免与个股代码（000001）混淆。
    不同调用方传入的代码格式不一致时，会导致同一只股票在同一目标日留下多条台账，
    这里的归一化让「首次盘后留存、后续不覆盖」的判定真正生效。
    """
    text = str(raw or "").strip().upper()
    for suffix in _EXCHANGE_SUFFIXES:
        if text.endswith(suffix):
            base = text[: -len(suffix)]
            if len(base) == 6 and base.isdigit():
                return base
    return text


# ── 别名重复护栏（2026-10-29）───────────────────────────────────────────────
# 线上核对发现同一只股票每天被写两条：`000001`（engine 档）与 `SH000001`（kronos 档），
# 后者的 stock_name 是「平安银行」、anchor_close 与前者完全一致 —— 说明上游把用户输入的
# 指数式代码解析成了个股，却仍用原始前缀码落库。它不会被四价强弱榜选中（榜单只认裸 6 位），
# 但会虚增台账行数、污染 engine_tier 分层统计。
# 处理方式：前缀码写入前，若同目标日已存在「同锚点」的裸码行，则按既有的
# 「首次写入后不覆盖」契约直接跳过；真正的指数行（如 anchor≈3300 的上证指数）
# 不会命中该条件，仍按原样留存。
_ALIAS_PREFIXES = ("SH", "SZ")
_ALIAS_ANCHOR_TOLERANCE = 0.0005

# 实际四价与预测偏离过大时，标记为「待核」而不是当作真实预测误差（除权/行情错位）。
_ACTUAL_DEVIATION_REASON = "价格连续性异常（除权/行情错位待核）"
_ACTUAL_DEVIATION_LIMIT_PCT = _env_float(
    "KRONOS_NEXT_DAY_ACTUAL_DEVIATION_LIMIT", 25.0, minimum=5.0, maximum=200.0
)
# 历史核对修复（repair_verified）的容差：与仓库当日 bar 的相对偏差超过它才重写。
# 1% 足够吃掉不同数据源的舍入差异，又能抓住「写成了另一天」这类量级明显不符的值。
_REPAIR_TOLERANCE_PCT = _env_float(
    "KRONOS_NEXT_DAY_REPAIR_TOLERANCE_PCT", 1.0, minimum=0.1, maximum=20.0
)


def _alias_base_code(code: str) -> Optional[str]:
    """前缀码 → 裸 6 位代码（``SH000001`` → ``000001``）；非前缀码返回 ``None``。"""
    text = str(code or "").strip().upper().replace(".", "")
    if len(text) == 8 and text[:2] in _ALIAS_PREFIXES and text[2:].isdigit():
        return text[2:]
    return None


def _alias_row_exists(
    conn: sqlite3.Connection, base: str, target: str, anchor_close: float
) -> bool:
    """同目标日是否已存在同锚点的裸码行。"""
    row = conn.execute(
        "SELECT 1 FROM next_day_forecasts "
        "WHERE stock_code = ? AND target_date = ? AND abs(anchor_close - ?) < ? LIMIT 1",
        (base, target, float(anchor_close), _ALIAS_ANCHOR_TOLERANCE),
    ).fetchone()
    return row is not None


def _supersede_reason(
    existing: sqlite3.Row, *, new_anchor_day: str, freshness: str
) -> Optional[str]:
    """判断已有行是否允许被本次写入覆盖（仅针对「陈旧锚点」的临时行）。

    契约边界（重要）：
    - 只覆盖 ``anchor_source != fresh``（含历史 NULL 行）且锚点日**更早**的行；
    - 已回填真实四价的行一律不改写（历史凭证不可变）；
    - 新行必须自身是 fresh 锚点；
    - 关闭 ``KRONOS_NEXT_DAY_ALLOW_SUPERSEDE`` 时完全回到「首写永久锁定」。
    """
    if not _ALLOW_SUPERSEDE or freshness != ANCHOR_FRESH:
        return None
    if existing["actual_close"] is not None:
        return None
    if str(existing["anchor_source"] or "") == ANCHOR_FRESH:
        return None
    if str(existing["as_of_date"] or "") >= new_anchor_day:
        return None
    return "fresh-anchor supersedes stale-anchor provisional row"


def _archive_superseded(
    conn: sqlite3.Connection, existing: sqlite3.Row, *, reason: str
) -> None:
    """把将被覆盖的旧值原样留档（覆盖不删除历史）。"""
    conn.execute(
        """
        INSERT INTO next_day_supersedes (
            stock_code, target_date, superseded_at, old_as_of_date, old_anchor_close,
            old_pred_close, old_predicted_at, old_engine_tier, old_anchor_source, reason
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            existing["stock_code"], existing["target_date"],
            datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds"),
            existing["as_of_date"], existing["anchor_close"], existing["pred_close"],
            existing["predicted_at"], existing["engine_tier"],
            existing["anchor_source"], reason,
        ),
    )


def _ensure_columns(conn: sqlite3.Connection) -> None:
    existing = {row[1] for row in conn.execute("PRAGMA table_info(next_day_forecasts)")}
    for name, col_type in _MIGRATION_COLUMNS.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE next_day_forecasts ADD COLUMN {name} {col_type}")
            existing.add(name)
    # 盯盘/四价榜按目标日批量取「每票最新写入」的覆盖索引（放在列迁移之后建，
    # 避免老库尚未补 unavailable_reason 列时 CREATE INDEX 报错；列不全的极老库直接跳过）。
    # 唯一索引是 (stock_code, target_date)，只按 target_date 过滤要全索引扫描 11 万+ 条；
    # 该索引让 GROUP BY 子查询走覆盖索引（~50ms → ~30ms/次）。
    if {
        "target_date", "stock_code", "predicted_at",
        "anchor_close", "pred_close", "unavailable_reason",
    } <= existing:
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ndl_target ON next_day_forecasts("
            "target_date, stock_code, predicted_at, anchor_close, pred_close, unavailable_reason)"
        )
    conn.commit()


def _connect() -> sqlite3.Connection:
    return connect_ledger(_ledger_path(), _SCHEMA, ensure_columns=_ensure_columns)


def ensure_schema() -> None:
    """确保台账库与表结构就绪（只建库建表，不写预测行）。

    供「模块自动验收」的自动修复调用：库文件被误删、老库缺列时，无需人工介入即可恢复。
    """
    conn = _connect()
    conn.close()


def _connect_readonly() -> sqlite3.Connection:
    """只读连接：不建表、不补列、不改文件 mtime。

    榜单快照缓存按「台账文件版本」失效，若读精度摘要时走 :func:`_connect`，
    ``executescript(_SCHEMA)`` / ``_ensure_columns`` 会刷新文件时间戳，导致每次请求都
    重新全量扫榜；老库缺少索引列时还会直接抛错。这里显式用 ``mode=ro``。
    """
    conn = connect_sqlite(_ledger_path(), timeout=5, readonly=True, row_factory=True)
    return conn


def _iso_day(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        return value[:10]
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value)
    return text[:10]


# ── 锚点新鲜度 / 行状态（2026-11-06）─────────────────────────────────────────
# 口径：目标日的上一交易日才是合法锚点日。锚点日更早 = 这一行不是「下一交易日」
# 预测，而是数据滞后时的替代值，必须标成 provisional，允许被新鲜锚点的行覆盖。
ANCHOR_FRESH = "fresh"
ANCHOR_STALE = "stale"
ANCHOR_UNKNOWN = "unknown"
ROW_CANONICAL = "canonical"
ROW_PROVISIONAL = "provisional"

#: 是否允许「stale 锚点的临时行」被「fresh 锚点的正式行」覆盖（默认开）。
#: 关闭后回到旧的「首写永久锁定」语义。
_ALLOW_SUPERSEDE = str(
    os.getenv("KRONOS_NEXT_DAY_ALLOW_SUPERSEDE", "1")
).strip().lower() not in ("0", "false", "no", "off")
#: 锚点陈旧时是否直接拒写（默认关：宁可留一条带 provisional 标记的行，也不静默丢预测）。
_REJECT_STALE_ANCHOR = str(
    os.getenv("KRONOS_NEXT_DAY_REJECT_STALE_ANCHOR", "0")
).strip().lower() in ("1", "true", "yes", "on")


_PREV_TRADING_DAY_CACHE: Dict[tuple, Optional[date]] = {}


def _previous_trading_day(day: date, market: str) -> Optional[date]:
    """返回 ``day`` 之前最近的交易日；日历不可用时返回 ``None``（不阻断写入）。

    结果按 ``(day, market)`` 缓存：全市场批量落库一轮有几千行，但目标日只有个位数，
    逐个标的重复问交易日历会把「写台账」变成新的性能瓶颈。
    """
    key = (day, market)
    if key in _PREV_TRADING_DAY_CACHE:
        return _PREV_TRADING_DAY_CACHE[key]
    result: Optional[date] = None
    try:
        from src.core.trading_calendar import is_market_open
    except Exception:  # noqa: BLE001 - 日历不可用时不阻断主链路
        _PREV_TRADING_DAY_CACHE[key] = None
        return None
    cursor = day - timedelta(days=1)
    for _ in range(20):          # 覆盖春节/国庆长假
        try:
            if is_market_open(market, cursor):
                result = cursor
                break
        except Exception:  # noqa: BLE001
            result = None
            break
        cursor -= timedelta(days=1)
    _PREV_TRADING_DAY_CACHE[key] = result
    return result


def anchor_freshness(
    anchor_day: Any,
    target_day: Any,
    stock_code: str,
    market: Optional[str] = None,
) -> str:
    """判断锚点日是否为目标日的上一交易日（fresh / stale / unknown）。

    为什么必须单独成项：四价偏离的第一性来源是锚点，不是模型。锚点停在更早的
    交易日时，任何参数调优都在修正一个本来就不成立的输入。这里只做判定与留痕，
    是否拒写由 ``KRONOS_NEXT_DAY_REJECT_STALE_ANCHOR`` 决定。
    """
    try:
        anchor = date.fromisoformat(str(anchor_day)[:10])
        target = date.fromisoformat(str(target_day)[:10])
    except (TypeError, ValueError):
        return ANCHOR_UNKNOWN
    if market is None:
        try:
            from src.core.trading_calendar import get_market_for_stock
            market = get_market_for_stock(_canonical_code(stock_code)) or "cn"
        except Exception:  # noqa: BLE001
            market = "cn"
    expected = _previous_trading_day(target, str(market))
    if expected is None:
        return ANCHOR_UNKNOWN
    return ANCHOR_FRESH if anchor == expected else ANCHOR_STALE


def validate_forecast_contract(
    *,
    stock_code: str,
    as_of_date: Any,
    target_date: Any,
    anchor_close: Any = None,
    market: Optional[str] = None,
    now: Optional[datetime] = None,
    verify_price: bool = False,
    price_tolerance_pct: float = 0.5,
) -> Dict[str, Any]:
    """校验一条次日四价预测的「锚点 / 目标日 / 锚点价」口径是否自洽。

    为什么必须在**产物落盘前**校验：台账侧的 ``_should_retain_next_day_forecast``
    只拦「写台账」，``next_day_four_price_all.json`` 仍然照写。2026-11-10 跨午夜
    构建实测 4146/4153 行的 ``prev_close`` 等于 11-09 收盘、``as_of_date`` 却标成
    11-10——行情源把「前一交易日收盘」贴上了「今天」的标签，产物与台账因此错位一天，
    任何按日期对齐的回测都被污染。这里把口径判定收敛到一处，产物与台账共用。

    阻断项（``blocking``）：
    - ``missing_date``：锚点日或目标日缺失；
    - ``bad_date``：日期无法解析；
    - ``target_not_next_session``：目标日不是锚点日的下一交易日；
    - ``anchor_unfinished``：锚点是「今天」且今天尚未收盘（盘中/跨午夜快照）；
    - ``stale_anchor``：锚点不是目标日的上一交易日（仅在拒写开关开启时阻断）；
    - ``anchor_price_mismatch``：``verify_price=True`` 且锚点价与仓库该日收盘偏离超阈值。

    返回 ``{ok, issues, blocking, freshness, expected_target, anchor_actual_close,
    anchor_dev_pct}``。``ok`` 为 ``True`` 才允许进入产物与台账。
    """
    issues: List[str] = []
    blocking: List[str] = []
    result: Dict[str, Any] = {
        "ok": False,
        "issues": issues,
        "blocking": blocking,
        "freshness": ANCHOR_UNKNOWN,
        "expected_target": None,
        "anchor_actual_close": None,
        "anchor_dev_pct": None,
    }

    if not as_of_date or not target_date:
        issues.append("missing_date")
        blocking.append("missing_date")
        return result
    try:
        anchor = date.fromisoformat(str(as_of_date)[:10])
        target = date.fromisoformat(str(target_date)[:10])
    except (TypeError, ValueError):
        issues.append("bad_date")
        blocking.append("bad_date")
        return result

    if market is None:
        try:
            from src.core.trading_calendar import get_market_for_stock
            market = get_market_for_stock(_canonical_code(stock_code)) or "cn"
        except Exception:  # noqa: BLE001
            market = "cn"
    market = str(market)

    # 目标日必须正好是锚点日的下一交易日（不是"更晚某天"）。
    expected_target: Optional[date] = None
    try:
        from src.core.trading_calendar import nth_trading_day

        expected_target = nth_trading_day(market, anchor, 2)
    except Exception:  # noqa: BLE001 - 日历不可用时不阻断
        expected_target = None
    result["expected_target"] = expected_target.isoformat() if expected_target else None
    if expected_target is not None and target != expected_target:
        issues.append("target_not_next_session")
        blocking.append("target_not_next_session")

    # 锚点必须是「已经收盘」的交易日：跨午夜构建最常踩到的就是这一条。
    try:
        if _anchor_is_unfinished(anchor.isoformat(), market):
            issues.append("anchor_unfinished")
            blocking.append("anchor_unfinished")
    except Exception:  # noqa: BLE001
        pass

    freshness = anchor_freshness(as_of_date, target_date, stock_code, market)
    result["freshness"] = freshness
    if freshness == ANCHOR_STALE:
        issues.append("stale_anchor")
        if _REJECT_STALE_ANCHOR:
            blocking.append("stale_anchor")

    if verify_price and anchor_close:
        try:
            actual = _anchor_actual_close(_canonical_code(stock_code), anchor.isoformat())
        except Exception:  # noqa: BLE001
            actual = None
        if actual:
            dev = (float(anchor_close) / float(actual) - 1.0) * 100.0
            result["anchor_actual_close"] = float(actual)
            result["anchor_dev_pct"] = round(dev, 4)
            if abs(dev) > float(price_tolerance_pct):
                issues.append("anchor_price_mismatch")
                blocking.append("anchor_price_mismatch")

    result["ok"] = not blocking
    return result


def _params_snapshot() -> str:
    """记录生成时的四价参数快照（只收 KRONOS_NEXT_DAY_* 数值开关）。

    目的：日后复盘「同一只股票同一目标日为什么给了两组值」时，能直接看到当时的
    收缩系数/地板/带宽口径，而不是靠 .env 的当前值反推历史。
    """
    snapshot = {
        key: value for key, value in os.environ.items()
        if key.startswith("KRONOS_NEXT_DAY_") and value
        and "LEDGER" not in key and "BACKTEST" not in key
        and "LIVE_ACTUAL" not in key and "RETAIN" not in key
    }
    try:
        from src.services.kronos.service import (
            NEXT_DAY_HILO_SHRINK,
            NEXT_DAY_OPEN_ANCHOR,
            NEXT_DAY_SHRINK,
        )
        snapshot["_resolved"] = {
            "shrink": NEXT_DAY_SHRINK,
            "hilo_shrink": NEXT_DAY_HILO_SHRINK,
            "open_anchor": NEXT_DAY_OPEN_ANCHOR,
        }
    except Exception:  # noqa: BLE001 - 取不到就只留环境变量
        pass
    return json.dumps(snapshot, ensure_ascii=False, sort_keys=True)


def _record_time(value: Any = None) -> datetime:
    """Return a local naive timestamp for ledger writes.

    ``now`` is injectable so historical fixtures do not depend on the wall clock.
    Aware datetimes are normalized to Asia/Shanghai before the date guard runs.
    """
    if value is None:
        return datetime.now(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
    if isinstance(value, datetime):
        dt = value
        if dt.tzinfo is not None:
            dt = dt.astimezone(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
        return dt
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time())
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
        return parsed
    except (TypeError, ValueError):
        return datetime.now(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)


def _round(value: Any, digits: int = 3) -> Optional[float]:
    """保留原签名（默认 3 位），实际规整委托给公共底座。"""
    return round_number(value, digits)


def _compliance_issues(
    prices: Dict[str, Any],
    prev_close: Any,
    code: str,
    *,
    name: Optional[str] = None,
    as_of: Any = None,
) -> List[str]:
    """入库前的静态合规校验（复用 ``ohlc_forecast.validate_ohlc`` 硬约束）。

    校验项：四价齐全、价格为正、high/low 包络 open/close、不越过板块涨跌停，
    再叠加一条振幅上限（正常交易日不可能出现 22.5% 以上的日内振幅）。
    ``ohlc_forecast`` 不可用时按「不阻断写入」处理（返回空 = 无违规）。
    """
    try:
        from src.services.ohlc_forecast import price_limit_pct_for, validate_ohlc
    except Exception:  # noqa: BLE001 - 依赖不可用时不阻断主链路
        return []
    issues = list(
        validate_ohlc(
            {**prices, "prev_close": prev_close},
            price_limit_pct=price_limit_pct_for(code, name=name, as_of=as_of),
        )
    )
    if issues:
        return issues
    try:
        anchor = float(prev_close)
        high, low = float(prices.get("high")), float(prices.get("low"))
    except (TypeError, ValueError):
        return issues
    if anchor > 0 and (high - low) / anchor * 100.0 > _VALIDATION_MAX_AMPLITUDE_PCT:
        issues.append(f"振幅超过 {_VALIDATION_MAX_AMPLITUDE_PCT}%")
    return issues


def _write_validation_status(
    summary: Dict[str, Any],
    *,
    code: str,
    name: Optional[str] = None,
    as_of: Any = None,
) -> str:
    """写入时的静态校验结果：合规 → passed，任一硬约束不满足 → failed。

    写入阶段只看「四价本身是否自洽」，不看后期偏离——真实四价还没回填，
    偏离定级由盘后 :func:`validate_ledger` 统一补齐（会覆盖这里的状态）。
    """
    prices = {key: summary.get(f"next_day_{key}") for key in ("open", "high", "low", "close")}
    issues = _compliance_issues(
        prices,
        summary.get("last_close"),
        code,
        name=name,
        as_of=as_of,
    )
    return VALIDATION_FAILED if issues else VALIDATION_PASSED


def validation_status_for_row(row: Dict[str, Any]) -> str:
    """按预设偏离判定规则算出一条台账行应有的校验状态（幂等，可重复计算）。

    真实四价尚未回填时保留写入阶段的静态合规结论（``passed`` / ``failed``），
    避免「静态校验失败」被 ``pending`` 掩盖；读到真实四价后一律按偏离定级覆盖。
    """
    if not row.get("actual_close"):
        if row.get("unavailable_reason"):
            return VALIDATION_SKIPPED
        current = str(row.get("validation_status") or "")
        if current in (VALIDATION_PASSED, VALIDATION_FAILED):
            return current
        return VALIDATION_PENDING
    if _is_quality_excluded(row):
        # 真实值不可比（除权/行情错位）：不参与合规率统计，标为 skipped 而非 warning。
        return VALIDATION_SKIPPED
    grade = grade_row(row).get("grade")
    return _GRADE_TO_VALIDATION.get(str(grade), VALIDATION_WARNING)


def suggest_model_params(
    rows: List[Dict[str, Any]], *, min_samples: Optional[int] = None
) -> Dict[str, Any]:
    """从已核对的 engine 档样本反推四价收缩系数建议值（只给建议，不改运行配置）。

    口径与 ``scripts/tune_next_day_calibration.py`` 一致：收缩后的预测是
    ``锚点 + k × (raw − 锚点)``，因此让预测命中真实值的最优 ``k`` 为
    ``median((actual − 锚点) / (raw − 锚点))``。只用 ``engine`` 档：幅度收缩
    只作用于确定性引擎，面板档的 raw 与展示不同源。``|raw − 锚点|`` 过小的行
    无法反推，直接剔除；样本不足 ``min_samples`` 时明确标注 ``insufficient_sample``。
    """
    import numpy as np

    need = int(_VALIDATION_MIN_SAMPLES if min_samples is None else min_samples)
    samples = [
        row for row in rows
        if str(row.get("engine_tier") or "") == "engine"
        and row.get("actual_close") and row.get("anchor_close")
        and not _is_quality_excluded(row)
    ]
    if len(samples) < need:
        return {
            "status": "insufficient_sample",
            "scope": "engine",
            "samples": len(samples),
            "min_samples": need,
            "suggestions": {},
        }
    suggestions: Dict[str, Any] = {}
    for field, env_name in _VALIDATION_SHRINK_ENVS.items():
        ratios: List[float] = []
        for row in samples:
            raw = row.get(f"raw_{field}")
            actual = row.get(f"actual_{field}")
            try:
                anchor = float(row["anchor_close"])
                raw_f, actual_f = float(raw), float(actual)
            except (TypeError, ValueError):
                continue
            gap = raw_f - anchor
            if abs(gap) <= max(abs(anchor) * 5e-5, 1e-6):
                continue
            ratios.append((actual_f - anchor) / gap)
        if len(ratios) < need:
            suggestions[env_name] = {"status": "insufficient_sample", "samples": len(ratios)}
            continue
        # 收缩系数只允许 0~1；>1 会被调用侧夹回，宁可给出可执行范围内的值
        suggested = round(max(0.0, min(1.0, float(np.median(ratios)))), 3)
        suggestions[env_name] = {
            "status": "ok",
            "samples": len(ratios),
            "suggested_k": suggested,
            "current_env": os.getenv(env_name),
        }
    return {
        "status": "ok",
        "scope": "engine",
        "samples": len(samples),
        "min_samples": need,
        "suggestions": suggestions,
    }


def validate_ledger(
    *, days: Optional[int] = None, code: Optional[str] = None, with_precision: bool = True
) -> Dict[str, Any]:
    """对留存台账执行全量批量偏离度校验，回写 ``validation_status`` 并产出参数建议。

    判定规则直接复用盘后回测的定级口径（:func:`grade_row`）：
    精准/标准 → ``passed``，偏离 → ``warning``，错误 → ``failed``；
    未回填真实四价 → ``pending``（停牌/退市 → ``skipped``）。
    校验结果同时落 ``ledger_meta``（``last_validation_at`` / ``last_validation_summary``），
    参数建议只是建议值，不自动改写代码或环境变量——与调优脚本的既定口径一致。
    """
    statuses: Dict[str, int] = dict.fromkeys(VALIDATION_STATUSES, 0)
    desired: Dict[int, str] = {}
    param_rows: List[Dict[str, Any]] = []
    total = 0
    # 全量遍历：list_recent 有条数上限，批量校验不能只覆盖最近一段。
    for row in _iter_ledger_rows(code=code, days=days):
        total += 1
        status = row["validation_status"]
        statuses[status] = statuses.get(status, 0) + 1
        desired[int(row["id"])] = status
        if str(row.get("engine_tier") or "") == "engine":
            # 参数反推只需要锚点 + 四价，避免把全量完整行留在内存里。
            param_rows.append({
                "engine_tier": row.get("engine_tier"),
                "anchor_close": row.get("anchor_close"),
                "actual_close": row.get("actual_close"),
                **{
                    f"raw_{field}": row.get(f"raw_{field}")
                    for field in ("open", "high", "low", "close")
                },
                **{
                    f"actual_{field}": row.get(f"actual_{field}")
                    for field in ("open", "high", "low", "close")
                },
            })

    # 迭代返回的是「即时计算值」，不能拿它和期望值比较（必然相等）；
    # 这里回查库里的存量状态，只对真正发生变化的行执行 UPDATE。
    updates: List[tuple] = []
    conn = _connect()
    try:
        stored: Dict[int, str] = {}
        ids = list(desired)
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            sql = (
                "SELECT id, validation_status FROM next_day_forecasts WHERE id IN ("
                + ", ".join(["?"] * len(chunk)) + ")"
            )
            for rid, status in conn.execute(sql, chunk).fetchall():
                stored[int(rid)] = str(status or "")
        updates = [
            (status, rid) for rid, status in desired.items()
            if stored.get(rid, "") != status
        ]
        if updates:
            conn.executemany(
                "UPDATE next_day_forecasts SET validation_status = ? WHERE id = ?", updates
            )
            conn.commit()
    finally:
        conn.close()

    checked = total - statuses[VALIDATION_PENDING] - statuses[VALIDATION_SKIPPED]
    report: Dict[str, Any] = {
        "validated_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds"),
        "rows": total,
        "checked": checked,
        "statuses": statuses,
        "compliance_pct": round(statuses[VALIDATION_PASSED] / checked * 100.0, 2) if checked else None,
        "updated_rows": len(updates),
        "param_suggestions": suggest_model_params(param_rows),
    }
    if with_precision:
        report["precision"] = stats(days=days, code=code)
    _meta_set("last_validation_at", report["validated_at"])
    _meta_set(
        "last_validation_summary",
        json.dumps(
            {k: v for k, v in report.items() if k != "precision"}, ensure_ascii=False
        ),
    )
    logger.info(
        "[NDL] 批量偏离校验完成：%d 行（已核对 %d），状态 %s，回写 %d 行",
        total, checked, statuses, len(updates),
    )
    return report


def _apply_band_calibration(
    summary: Dict[str, Any],
    *,
    code: str,
    anchor_close: float,
    name: Optional[str] = None,
    as_of: Any = None,
) -> Dict[str, Any]:
    """给未走过面板档的引擎四价补「区间分档加宽」，并把口径留痕进 summary。

    为什么需要（2026-10-30 线上复核）：``run_market_retention`` 与 ``service`` 逐只留存
    都直接用引擎四价，**不经过** ``jiayi_composite_score._finalize_display_prices``，
    于是全市场 6 万余行的 ``band_mode`` / ``band_width_pre_pct`` 全空、预测带宽比只有
    1.06x —— v3 分档校准只标定、没生效。这里复用同一张 ``_BAND_K_TABLES`` 与同一个
    ``_amplitude_bucket_ks``，保证台账四价与面板档口径一致；已带 ``next_day_band_mode``
    的面板 / 先验行原样返回（不重复加宽）。

    加宽仍受交易所涨跌停约束，并保持 OHLC 物理一致（高 ≥ max(开,收)、低 ≤ min(开,收)）。
    返回新 dict，不修改调用方持有的 summary。
    """
    if str(summary.get("next_day_band_mode") or "").strip():
        return summary
    try:
        high = float(summary.get("next_day_high"))
        low = float(summary.get("next_day_low"))
    except (TypeError, ValueError):
        return summary
    if not (anchor_close > 0 and high > 0 and low > 0 and high >= low):
        return summary
    width_pct = (high - low) / anchor_close * 100.0
    if width_pct <= 0:
        return summary

    try:
        from src.services.kronos.service import _snap_to_tick, _tick_size_for
        from src.services.ohlc_forecast import price_limit_pct_for
        from src.services.quant.jiayi_composite_score import (
            _amplitude_bucket_ks,
            _band_mode,
            apply_point_calibration,
        )
    except Exception as exc:  # noqa: BLE001 - 校准不可用时不改价，按未加宽落库
        logger.info("[NDL] %s 分档加宽不可用，按未加宽落库: %s", code, exc)
        return summary

    band_k_override = _env_float("KRONOS_NEXT_DAY_BAND_K", 0.0, minimum=0.0, maximum=10.0)
    if band_k_override > 0:
        k_high = k_low = band_k_override
        mode = "override"
    else:
        k_high, k_low = _amplitude_bucket_ks(width_pct)
        mode = _band_mode()

    tick = _tick_size_for(code)
    limit_pct = price_limit_pct_for(code, name=name, as_of=as_of)
    limit = limit_pct / 100.0 if limit_pct is not None else None
    widened_high = _snap_to_tick(anchor_close + k_high * (high - anchor_close), tick)
    widened_low = _snap_to_tick(anchor_close + k_low * (low - anchor_close), tick)
    if limit is not None and limit > 0:
        widened_high = min(widened_high, _snap_to_tick(anchor_close * (1.0 + limit), tick))
        widened_low = max(
            widened_low, _snap_to_tick(anchor_close * (1.0 - limit), tick), tick
        )
    # v4 末端点估计重标定：与 ``_finalize_display_prices`` 同源同口径，
    # 否则全量留存路径会绕过校准、继续落库偏深的低点。
    if band_k_override <= 0:
        cal_high, cal_low = apply_point_calibration(
            widened_high, widened_low, anchor_close, mode
        )
        if cal_high is not None and cal_low is not None:
            widened_high = _snap_to_tick(cal_high, tick)
            widened_low = _snap_to_tick(cal_low, tick)
    refs = [
        float(value)
        for value in (summary.get("next_day_open"), summary.get("next_day_close"))
        if isinstance(value, (int, float)) and float(value) > 0
    ]
    if refs:
        widened_high = max(widened_high, max(refs))
        widened_low = min(widened_low, min(refs))

    out = dict(summary)
    out["next_day_high"] = widened_high
    out["next_day_low"] = widened_low
    out["next_day_band_mode"] = mode
    out["next_day_band_width_pre_pct"] = round(width_pct, 3)
    return out


def _apply_close_mode(
    summary: Dict[str, Any], *, code: str, anchor_close: float
) -> Dict[str, Any]:
    """给未走过面板档的引擎四价补「收盘口径」，与面板档同源、同配置。

    为什么需要（2026-10-30 VER-1 复核）：``run_market_retention`` 不经过
    ``jiayi_composite_score._finalize_display_prices``，``KRONOS_NEXT_DAY_CLOSE_MODE``
    对它完全无效——生产 engine 档 n=62,152 的收盘 MAPE，模型 2.711% 反而输给
    「直接用昨收」的 2.649%。按目标日做扩张窗口（样本外）扫描，最优收缩系数
    k≈0.35–0.40（OOS 2.604%），固定 k=0.5（``blend``）为 2.614%，而逐日自适应重拟合
    因日级 regime 漂移反而更差（2.693%）。这里复用 ``_close_mode()``，``model``
    口径原样返回，``anchor``/``blend`` 与面板档逐位一致；收盘改值后仍夹回高低包络，
    避免破坏 OHLC 物理一致性。
    """
    try:
        from src.services.kronos.service import _snap_to_tick, _tick_size_for
        from src.services.quant.jiayi_composite_score import _close_blend_k, _close_mode
    except Exception as exc:  # noqa: BLE001 - 口径不可用时不改价
        logger.info("[NDL] %s 收盘口径不可用，按模型收盘落库: %s", code, exc)
        return summary

    mode = _close_mode()
    if mode == "model" or anchor_close <= 0:
        return summary
    try:
        close = float(summary.get("next_day_close"))
    except (TypeError, ValueError):
        return summary
    if close <= 0:
        return summary

    value = anchor_close if mode == "anchor" else anchor_close + _close_blend_k() * (close - anchor_close)
    value = _snap_to_tick(value, _tick_size_for(code))
    bounds = [
        float(v)
        for v in (summary.get("next_day_low"), summary.get("next_day_high"))
        if isinstance(v, (int, float)) and float(v) > 0
    ]
    if len(bounds) == 2 and bounds[0] <= bounds[1]:
        value = min(max(value, bounds[0]), bounds[1])

    out = dict(summary)
    out["next_day_close"] = value
    return out


def _apply_high_low_floor(
    summary: Dict[str, Any],
    *,
    code: str,
    anchor_close: float,
    name: Optional[str] = None,
    as_of: Any = None,
) -> Dict[str, Any]:
    """给引擎四价补「高低振幅地板」（D2），与面板档同源、同配置。

    为什么需要（2026-11-01 全量复核）：``run_market_retention`` 此前只补了分档加宽与
    收盘口径，``_finalize_display_prices`` 里的 ``KRONOS_NEXT_DAY_HIGH_FLOOR_PCT`` /
    ``LOW_FLOOR_PCT`` 对它完全无效——线上 62,152 行 engine 档没有任何地板保护。
    地板语义是「最终包络下沿」，必须排在**加宽之后**再夹，否则会被加宽结果覆盖；
    夹完仍需重建 OHLC 物理一致（高 ≥ max(开, 收)、低 ≤ min(开, 收)）。

    实测（n=62,152，v3 加宽之上叠加 2.0/1.5）：高低全包 60.9% → 65.2%，
    带宽比 2.231 → 2.270，高点 MAPE 3.264 → 3.272 —— 宽度代价极小。
    """
    high_floor_pct = _env_float(
        "KRONOS_NEXT_DAY_HIGH_FLOOR_PCT", 0.0, minimum=0.0, maximum=20.0
    )
    low_floor_pct = _env_float(
        "KRONOS_NEXT_DAY_LOW_FLOOR_PCT", 0.0, minimum=0.0, maximum=20.0
    )
    if anchor_close <= 0:
        return summary
    try:
        from src.services.kronos.service import _snap_to_tick, _tick_size_for
        from src.services.ohlc_forecast import price_limit_pct_for
    except Exception as exc:  # noqa: BLE001 - 不可用时不改价
        logger.info("[NDL] %s 高低地板不可用，按原四价落库: %s", code, exc)
        return summary
    try:
        high = float(summary.get("next_day_high"))
        low = float(summary.get("next_day_low"))
    except (TypeError, ValueError):
        return summary
    if not (math.isfinite(high) and math.isfinite(low) and high > 0 and low > 0):
        return summary

    tick = _tick_size_for(code)
    high = _snap_to_tick(high, tick)
    low = _snap_to_tick(low, tick)
    if high_floor_pct > 0:
        # 向上取整：地板必须真的站在 floor 外侧（与面板档 _finalize_display_prices 一致）
        floor_high = math.ceil(anchor_close * (1.0 + high_floor_pct / 100.0) / tick - 1e-9) * tick
        high = max(high, floor_high)
    if low_floor_pct > 0:
        floor_low = math.floor(anchor_close * (1.0 - low_floor_pct / 100.0) / tick + 1e-9) * tick
        low = min(low, floor_low)

    out = dict(summary)
    # 最后一层统一重吸附并检查目标日规则：分档/点估计校准会在区间初次限幅后
    # 再次改写高低点；因此即使高低地板关闭，也必须再次裁剪四价并重建 OHLC 包络。
    for key in ("next_day_open", "next_day_close"):
        value = out.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            value = float(value)
            if math.isfinite(value) and value > 0:
                out[key] = _snap_to_tick(value, tick)
    try:
        limit_pct = price_limit_pct_for(code, name=name, as_of=as_of)
    except Exception as exc:  # noqa: BLE001 - 规则解析不可用时保留未裁剪值
        logger.info("[NDL] %s 目标日涨跌幅规则不可用，保留未裁剪区间: %s", code, exc)
        limit_pct = None

    if limit_pct is not None and limit_pct > 0:
        upper = _snap_to_tick(anchor_close * (1.0 + limit_pct / 100.0), tick)
        lower = _snap_to_tick(anchor_close * (1.0 - limit_pct / 100.0), tick)
        for key in ("next_day_open", "next_day_close"):
            value = out.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                value = float(value)
                if math.isfinite(value) and value > 0:
                    out[key] = _snap_to_tick(min(max(value, lower), upper), tick)
        high = min(max(high, lower), upper)
        low = min(max(low, lower), upper)

    refs = [
        float(value)
        for value in (out.get("next_day_open"), out.get("next_day_close"))
        if isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and float(value) > 0
    ]
    if refs:
        high = max(high, max(refs))
        low = min(low, min(refs))

    out["next_day_high"] = _snap_to_tick(high, tick)
    out["next_day_low"] = max(tick, _snap_to_tick(low, tick))
    return out


def record_forecast(
    *,
    stock_code: str,
    stock_name: Optional[str],
    as_of_date: Any,
    target_date: Any,
    summary: Dict[str, Any],
    market: Optional[str] = None,
    engine_tier: str = "",
    now: Any = None,
    verify_on_record: Optional[bool] = None,
    model_version: Optional[str] = None,
    source_path: Optional[str] = None,
) -> bool:
    """留存一条次日预测。返回是否实际写入（重复生成同一目标日时返回 False，且不改动原记录）。

    ``verify_on_record``：写入后是否顺手回填「锚点日」那一行的真实四价。
    缺省跟随 ``KRONOS_NEXT_DAY_VERIFY_ON_RECORD``；**全市场批量落库请显式传 False**——
    几千只逐只触发回填会白白拖慢整轮，而 18:40 的盘后回测本来就会统一补齐。
    """
    if is_write_disabled():
        logger.debug("[NDL] 诊断模式（DISABLE_WRITE=1），跳过台账写入：%s", stock_code)
        return False

    code = _canonical_code(stock_code)
    target = _iso_day(target_date)
    anchor_day = _iso_day(as_of_date)
    if not code or not target or not anchor_day or not summary:
        return False

    # ── 时间倒挂护栏（2026-10-14）─────────────────────────────────────────────
    # 台账是「下一交易日预测」的凭证，**目标日不得早于写入当日**。
    # 复盘时发现 3 条 `target=2026-10-09 / predicted_at=2026-10-11` 的记录：锚点 10-08 →
    # 目标 10-09 本身自洽，但它是**在目标日过去之后**才写进来的（疑似 monkeypatch 历史数据
    # 重跑）。这类回溯行永远核不了、还会按「真实预测」污染精度统计与定级分布。
    # `now` 可注入，供测试写历史样本。
    record_time = _record_time(now)
    write_day = record_time.date().isoformat()
    if target < write_day:
        _log_inversion_rejected(code, target, write_day)
        return False

    anchor_close = _round(summary.get("last_close"))
    pred_close = _round(summary.get("next_day_close"))
    if anchor_close is None or pred_close is None:
        return False

    # ── 入库前锚点校验（2026-10-26）─────────────────────────────────────────
    # 只拦「逐只生成」档位（engine 由批量任务按仓库日线生成见 _ANCHOR_GUARD_SKIP_TIERS）。
    # 锚点陈旧时分两种：能解析锚点日真实收盘 → 拒写（预测按错锚点生成，无法入库后修正）；
    # 取不到真实收盘 → fail-open 放行（宁可漏拦，不因数据源迟到挡掉正常预测）。
    _guard_tier = (str(engine_tier).strip().lower() or "")
    if anchor_guard_enabled() and _guard_tier not in _ANCHOR_GUARD_SKIP_TIERS:
        _anchor_actual = _anchor_actual_close(code, anchor_day)
        _anchor_check = check_anchor(anchor_close, _anchor_actual)
        if not _anchor_check.ok:
            logger.warning(
                "[NDL] 锚点校验未通过，拒写 %s（%s→%s）：写入锚点 %.4f vs 锚点日真实收盘 %.4f，"
                "偏离 %+.3f%%，判定 %s",
                code, anchor_day, target, anchor_close, _anchor_actual or 0.0,
                _anchor_check.deviation_pct or 0.0, _anchor_check.reason,
            )
            return False

    try:
        from src.services.kronos.service import (
            NEXT_DAY_HILO_SHRINK,
            NEXT_DAY_OPEN_ANCHOR,
            NEXT_DAY_SHRINK,
        )
    except Exception:  # noqa: BLE001
        NEXT_DAY_SHRINK = NEXT_DAY_HILO_SHRINK = NEXT_DAY_OPEN_ANCHOR = 1.0

    def _raw(field: str, value: Any, fallback_k: float) -> Optional[float]:
        """优先取 service 透出的模型原始值；缺失时按 raw = anchor + (value-anchor)/k 反推。

        三个分量各有自己的系数（收盘收缩 / 高·低默认原始 / 开盘默认锚定），
        所以反推必须按分量用对应 k，不能用同一个系数。
        """
        explicit = _round(summary.get(f"next_day_raw_{field}"))
        if explicit is not None:
            return explicit
        v = _round(value)
        if v is None or fallback_k <= 0:
            return None
        return round(anchor_close + (v - anchor_close) / fallback_k, 3)

    predicted_at = record_time.isoformat(timespec="seconds")
    # 方向口径与 dev_* 同源（都用 anchor_close 作基准），死区与 grade_row 共用
    # ``_GRADE_FLAT_PCT``（默认 0.05%），避免把「几乎持平」写成 up/down 而误导下游按方向过滤。
    if anchor_close > 0 and pred_close > anchor_close * (1.0 + _GRADE_FLAT_PCT / 100.0):
        pred_direction = "up"
    elif anchor_close > 0 and pred_close < anchor_close * (1.0 - _GRADE_FLAT_PCT / 100.0):
        pred_direction = "down"
    else:
        pred_direction = "flat"
    # 入库校验状态：写入阶段按四价静态合规性定 passed / failed，
    # 盘后回测与 validate 命令再按偏离定级刷新为 passed / warning / failed。
    validation_status = _write_validation_status(
        summary,
        code=code,
        name=stock_name,
        as_of=target,
    )
    # 锚点新鲜度：target 的上一交易日才合法。stale 行标 provisional，可被 fresh 行覆盖。
    freshness = anchor_freshness(anchor_day, target, code, market)
    if freshness == ANCHOR_STALE and _REJECT_STALE_ANCHOR:
        logger.warning(
            "[NDL] 拒绝写入陈旧锚点 %s：锚点 %s 不是目标日 %s 的上一交易日",
            code, anchor_day, target,
        )
        return False
    row_state = ROW_PROVISIONAL if freshness == ANCHOR_STALE else ROW_CANONICAL
    row = (
        code,
        stock_name,
        anchor_day,
        target,
        predicted_at,
        market,
        anchor_close,
        float(NEXT_DAY_SHRINK),
        _round(summary.get("next_day_open")),
        _round(summary.get("next_day_high")),
        _round(summary.get("next_day_low")),
        pred_close,
        _raw("open", summary.get("next_day_open"), float(NEXT_DAY_OPEN_ANCHOR)),
        _raw("high", summary.get("next_day_high"), float(NEXT_DAY_HILO_SHRINK)),
        _raw("low", summary.get("next_day_low"), float(NEXT_DAY_HILO_SHRINK)),
        _raw("close", summary.get("next_day_close"), float(NEXT_DAY_SHRINK)),
        _round(summary.get("next_day_model_raw_open")),
        _round(summary.get("next_day_model_raw_high")),
        _round(summary.get("next_day_model_raw_low")),
        _round(summary.get("next_day_model_raw_close")),
        (
            int(bool(summary.get("next_day_model_raw_physical_invalid")))
            if summary.get("next_day_model_raw_physical_invalid") is not None
            else None
        ),
        (
            int(bool(summary.get("next_day_model_raw_limit_clipped")))
            if summary.get("next_day_model_raw_limit_clipped") is not None
            else None
        ),
        _round(summary.get("next_day_model_raw_gap_pct"), 3),
        _round(summary.get("next_day_model_raw_amplitude_pct"), 3),
        _round(summary.get("next_day_model_raw_first_bar_dispersion_pct"), 3),
        _round(summary.get("next_day_consensus_score"), 2),
        _round(summary.get("path_calibration_factor"), 3),
        json.dumps(summary.get("next_day_regime"), ensure_ascii=False)
        if isinstance(summary.get("next_day_regime"), dict) else None,
        _round(summary.get("next_day_confidence"), 2),
        _round(summary.get("next_day_range_low")),
        _round(summary.get("next_day_range_high")),
        summary.get("next_day_range_risk"),
        (str(engine_tier).strip().lower() or None),
        pred_direction,
        validation_status,
        _round(summary.get("next_day_prob_up"), 2),
        _round(summary.get("next_day_prob_raw"), 2),
        (str(summary.get("next_day_prob_up_source") or "").strip() or None),
        _round(summary.get("next_day_prob_sigma_pct"), 3),
        _round(summary.get("next_day_prob_market_prior"), 2),
        _round(summary.get("next_day_sample_high"), 3),
        _round(summary.get("next_day_sample_low"), 3),
        (
            int(summary["next_day_sample_band_n"])
            if summary.get("next_day_sample_band_n") is not None else None
        ),
        (str(summary.get("next_day_band_mode") or "").strip() or None),
        _round(summary.get("next_day_band_width_pre_pct"), 3),
        predicted_at,
    )

    conn = _connect()
    inserted = False
    superseded = False
    try:
        alias_base = _alias_base_code(code)
        if alias_base and _alias_row_exists(conn, alias_base, target, anchor_close):
            logger.warning(
                "[NDL] 跳过别名重复写入 %s：同目标日 %s 已有裸码 %s 的同锚点留存"
                "（首次写入后不覆盖，前缀码不再单独占一行）",
                code, target, alias_base,
            )
            return False
        existing = conn.execute(
            "SELECT * FROM next_day_forecasts WHERE stock_code = ? AND target_date = ?",
            (code, target),
        ).fetchone()
        reason = (
            _supersede_reason(existing, new_anchor_day=anchor_day, freshness=freshness)
            if existing is not None else None
        )
        if existing is not None and reason:
            # 旧行是陈旧锚点写入的临时值：留档后原地升级，避免早批错误值永久锁定。
            _archive_superseded(conn, existing, reason=reason)
            assignments = ", ".join(
                f"{col} = ?" for col in _INSERT_COLUMNS if col != "created_at"
            )
            conn.execute(
                f"UPDATE next_day_forecasts SET {assignments} WHERE id = ?",
                (*row[:-1], existing["id"]),
            )
            superseded = True
            inserted = True
            logger.info(
                "[NDL] 覆盖陈旧锚点行 %s %s→%s（旧锚点 %s）",
                code, target, anchor_day, existing["as_of_date"],
            )
        elif existing is None:
            cur = conn.execute(
                f"INSERT OR IGNORE INTO next_day_forecasts ({', '.join(_INSERT_COLUMNS)}) "
                f"VALUES ({', '.join(['?'] * len(_INSERT_COLUMNS))})",
                row,
            )
            inserted = cur.rowcount > 0
        # 口径契约：只在新写/升级时记录锚点新鲜度与生成参数快照；
        # 重复写入被拒时不动原记录（保持「当时给了什么」）。
        if inserted:
            conn.execute(
                "UPDATE next_day_forecasts SET anchor_source = ?, row_state = ?, "
                "model_version = ?, params_json = ?, source_path = ? "
                "WHERE stock_code = ? AND target_date = ?",
                (
                    freshness, row_state,
                    (str(model_version).strip() or None) if model_version else None,
                    _params_snapshot(),
                    (str(source_path).strip() or None) if source_path else None,
                    code, target,
                ),
            )
        conn.commit()
        inserted = inserted or superseded
    finally:
        prune(conn=conn)
        conn.close()

    if inserted and (verify_on_record if verify_on_record is not None else _VERIFY_ON_RECORD) \
            and anchor_day != target:
        # 这一刻锚点日已经收盘：上一条针对锚点日的留存行，真实四价就在手边。
        # 顺手补齐，不必干等 18:40 的盘后回测，也不会因为仓库增量刷新迟到而永久留白。
        try:
            verify_one(code, anchor_day)
        except Exception as exc:  # noqa: BLE001 - 补核失败不影响本次留存
            logger.info("[NDL] 落库时回填锚点日实际值失败 %s %s: %s", code, anchor_day, exc)
    return inserted


_REJUDGE_COLUMNS = (
    "auction_level", "auction_source", "rejudge_method", "rejudge_checkpoint",
    "rejudge_open", "rejudge_high", "rejudge_low", "rejudge_close",
    "rejudge_confidence", "rejudge_gap_pct", "rejudge_overnight", "rejudge_at",
)
_REJUDGE_LEVELS = ("real", "proxy", "missing")


def record_rejudge(
    *,
    stock_code: str,
    target_date: Any,
    rejudge: Optional[Mapping[str, Any]],
    auction: Optional[Mapping[str, Any]] = None,
    now: Any = None,
) -> bool:
    """把 9:25 盘面重判结果（含竞价等级）回写到既有预测行，返回是否实际更新。

    口径契约：
    - 只更新 ``(stock_code, target_date)`` 已存在的固定预测行，绝不新建预测行，
      也不触碰 ``pred_*`` / ``actual_*`` / ``dev_*`` 等既有字段；
    - 幂等：值未变化时不写库，避免前端轮询造成高频 SQLite 写；
    - 单调：``closed`` 检查点不被盘中的 ``9:25`` 结果覆盖，较早的 ``rejudge_at``
      也不覆盖较晚的留痕。
    """
    if is_write_disabled():
        return False
    code = _canonical_code(stock_code)
    target = _iso_day(target_date)
    if not code or not target or not isinstance(rejudge, Mapping) or not rejudge.get("available"):
        return False

    dq = rejudge.get("data_quality") if isinstance(rejudge.get("data_quality"), Mapping) else {}
    level = str(dq.get("auction") or "").strip().lower()
    if level not in _REJUDGE_LEVELS and isinstance(auction, Mapping):
        source = str(auction.get("data_source") or "")
        level = "proxy" if (auction.get("is_fallback") or source in ("", "realtime_quote", "unavailable")) else "real"
    if level not in _REJUDGE_LEVELS:
        level = None
    overnight = str(dq.get("overnight") or "").strip().lower()
    if overnight not in _REJUDGE_LEVELS:
        overnight = None
    auction_source = (
        str(auction.get("data_source") or "").strip() or None
        if isinstance(auction, Mapping) else None
    )
    checkpoint = str(rejudge.get("checkpoint") or "").strip() or None
    method = str(rejudge.get("method") or "").strip() or None
    at = _record_time(now).isoformat(timespec="seconds")
    values = (
        level,
        auction_source,
        method,
        checkpoint,
        _round(rejudge.get("open")),
        _round(rejudge.get("high")),
        _round(rejudge.get("low")),
        _round(rejudge.get("close")),
        _round(rejudge.get("confidence"), 3),
        _round(rejudge.get("gap_pct"), 2),
        overnight,
        at,
    )

    conn = _connect()
    try:
        existing = conn.execute(
            "SELECT " + ", ".join(_REJUDGE_COLUMNS) +
            " FROM next_day_forecasts WHERE stock_code = ? AND target_date = ?",
            (code, target),
        ).fetchone()
        if existing is None:
            return False
        if existing["rejudge_checkpoint"] == "closed" and checkpoint != "closed":
            return False
        if existing["rejudge_at"] and str(existing["rejudge_at"]) > at:
            return False
        if tuple(existing[col] for col in _REJUDGE_COLUMNS[:-1]) == values[:-1]:
            return False
        assignments = ", ".join(f"{col} = ?" for col in _REJUDGE_COLUMNS)
        cur = conn.execute(
            f"UPDATE next_day_forecasts SET {assignments} "
            "WHERE stock_code = ? AND target_date = ? "
            "AND (rejudge_checkpoint IS NULL OR rejudge_checkpoint != 'closed' OR ? = 'closed') "
            "AND (rejudge_at IS NULL OR rejudge_at <= ?)",
            (*values, code, target, checkpoint, at),
        )
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def _load_actual_from_warehouse(code: str, target_day: str) -> Optional[Dict[str, float]]:
    """从本地仓库读取该标的在目标交易日的真实 OHLC（只读连接，取不到返回 None）。"""
    path = _warehouse_path()
    if not path.is_file():
        return None
    try:

        con = open_duckdb_readonly(str(path))
        try:
            df = con.execute(
                "SELECT open, high, low, close FROM daily_bars "
                "WHERE code = ? AND CAST(trade_date AS VARCHAR) = ? LIMIT 1",
                [code, target_day],
            ).fetchdf()
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001 - 仓库被写锁占用等，留待下次
        logger.debug("[NDL] 读取仓库失败 %s %s: %s", code, target_day, exc)
        return None
    if df is None or df.empty:
        return None
    r = df.iloc[0]
    out = {k: _round(r.get(k)) for k in ("open", "high", "low", "close")}
    return out if out.get("close") else None


def _is_latest_closed_session(code: str, target_day: str) -> bool:
    """target_day 是否就是该标的「最近一个已收盘交易日」。

    只有这一格能用行情快照当真实值：快照取到的永远是最近一个交易日，
    日内（今天还没收盘）时日历会返回上一个交易日，于是自然不兜底。
    """
    try:
        from src.core.trading_calendar import get_effective_trading_date, get_market_for_stock

        market = get_market_for_stock(code) or "cn"
        return str(get_effective_trading_date(market))[:10] == target_day
    except Exception as exc:  # noqa: BLE001 - 日历不可用时不兜底，绝不猜日期
        logger.debug("[NDL] 交易日历不可用，跳过行情快照兜底 %s %s: %s", code, target_day, exc)
        return False


def _fetch_live_actual(code: str) -> Optional[Dict[str, float]]:
    """取单只标的的行情快照四价（腾讯等源；open/high/low/收盘 = 最新价）。"""
    global _live_actual_last_call
    with _live_actual_lock:
        now = time.monotonic()
        wait = _LIVE_ACTUAL_MIN_INTERVAL_SECONDS - (now - _live_actual_last_call)
        _live_actual_last_call = now if wait <= 0 else now + wait
    if wait > 0:
        time.sleep(wait)

    try:
        from data_provider.base import DataFetcherManager

        quote = DataFetcherManager().get_realtime_quote(code, log_final_failure=False)
    except Exception as exc:  # noqa: BLE001 - 取数失败按「今天核不了」处理，下次再试
        logger.info("[NDL] 行情快照取数失败 %s: %s", code, exc)
        return None
    if quote is None:
        return None

    values = (
        _round(getattr(quote, "open_price", None)),
        _round(getattr(quote, "high", None)),
        _round(getattr(quote, "low", None)),
        _round(getattr(quote, "price", None)),
    )
    if any(value is None for value in values):
        logger.info("[NDL] 行情快照四价不全，暂不核对 %s: %s", code, values)
        return None

    open_, high, low, close = values
    if high < max(open_, close) or low > min(open_, close):
        logger.info("[NDL] 行情快照四价不自洽，丢弃 %s: %s", code, values)
        return None
    return {"open": open_, "high": high, "low": low, "close": close}


def _live_quote_session_day(code: str) -> Optional[str]:
    """行情快照**实际代表**的交易日：盘中=今天，盘前/非交易日=最近一个已收盘交易日。

    为什么必须区分（2026-10-30 错日回填事故）：``_is_latest_closed_session`` 只回答
    「target_day 是不是最近一个已收盘交易日」，但在**下一交易日盘中**它同样为真
    （10-29 盘中时最近已收盘交易日就是 10-28），于是把 10-29 的盘中快照当成 10-28 的
    真实四价写进台账（实测 1,029 行）。行情快照永远只代表「当前正在推送的那一天」，
    所以真正的护栏是「快照所属交易日 == target_day」，日历不可用时一律不兜底。
    """
    try:
        from src.core.trading_calendar import (
            get_effective_trading_date,
            get_market_for_stock,
            get_market_now,
            is_market_open,
        )

        market = get_market_for_stock(code) or "cn"
        latest_closed = str(get_effective_trading_date(market))[:10]
        market_now = get_market_now(market)
    except Exception as exc:  # noqa: BLE001 - 日历不可用时绝不猜日期
        logger.debug("[NDL] 交易日历不可用，无法判断快照所属交易日 %s: %s", code, exc)
        return None
    if latest_closed == market_now.date().isoformat():
        return latest_closed
    # 今天尚未收盘：若今天是交易日，行情源推送的就是今天的盘中数据；否则仍是上一交易日。
    if is_market_open(market, market_now.date()) and market_now.hour * 60 + market_now.minute >= 9 * 60 + 15:
        return market_now.date().isoformat()
    return latest_closed


def _load_actual_live(code: str, target_day: str) -> Optional[Dict[str, float]]:
    """行情快照兜底（带进程内缓存），只在「最近一个已收盘交易日」且快照确属该日时生效。"""
    if not _LIVE_ACTUAL_ENABLED or not _is_latest_closed_session(code, target_day):
        return None
    # 盘中拿到的快照属于「今天」，套到昨天那行就是错日回填；必须同日才允许兜底。
    if _live_quote_session_day(code) != str(target_day)[:10]:
        return None

    key = f"{code}|{target_day}"
    now = time.monotonic()
    with _live_actual_lock:
        cached = _live_actual_cache.get(key)
    if cached and cached[0] > now:
        return cached[1]

    actual = _fetch_live_actual(code)
    if _LIVE_ACTUAL_CACHE_SECONDS > 0:
        with _live_actual_lock:
            if len(_live_actual_cache) >= _LIVE_ACTUAL_CACHE_MAX_ENTRIES:
                for stale_key, (expire_at, _value) in list(_live_actual_cache.items()):
                    if expire_at <= now:
                        _live_actual_cache.pop(stale_key, None)
            _live_actual_cache[key] = (now + _LIVE_ACTUAL_CACHE_SECONDS, actual)
    return actual


def _load_actual(code: str, target_day: str) -> Optional[Dict[str, float]]:
    """该标的在目标交易日的真实 OHLC：先本地仓库，缺当日 bar 再用行情快照兜底。"""
    actual = _load_actual_from_warehouse(code, target_day)
    if actual:
        return actual
    return _load_actual_live(code, target_day)


# ── 入库前锚点校验（2026-10-26）──────────────────────────────────────────────
# 背景：869 条可解析记录里 54 条（6.2%）锚点与锚点日真实收盘不符，这些行收盘 MAPE
# 9.92%、方向命中仅 34.8%；剔除后 Kronos 收盘 MAPE 5.23% → 4.87%。台账保留首条且
# 不可修改，脏行会永久污染统计，故写入前比对锚点与真实收盘（见 anchor_guard）。
# 只校验「逐只生成」的档位：engine 由全市场批量任务按仓库日线生成，锚点与
# 核对源同源，逐只再查一遍等于对几千只重复开库/打行情源，收益为零。
# listing-prior（新股统计先验）同样是批量任务按仓库日线生成的降级档，同源校验无增益；
# 它的锚点就是仓库最后一根 bar，若被拦下会让新股全量四价重新出现空洞。
# ``fallback`` 为历史档（Tier3 已移除），仅保留兼容旧数据的判定。
_ANCHOR_GUARD_SKIP_TIERS = frozenset({"engine", "fallback", "listing-prior"})
_ANCHOR_ACTUAL_CACHE_SECONDS = 600
_ANCHOR_ACTUAL_CACHE_MAX_ENTRIES = 4096
_anchor_actual_cache: Dict[str, tuple] = {}
_anchor_actual_lock = threading.Lock()


def _anchor_actual_close(code: str, anchor_day: str) -> Optional[float]:
    """锚点日真实收盘（仓库优先、行情快照兜底），带进程内 TTL 缓存。

    缓存是为了让同一只票在短时间内反复生成（页面刷新、重试）时不再重复开仓库/打行情源；
    取不到时同样缓存 ``None``，避免仓库未刷新期间每次写库都白查一遍。
    """
    key = f"{code}|{anchor_day}"
    now = time.monotonic()
    with _anchor_actual_lock:
        cached = _anchor_actual_cache.get(key)
    if cached and cached[0] > now:
        return cached[1]

    actual = _load_actual(code, anchor_day)
    close = (actual or {}).get("close")
    if _ANCHOR_ACTUAL_CACHE_SECONDS > 0:
        with _anchor_actual_lock:
            if len(_anchor_actual_cache) >= _ANCHOR_ACTUAL_CACHE_MAX_ENTRIES:
                for stale_key, (expire_at, _value) in list(_anchor_actual_cache.items()):
                    if expire_at <= now:
                        _anchor_actual_cache.pop(stale_key, None)
            _anchor_actual_cache[key] = (now + _ANCHOR_ACTUAL_CACHE_SECONDS, close)
    return close


def _warehouse_code_sets(days: List[str]) -> Optional[tuple[set, Dict[str, set]]]:
    """一次连接取回「仓库全部标的」与「各目标日有 bar 的标的」。

    返回 ``(all_codes, {day: codes})``；仓库不可读返回 ``None``（按「未知」处理，不判定）。
    ``all_codes`` 用来对齐代码口径：只有当台账里的代码确实出现在仓库里（说明两边写法
    一致）时才敢判定「这天缺它」，否则格式不一致会制造大量假停牌。
    """
    path = _warehouse_path()
    if not path.is_file():
        return None
    try:

        con = open_duckdb_readonly(str(path))
        try:
            all_codes = {str(r[0]) for r in con.execute("SELECT DISTINCT code FROM daily_bars").fetchall()}
            per_day: Dict[str, set] = {}
            for day in days:
                per_day[day] = {
                    str(r[0])
                    for r in con.execute(
                        "SELECT code FROM daily_bars WHERE CAST(trade_date AS VARCHAR) = ?", [day]
                    ).fetchall()
                }
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001 - 仓库被写锁占用等，留待下次
        logger.debug("[NDL] 读取仓库标的集合失败: %s", exc)
        return None
    return all_codes, per_day


def mark_unavailable(*, today: Optional[date] = None) -> Dict[str, int]:
    """把「标的当日确实没有行情」的待核对行标为不可核对，并做自愈。返回 ``{marked, restored}``。

    为什么需要：停牌股（或退市）永远不会再有实际四价，旧口径下它长期留在
    ``actual_close IS NULL`` 里 —— 每个交易日都要重扫一遍、每次都去问仓库和行情快照，
    界面上的「待核对」也永远归不了零（实例：600825 新华传媒自 2026-10-13 起停牌，
    目标日 10-13 的那条长期留白）。

    判定口径（三条同时成立才标记，宁可漏判不可误判）：
      1. 目标日 **早于今天** —— 当天的行还没到核对时点；
      2. 仓库在该目标日已有足量日线（≥ ``_UNAVAILABLE_MARKET_MIN_BARS``）—— 证明仓库
         已覆盖这个交易日，排除「仓库整体还没刷新到那天」；
      3. 该标的在目标日没有 bar，且该代码本身在仓库里存在（代码口径一致）—— 全市场
         都有、就它没有。

    自愈：已标记的行若后来又补上了当日 bar（数据源补抓 / 手工回填），这里会清掉标记，
    让它回到正常核对流程；不会出现「补了数据却永远不再核对」。
    """
    ref = today or _today()
    conn = _connect()
    try:
        days = [
            str(r[0])[:10]
            for r in conn.execute(
                "SELECT DISTINCT target_date FROM next_day_forecasts "
                "WHERE actual_close IS NULL AND CAST(target_date AS VARCHAR) < ? ORDER BY target_date",
                (ref.isoformat(),),
            ).fetchall()
        ]
        if not days:
            return {"marked": 0, "restored": 0}
        sets = _warehouse_code_sets(days)
        if sets is None:
            return {"marked": 0, "restored": 0}
        all_codes, per_day = sets

        marked = restored = 0
        for day in days:
            covered = per_day.get(day, set())
            if len(covered) < _UNAVAILABLE_MARKET_MIN_BARS:
                continue
            rows = conn.execute(
                "SELECT id, stock_code, unavailable_reason FROM next_day_forecasts "
                "WHERE actual_close IS NULL AND target_date = ?",
                (day,),
            ).fetchall()
            for r in rows:
                code = str(r["stock_code"] or "").strip().upper()
                if code not in all_codes:  # 代码口径不一致 / 非仓库标的 → 不判定
                    continue
                if code not in covered and not r["unavailable_reason"]:
                    conn.execute(
                        "UPDATE next_day_forecasts SET unavailable_reason = ? WHERE id = ?",
                        (_UNAVAILABLE_REASON_SUSPENDED, r["id"]),
                    )
                    marked += 1
                elif code in covered and r["unavailable_reason"]:
                    conn.execute(
                        "UPDATE next_day_forecasts SET unavailable_reason = NULL WHERE id = ?", (r["id"],)
                    )
                    restored += 1
        conn.commit()
        if marked or restored:
            logger.info("[NDL] 无法核对标记：新增 %d 条，自愈清除 %d 条", marked, restored)
        return {"marked": marked, "restored": restored}
    finally:
        conn.close()


def _verify_row(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    """回填单行实际值与偏离（幂等）：仅在该行 ``actual_close IS NULL`` 时写一次。"""
    actual = _load_actual(row["stock_code"], row["target_date"])
    if not actual:
        return False
    devs = {}
    for key, col in (("open", "pred_open"), ("high", "pred_high"),
                     ("low", "pred_low"), ("close", "pred_close")):
        pred, act = row[col], actual.get(key)
        devs[f"dev_{key}_pct"] = (
            round((pred - act) / act * 100.0, 3) if (pred is not None and act) else None
        )
    pred_close, act_close = row["pred_close"], actual.get("close")
    dev_close_abs = (
        round(pred_close - act_close, 3)
        if (pred_close is not None and act_close is not None) else None
    )
    # 偏离过大的行先标记「待核」，避免把除权、行情错位当成真实的预测误差计入精度统计。
    # 线上 6 行 |dev_close_pct|>30% 里有 2 行（688809 / 688137）此前没有任何标记，
    # 会直接把 MAE 抬高；这里补上自动判定。已有的人工标记不覆盖。
    try:
        quality_reason = str(row["actual_quality_reason"] or "").strip()
    except (IndexError, KeyError):
        quality_reason = ""
    dev_close_pct = devs["dev_close_pct"]
    if not quality_reason and dev_close_pct is not None \
            and abs(dev_close_pct) > _ACTUAL_DEVIATION_LIMIT_PCT:
        quality_reason = _ACTUAL_DEVIATION_REASON
    cur = conn.execute(
        """
        UPDATE next_day_forecasts SET
            actual_open = ?, actual_high = ?, actual_low = ?, actual_close = ?,
            dev_open_pct = ?, dev_high_pct = ?, dev_low_pct = ?, dev_close_pct = ?,
            dev_close_abs = ?, verified_at = ?,
            actual_quality_reason = COALESCE(NULLIF(actual_quality_reason, ''), ?)
        WHERE id = ? AND actual_close IS NULL
        """,
        (
            actual.get("open"), actual.get("high"), actual.get("low"), actual.get("close"),
            devs["dev_open_pct"], devs["dev_high_pct"], devs["dev_low_pct"], devs["dev_close_pct"],
            dev_close_abs, datetime.now().isoformat(timespec="seconds"),
            quality_reason or None, row["id"],
        ),
    )
    return bool(cur.rowcount)


def latest_forecast(stock_code: str):
    """按标的取最近一条「次日预测」留存；供跟随价值规则自动填充预测上下沿。

    取不到（无留存 / 标的非法）返回 None —— 调用方据此跳过填充，不产出假参数。
    """
    code = _canonical_code(stock_code)
    if not code:
        return None
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT stock_code, target_date, pred_open, pred_high, pred_low, pred_close "
            "FROM next_day_forecasts WHERE stock_code = ? "
            "ORDER BY target_date DESC LIMIT 1",
            (code,),
        ).fetchone()
        if row is None:
            return None
        return {
            "stock_code": row[0],
            "target_date": row[1],
            "pred_open": row[2],
            "pred_high": row[3],
            "pred_low": row[4],
            "pred_close": row[5],
        }
    finally:
        conn.close()


def _forecast_payload(row: sqlite3.Row) -> Dict[str, Any]:
    """台账行 → 展示/合并口径字典（四价 + 锚点 + 档位 + L3 旁路）。

    ``forecast_for_day`` 与 ``latest_forecast_full`` 共用，保证「按目标日取」与
    「按最新目标日取」两条路径字段完全一致，避免调用方看到两套键名。
    """
    return {
        "stock_code": row["stock_code"],
        "stock_name": row["stock_name"],
        "as_of_date": row["as_of_date"],
        "target_date": row["target_date"],
        "prev_close": row["anchor_close"],
        "open": row["pred_open"],
        "high": row["pred_high"],
        "low": row["pred_low"],
        "close": row["pred_close"],
        "source": row["engine_tier"],
        "range_low": row["range_low"],
        "range_high": row["range_high"],
        "prob_up": row["prob_up"],
        "prob_raw": row["prob_raw"],
    }


def forecast_for_day(stock_code: str, target_day: Any):
    """按「标的 + 目标交易日」取一条可用台账（同一目标日多次写入时取最新）。

    与 :func:`latest_forecast` 的区别：后者按 ``target_date DESC`` 取最近一条，盘中拿到
    的可能是**更晚的目标日**；本函数要求目标日精确匹配，用于「本交易日该有的预测四价」。
    取不到（无留存 / 标的非法 / 行不可用）返回 None，绝不外推。

    返回除四价/锚点/档位外，还带 L3 旁路字段（``range_low/range_high/prob_up/prob_raw``），
    供「入库口径」调用方连同区间/概率一起透出，避免四价与 L3 混用两套来源。
    """
    code = _canonical_code(stock_code)
    day = _iso_day(target_day)
    if not code or not day:
        return None
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT stock_code, stock_name, as_of_date, target_date, anchor_close, "
            "pred_open, pred_high, pred_low, pred_close, engine_tier, "
            "range_low, range_high, prob_up, prob_raw "
            "FROM next_day_forecasts "
            "WHERE stock_code = ? AND target_date = ? "
            "AND unavailable_reason IS NULL AND anchor_close > 0 AND pred_close > 0 "
            "ORDER BY predicted_at DESC LIMIT 1",
            (code, day),
        ).fetchone()
        if row is None:
            return None
        return _forecast_payload(row)
    finally:
        conn.close()


def latest_forecast_full(stock_code: str):
    """按标的取**最新目标日**的一条可用台账（字段口径与 :func:`forecast_for_day` 一致）。

    与 :func:`latest_forecast` 的区别：本函数只返回**可用行**（``unavailable_reason``
    为空、锚点与预测收盘为正），并带四价/锚点/档位/L3 全套字段，供展示侧直接合并。

    存在的意义：评分快照按日批量构建，而四价是按票逐个生成的。下一交易日的预测已
    入库时，快照里的 ``target_date`` 仍可能停在上一个交易日；若展示侧只按快照目标日
    精确匹配台账，就永远读不到新行（T+0 固定四价停在旧日期）。本函数用于判断
    「是否有比当前展示目标日更新的可用预测」，目标日更新才覆盖，绝不外推。
    """
    code = _canonical_code(stock_code)
    if not code:
        return None
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT stock_code, stock_name, as_of_date, target_date, anchor_close, "
            "pred_open, pred_high, pred_low, pred_close, engine_tier, "
            "range_low, range_high, prob_up, prob_raw "
            "FROM next_day_forecasts "
            "WHERE stock_code = ? "
            "AND unavailable_reason IS NULL AND anchor_close > 0 AND pred_close > 0 "
            "ORDER BY target_date DESC, predicted_at DESC LIMIT 1",
            (code,),
        ).fetchone()
        if row is None:
            return None
        return _forecast_payload(row)
    finally:
        conn.close()


def codes_for_day(target_day: Any, limit: int = 200) -> List[str]:
    """列出目标日**有可用固定预测**的标的（按预测时间倒序，供盘中校验收敛取数范围）。

    与 :func:`list_recent` 的差别：本函数只返回 ``stock_code``，不读展示口径、不做
    逐行补字段，因此可以在开盘校验这种按时触发的入口里低成本地拿到候选池。
    """
    day = _iso_day(target_day)
    if not day:
        return []
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT stock_code, MAX(predicted_at) AS latest FROM next_day_forecasts "
            "WHERE target_date = ? AND unavailable_reason IS NULL "
            "AND anchor_close > 0 AND pred_close > 0 "
            "GROUP BY stock_code ORDER BY latest DESC LIMIT ?",
            (day, max(1, int(limit))),
        ).fetchall()
        return [str(r[0]).strip().upper() for r in rows if r[0]]
    finally:
        conn.close()


def verify_one(stock_code: str, target_day: Any) -> bool:
    """回填「某标的 + 某目标日」这一条台账，返回是否真的写了。

    与 :func:`verify_pending` 同一套幂等语义：已核对的行不会被二次改写。
    用途是新预测落库时顺手把「刚收盘那天」的旧行补掉（见 :func:`record_forecast`）。
    """
    code = _canonical_code(stock_code)
    day = _iso_day(target_day)
    if not code or not day:
        return False
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT id, stock_code, target_date, anchor_close, pred_open, pred_high, pred_low, pred_close "
            "FROM next_day_forecasts WHERE stock_code = ? AND target_date = ? "
            "AND actual_close IS NULL LIMIT 1",
            (code, day),
        ).fetchone()
        if row is None:
            return False
        filled = _verify_row(conn, row)
        conn.commit()
        return filled
    finally:
        conn.close()


def verify_pending(*, limit: int = 500, max_rounds: int = 0) -> int:
    """回填**所有**尚未核对的记录，返回回填条数。

    只写 ``actual_*`` / ``dev_*`` / ``verified_at``；且仅在该行 ``actual_close IS NULL``
    时写一次 —— 二次运行为空操作，保证已核对的历史不被改写。

    取数口径（2026-10-14 修复）
        旧实现是 ``ORDER BY target_date DESC LIMIT limit``：全盘留存上线后待核对动辄数千条，
        而它每个交易日只跑一次、每次只扫「最近 500 条」，于是**最早的行永远排在 500 名之外**，
        仓库里明明有 bar 也一直留白（实例：600478 科力远 / 300413 芒果超媒 目标日 10-09，
        仓库有当日 bar 却长期「待核对」）。现改为按 ``id`` 升序**分页扫完**（id 与插入时间同序，
        等同最老优先），用 id 游标保证同一轮内不对无法核对的行重复扫描；
        ``limit`` 变成页大小，``max_rounds``（默认 0=不限）可选限制轮数。

    停牌处置（2026-10-15 新增）
        先跑 :func:`mark_unavailable`：把「全市场已有该目标日日线、唯独该标的没有」的行标记
        为不可核对，之后扫描直接跳过它们 —— 停牌股不会再被每个交易日重复扫描，界面上的
        「待核对」也能真正归零。
    """
    mark_unavailable()
    page = max(1, int(limit))
    filled = 0
    last_id = 0
    rounds = 0
    conn = _connect()
    try:
        while True:
            rows = conn.execute(
                "SELECT id, stock_code, target_date, anchor_close, pred_open, pred_high, pred_low, pred_close "
                "FROM next_day_forecasts WHERE actual_close IS NULL AND unavailable_reason IS NULL "
                "AND id > ? ORDER BY id LIMIT ?",
                (last_id, page),
            ).fetchall()
            if not rows:
                break
            for r in rows:
                last_id = int(r["id"])
                if _verify_row(conn, r):
                    filled += 1
            conn.commit()
            rounds += 1
            if max_rounds and rounds >= int(max_rounds):
                break
        return filled
    finally:
        conn.close()


def _warehouse_bars_for_days(days: List[str]) -> Optional[Dict[tuple, Dict[str, float]]]:
    """一次连接取回这些交易日的全部日线，返回 ``{(code, day): {open,high,low,close}}``。

    修复历史行要逐条比对，若复用 :func:`_load_actual_from_warehouse` 会为每行开一次
    DuckDB 连接（全市场数千行），因此这里批量取。
    """
    if not days:
        return {}
    path = _warehouse_path()
    if not path.is_file():
        return None
    try:
        con = open_duckdb_readonly(str(path))
        try:
            marks = ",".join(["?"] * len(days))
            fetched = con.execute(
                "SELECT code, CAST(trade_date AS VARCHAR), open, high, low, close FROM daily_bars "
                f"WHERE CAST(trade_date AS VARCHAR) IN ({marks})",
                list(days),
            ).fetchall()
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001 - 仓库被写锁占用等，本次不修
        logger.debug("[NDL] 批量读取仓库日线失败: %s", exc)
        return None
    bars: Dict[tuple, Dict[str, float]] = {}
    for code, day, open_, high, low, close in fetched:
        if close is None or not day:
            continue
        bars[(str(code).upper(), str(day)[:10])] = {
            "open": _round(open_), "high": _round(high), "low": _round(low), "close": _round(close),
        }
    return bars


#: 「错日」判定用的交易时段（服务器本地时间与沪深港市场时间一致）。
_SESSION_WINDOWS = {"cn": (9 * 60 + 30, 15 * 60), "hk": (9 * 60 + 30, 16 * 60)}


def _verified_in_later_session(verified_at: Any, target_day: str, code: str) -> bool:
    """该行是否在「目标日之后的某个交易日盘中」核对。

    这类时点拿到的行情快照代表的是当天盘中价，不可能是目标日收盘——2026-10-29
    写作 10-28 实际值的事故正是由此产生。只对 A 股/港股按时段判定，其它市场返回
    ``False``（宁可漏判，不可误清）。
    """
    try:
        stamp = datetime.fromisoformat(str(verified_at or "").strip().replace("T", " ")[:19])
    except ValueError:
        return False
    try:
        target = date.fromisoformat(str(target_day)[:10])
    except ValueError:
        return False
    if stamp.date() <= target:
        return False
    try:
        from src.core.trading_calendar import get_market_for_stock, is_market_open

        market = get_market_for_stock(code) or "cn"
        window = _SESSION_WINDOWS.get(market)
        if window is None or not is_market_open(market, stamp.date()):
            return False
        minutes = stamp.hour * 60 + stamp.minute
        return window[0] <= minutes <= window[1]
    except Exception as exc:  # noqa: BLE001 - 日历不可用时不判定
        logger.debug("[NDL] 日历不可用，跳过错日判定 %s %s: %s", code, target_day, exc)
        return False


def repair_verified(
    *,
    days: Optional[int] = None,
    target_date: Optional[str] = None,
    tolerance_pct: Optional[float] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """重新核对窗口内**已核对**的行，修掉历史错日回填（幂等，可重复执行）。

    背景（2026-10-30 审计）：10-29 盘中跑核对时，仓库还没有 10-28 的日线，
    ``_load_actual_live`` 用当天盘中快照兜底，把 10-29 的盘中价写成了 10-28 的实际四价。
    护栏已在取数侧补上（见 :func:`_live_quote_session_day`），这里修历史数据。

    逐行判定：
      1. **仓库有目标日日线**：与现存 actual 四价对比，任一字段相对偏差超过
         ``tolerance_pct``（默认 ``KRONOS_NEXT_DAY_REPAIR_TOLERANCE_PCT``=1%）→ 用仓库真值
         重写 ``actual_*`` / ``dev_*`` 与自动质量标记；容差内视为一致，保持不动。
      2. **仓库没有目标日日线**：若该行是在「目标日之后的交易日盘中」核对的，实际值必然
         来自当天盘中快照 → 清空 ``actual_*/dev_*/verified_at`` 回到待核对（仓库补齐后由
         正常核对流程回填）；其它情况无法判定，保持原样。
    """
    days = _LEDGER_KEEP_DAYS if days is None else int(days)
    tol = float(_REPAIR_TOLERANCE_PCT if tolerance_pct is None else tolerance_pct)
    cutoff = (_today() - timedelta(days=days)).isoformat()
    result: Dict[str, Any] = {
        "scanned": 0, "repaired": 0, "cleared": 0, "ok": 0, "no_truth": 0,
        "dry_run": bool(dry_run), "tolerance_pct": tol,
    }
    conn = _connect()
    try:
        sql = (
            "SELECT id, stock_code, target_date, pred_open, pred_high, pred_low, pred_close,"
            " actual_open, actual_high, actual_low, actual_close, verified_at, actual_quality_reason"
            " FROM next_day_forecasts WHERE actual_close IS NOT NULL AND target_date >= ?"
        )
        params: List[Any] = [cutoff]
        if target_date:
            sql += " AND target_date = ?"
            params.append(str(target_date)[:10])
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        result["scanned"] = len(rows)
        if not rows:
            return result

        bars = _warehouse_bars_for_days(sorted({r["target_date"] for r in rows}))
        if bars is None:
            # 仓库读不到时不做任何改写：宁可不修，也不能拿旧值当新值。
            result["warehouse_unavailable"] = True
            return result

        for row in rows:
            code = str(row["stock_code"] or "").strip().upper()
            target = str(row["target_date"])[:10]
            bar = bars.get((code, target))
            if bar is None:
                if _verified_in_later_session(row["verified_at"], target, code):
                    result["cleared"] += 1
                    if not dry_run:
                        conn.execute(
                            "UPDATE next_day_forecasts SET actual_open = NULL, actual_high = NULL,"
                            " actual_low = NULL, actual_close = NULL, dev_open_pct = NULL,"
                            " dev_high_pct = NULL, dev_low_pct = NULL, dev_close_pct = NULL,"
                            " dev_close_abs = NULL, verified_at = NULL, actual_quality_reason = NULL"
                            " WHERE id = ?",
                            (row["id"],),
                        )
                else:
                    result["no_truth"] += 1
                continue

            worst = 0.0
            for key, col in (("open", "actual_open"), ("high", "actual_high"),
                             ("low", "actual_low"), ("close", "actual_close")):
                stored, truth = row[col], bar.get(key)
                if truth:
                    if stored is None:
                        worst = float("inf")
                        break
                    worst = max(worst, abs(float(stored) - float(truth)) / float(truth) * 100.0)
            if worst <= tol:
                result["ok"] += 1
                continue

            devs: Dict[str, Optional[float]] = {}
            for key, col in (("open", "pred_open"), ("high", "pred_high"),
                             ("low", "pred_low"), ("close", "pred_close")):
                pred, act = row[col], bar.get(key)
                devs[f"dev_{key}_pct"] = (
                    round((pred - act) / act * 100.0, 3) if (pred is not None and act) else None
                )
            dev_close_abs = (
                round(row["pred_close"] - bar["close"], 3)
                if (row["pred_close"] is not None and bar.get("close")) else None
            )
            reason = str(row.get("actual_quality_reason") or "").strip()
            if not reason and devs["dev_close_pct"] is not None \
                    and abs(devs["dev_close_pct"]) > _ACTUAL_DEVIATION_LIMIT_PCT:
                reason = _ACTUAL_DEVIATION_REASON
            result["repaired"] += 1
            if not dry_run:
                conn.execute(
                    "UPDATE next_day_forecasts SET actual_open = ?, actual_high = ?,"
                    " actual_low = ?, actual_close = ?, dev_open_pct = ?, dev_high_pct = ?,"
                    " dev_low_pct = ?, dev_close_pct = ?, dev_close_abs = ?, verified_at = ?,"
                    " actual_quality_reason = ? WHERE id = ?",
                    (
                        bar.get("open"), bar.get("high"), bar.get("low"), bar.get("close"),
                        devs["dev_open_pct"], devs["dev_high_pct"], devs["dev_low_pct"],
                        devs["dev_close_pct"], dev_close_abs,
                        datetime.now().isoformat(timespec="seconds"),
                        reason or None, row["id"],
                    ),
                )
        if not dry_run:
            conn.commit()
        if result["repaired"] or result["cleared"]:
            logger.info(
                "[NDL] 历史核对修复：重写 %d 条、清空 %d 条（容差 %.2f%%）",
                result["repaired"], result["cleared"], tol,
            )
        return result
    finally:
        conn.close()


def prune(*, keep_days: Optional[int] = None, conn: Optional[sqlite3.Connection] = None) -> int:
    """删除 ``as_of_date`` 早于 N 天的记录（默认 30 天）。返回删除条数。"""
    return prune_ledger(
        table="next_day_forecasts",
        keep_days=keep_days,
        default_days=_LEDGER_KEEP_DAYS,
        connect=_connect,
        conn=conn,
        today=_today,
    )


# ── 基准口径：面板四价优先 ───────────────────────────────────────────────────
#
# 「预测 vs 实际」的**基准**一律取「面板四价」（评分快照的融合输出，也就是详情页
# 卡片与列表页显示的那一套）；只有没入选评分池、拿不到面板档的标的，才退回本行
# 自身留存的口径（engine_tier: kronos / engine / listing-prior；``fallback`` 为历史档）。
#
# 为什么必须统一：留存在先、展示在后。同一 (标的, 目标日) 上完全可能是「每夜全盘
# 留存的 Tier 2 引擎行」先落库，而评分快照（Kronos 面板）后生成——它不会覆盖旧行
# （首次留存不可修改）。此时界面显示的是面板四价、偏离却按引擎那轮算，用户看到的是
# 两组互相矛盾的数字。基准统一之后，展示、偏离、定级、统计、CSV 全部同源；
# pred_* / model_raw_* 等原始列一字不改，仍可做逐层归因与来源分组。
_BASELINE_KEYS = ("open", "high", "low", "close")


def _baseline_price(row: Dict[str, Any], key: str) -> Optional[float]:
    """基准口径取价：优先面板（评分快照融合）四价，缺失时退回本行留存口径。"""
    value = row.get(f"base_{key}")
    return row.get(f"pred_{key}") if value is None else value


def _apply_baseline(row: Dict[str, Any], shown: Optional[Dict[str, Any]]) -> None:
    """给一行台账套上「基准口径」，并按基准重算偏离。

    ``base_*`` = 面板四价（``shown``，来自融合台账）优先，缺哪一项就退回该行自己的
    ``pred_*``；``base_source`` 记录这组基准价的口径（panel / engine / kronos …），
    缺字段的老融合行记为 ``snapshot``（来自快照但口径未标注）。
    """
    shown = shown or {}
    has_panel = any(shown.get(key) is not None for key in _BASELINE_KEYS)
    for key in _BASELINE_KEYS:
        panel_value = shown.get(key) if has_panel else None
        row[f"base_{key}"] = panel_value if panel_value is not None else row.get(f"pred_{key}")
    if has_panel:
        row["base_source"] = str(shown.get("source") or "snapshot")
    else:
        row["base_source"] = str(row.get("engine_tier") or "kronos")

    # 偏离按基准口径重算（幂等：没有面板档时算出来与留存值相同）
    for key in _BASELINE_KEYS:
        pred = row[f"base_{key}"]
        act = row.get(f"actual_{key}")
        row[f"dev_{key}_pct"] = (
            round((float(pred) - float(act)) / float(act) * 100.0, 3)
            if (pred is not None and act) else None
        )
    base_close, actual_close = row["base_close"], row.get("actual_close")
    row["dev_close_abs"] = (
        round(float(base_close) - float(actual_close), 3)
        if (base_close is not None and actual_close is not None) else None
    )


def _is_quality_excluded(row: Dict[str, Any]) -> bool:
    """该行是否因真实四价不可比（除权/行情错位）而必须从精度统计中剔除。

    ``actual_quality_reason`` 非空 = 回填阶段已判定「真实值与预测不同口径」：
    最典型的是除权（复权前的锚点价 vs 复权后的真实价，比值 0.44~1.95），
    把这种行计入 MAPE/命中率/覆盖率/榜单，得到的误差不是模型能力而是复权噪声。
    预测值本身一字不改，仍保留在台账里可追溯；只是不参与统计与排名。
    """
    return bool(str(row.get("actual_quality_reason") or "").strip())


def _display_by_target_map(days: int) -> Dict[str, Any]:
    """融合台账的「展示口径四价」映射；不可用时返回空表，不阻断台账读取。"""
    try:
        from src.services.quant.next_day_fusion_ledger import display_by_target

        return display_by_target(days=max(int(days), _LEDGER_KEEP_DAYS))
    except Exception as exc:  # noqa: BLE001 - 融合台账不可用时按无展示口径处理
        logger.info("[NDL] 展示口径四价不可用: %s", exc)
        return {}


def _enrich_row(row: Dict[str, Any], display: Dict[str, Any]) -> Dict[str, Any]:
    """补齐单行的来源档、展示口径四价、基准偏离、定级与校验状态（幂等）。"""
    # engine_tier 列是后加的：旧行（列还不存在时写入）都来自 Kronos 主链路，
    # 这里补成 kronos，回测按来源分组时不会出现一个空的「未知」桶。
    if not row.get("engine_tier"):
        row["engine_tier"] = "kronos"
    key = f"{str(row.get('stock_code') or '').strip().upper().split('.')[0]}|{str(row.get('target_date'))[:10]}"
    shown = display.get(key)
    row["display_open"] = shown.get("open") if shown else None
    row["display_high"] = shown.get("high") if shown else None
    row["display_low"] = shown.get("low") if shown else None
    row["display_close"] = shown.get("close") if shown else None
    row["display_source"] = "fusion" if shown else None
    # 基准口径（面板优先）定下来之后，偏离/最大偏离字段/定级都跟着走
    _apply_baseline(row, shown)
    row["max_dev_field"] = _max_dev_field(row)
    row["grade"] = grade_row(row)["grade"]
    # 校验状态：有真实四价时按偏离定级，未核对时保留写入阶段的静态合规结论
    row["validation_status"] = validation_status_for_row(row)
    return row


def list_recent(
    *, code: Optional[str] = None, days: Optional[int] = None, limit: int = 200
) -> List[Dict[str, Any]]:
    """按时间倒序列出留存记录（含实际值与偏离），供界面/核对使用。

    每行会补上「基准口径」：``base_*`` + ``base_source``（面板四价优先，见
    :func:`_apply_baseline`），``dev_*`` / ``max_dev_field`` / ``grade`` 都按基准口径算。
    """
    days = _LEDGER_KEEP_DAYS if days is None else int(days)
    cutoff = (_today() - timedelta(days=days)).isoformat()
    sql = "SELECT * FROM next_day_forecasts WHERE as_of_date >= ?"
    params: List[Any] = [cutoff]
    if code:
        sql += " AND stock_code = ?"
        params.append(str(code).strip().upper())
    sql += " ORDER BY target_date DESC, id DESC LIMIT ?"
    params.append(int(limit))
    conn = _connect()
    try:
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()

    # 展示口径四价（融合后）：面板/卡片显示的就是这一套，可能 ≠ 本台账留存的
    # 收缩后(pred_*)/模型原始(model_raw_*)值。这里并列透出，让「历史留存」与
    # 「当前展示」在同一行可对照，而不是让用户看到两个莫名其妙的数字。
    display = _display_by_target_map(days)
    return [_enrich_row(r, display) for r in rows]


def _iter_ledger_rows(
    *, code: Optional[str] = None, days: Optional[int] = None, batch: int = 1000
) -> Iterator[Dict[str, Any]]:
    """按 ``id`` 升序分批遍历窗口内的**全部**留存行，供批量校验用。

    ``list_recent`` 有条数上限（界面分页语义），批量校验必须覆盖全量：
    全市场每天数千条、保留 30 天时，按条数截断只会校验最近一小段。
    """
    days = _LEDGER_KEEP_DAYS if days is None else int(days)
    cutoff = (_today() - timedelta(days=days)).isoformat()
    display = _display_by_target_map(days)
    conn = _connect()
    try:
        last_id = 0
        while True:
            sql = "SELECT * FROM next_day_forecasts WHERE as_of_date >= ? AND id > ?"
            params: List[Any] = [cutoff, last_id]
            if code:
                sql += " AND stock_code = ?"
                params.append(str(code).strip().upper())
            sql += " ORDER BY id ASC LIMIT ?"
            params.append(int(batch))
            rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
            if not rows:
                break
            for row in rows:
                last_id = int(row["id"])
                yield _enrich_row(row, display)
            if len(rows) < batch:
                break
    finally:
        conn.close()


def _max_dev_field(row: Dict[str, Any]) -> Optional[str]:
    """指出偏离最大的字段（仅在有实际值时）。"""
    best, best_abs = None, -1.0
    for key, label in (("dev_open_pct", "开盘"), ("dev_high_pct", "最高"),
                       ("dev_low_pct", "最低"), ("dev_close_pct", "收盘")):
        v = row.get(key)
        if v is None:
            continue
        if abs(v) > best_abs:
            best, best_abs = label, abs(v)
    return best


def grade_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """给一条已核对记录定级：精准 / 标准 / 偏离 / 错误。

    - **精准**：|收盘偏离| ≤ 1.0% 且方向未反转
    - **标准**：|收盘偏离| ≤ 2.5% 且方向未反转
    - **偏离**：|收盘偏离| ≤ 5.0%
    - **错误**：|收盘偏离| > 5.0%，或方向反转（预测涨实际跌 / 预测跌实际涨）

    未核对（无实际值）返回 ``{"grade": None}``。

    方向判定带中性死区（``KRONOS_NEXT_DAY_GRADE_FLAT_PCT``，默认 0.05%）：预测收盘与昨收
    的差距小于它时不做方向判断，因此也不计「方向反转」——这是「锚点优先」收盘口径
    落地前的必要配套，否则预测≈昨收会被大量真实单边日误判成错误。
    """
    dev = row.get("dev_close_pct")
    if dev is None:
        return {"grade": None, "direction_ok": None, "reason": "未核对"}
    if _is_quality_excluded(row):
        # 除权/行情错位：真实值与预测不同口径，定级无意义（见 _is_quality_excluded）。
        return {
            "grade": None,
            "direction_ok": None,
            "reason": str(row.get("actual_quality_reason") or _ACTUAL_DEVIATION_REASON),
        }
    anchor = row.get("anchor_close")
    actual = row.get("actual_close")
    # 方向判定跟着基准口径走（面板优先，见 _apply_baseline）
    pred = _baseline_price(row, "close")
    direction_ok = None
    if None not in (anchor, actual, pred) and anchor:
        actual_move = abs(actual - anchor) / anchor * 100
        pred_move = abs(pred - anchor) / anchor * 100
        if actual_move >= _DIRECTION_EFFECTIVE_MOVE_PCT and pred_move >= _GRADE_FLAT_PCT:  # 忽略平盘噪声 / 预测持平
            direction_ok = ((pred - anchor) > 0) == ((actual - anchor) > 0)
    mag = abs(dev)
    if direction_ok is False:
        return {"grade": "错误", "direction_ok": False, "reason": "方向反转"}
    if mag <= _GRADE_EXACT_PCT:
        return {"grade": "精准", "direction_ok": direction_ok, "reason": f"|偏离|={mag:.2f}%"}
    if mag <= _GRADE_NORMAL_PCT:
        return {"grade": "标准", "direction_ok": direction_ok, "reason": f"|偏离|={mag:.2f}%"}
    if mag <= _GRADE_DEVIATED_PCT:
        return {"grade": "偏离", "direction_ok": direction_ok, "reason": f"|偏离|={mag:.2f}%"}
    return {"grade": "错误", "direction_ok": direction_ok, "reason": f"|偏离|={mag:.2f}%"}


_FIELD_DEFS = (
    ("open", "pred_open", "actual_open", "开盘"),
    ("high", "pred_high", "actual_high", "最高"),
    ("low", "pred_low", "actual_low", "最低"),
    ("close", "pred_close", "actual_close", "收盘"),
)

# ⚠️ 逐字段精度按**基准口径**统计（见 _baseline_price）：有面板档就用面板四价，
# 没有才退回上面 _FIELD_DEFS 里的 pred_* 列。展示与统计必须同一套价格，
# 否则「表里显示面板、表头统计引擎」。


def _field_stats(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """逐字段精度：开/高/低/收各自的 MAPE、命中率、方向与基线。

    高/低是极值（含影线），点误差天然偏大，因此额外给出「包住率」与
    「预测带宽/实际带宽」，避免只用点精准率驱动收窄。所有指标都基于
    已核对记录（actual_* 非空），未核对样本不计入分母。
    """
    import numpy as np

    out: Dict[str, Any] = {}
    for key, _pred_col, actual_col, label in _FIELD_DEFS:
        samples = [
            r for r in rows
            if _baseline_price(r, key) is not None and r.get(actual_col)
            and not _is_quality_excluded(r)
        ]
        n = len(samples)
        if not n:
            out[key] = {"label": label, "n": 0}
            continue
        ape = [
            abs(float(_baseline_price(r, key)) - float(r[actual_col])) / float(r[actual_col]) * 100.0
            for r in samples
        ]
        hit1 = sum(1 for x in ape if x <= 1.0)
        hit25 = sum(1 for x in ape if x <= 2.5)
        dir_n = dir_ok = 0
        for r in samples:
            anchor = r.get("anchor_close")
            if not anchor:
                continue
            actual_move = (float(r[actual_col]) - float(anchor)) / float(anchor) * 100.0
            if abs(actual_move) < 0.2:
                continue
            dir_n += 1
            if (float(_baseline_price(r, key)) - float(anchor) > 0) == (float(r[actual_col]) - float(anchor) > 0):
                dir_ok += 1
        anchor_ape = [
            abs(float(r["anchor_close"]) - float(r[actual_col])) / float(r[actual_col]) * 100.0
            for r in samples
            if r.get("anchor_close")
        ]
        entry: Dict[str, Any] = {
            "label": label,
            "n": n,
            "mape_mean_pct": round(float(np.mean(ape)), 3),
            "mape_median_pct": round(float(np.median(ape)), 3),
            "hit_1pct": round(hit1 / n * 100.0, 2),
            "hit_25pct": round(hit25 / n * 100.0, 2),
            "direction_hit_rate_pct": round(dir_ok / dir_n * 100.0, 2) if dir_n else None,
            "anchor_mape_mean_pct": round(float(np.mean(anchor_ape)), 3) if anchor_ape else None,
        }
        if key == "high":
            contained = sum(1 for r in samples if float(_baseline_price(r, key)) >= float(r[actual_col]))
            entry["containment_pct"] = round(contained / n * 100.0, 2)
        elif key == "low":
            contained = sum(1 for r in samples if float(_baseline_price(r, key)) <= float(r[actual_col]))
            entry["containment_pct"] = round(contained / n * 100.0, 2)
        out[key] = entry

    band_rows = [
        r for r in rows
        if _baseline_price(r, "high") and _baseline_price(r, "low")
        and r.get("actual_high") and r.get("actual_low") and r.get("anchor_close")
        and not _is_quality_excluded(r)
    ]
    if band_rows:
        pred_width = [
            (float(_baseline_price(r, "high")) - float(_baseline_price(r, "low"))) / float(r["anchor_close"]) * 100.0
            for r in band_rows
        ]
        actual_width = [
            (float(r["actual_high"]) - float(r["actual_low"])) / float(r["anchor_close"]) * 100.0
            for r in band_rows
        ]
        both = sum(
            1 for r in band_rows
            if float(_baseline_price(r, "low")) <= float(r["actual_low"])
            and float(_baseline_price(r, "high")) >= float(r["actual_high"])
        )
        pred_mean = float(np.mean(pred_width))
        actual_mean = float(np.mean(actual_width))
        out["band"] = {
            "label": "振幅区间",
            "n": len(band_rows),
            "pred_width_mean_pct": round(pred_mean, 3),
            "actual_width_mean_pct": round(actual_mean, 3),
            "width_ratio": round(pred_mean / actual_mean, 3) if actual_mean else None,
            "both_contained_pct": round(both / len(band_rows) * 100.0, 2),
        }
    return out


def _unavailable_count(*, days: Optional[int] = None, code: Optional[str] = None) -> int:
    """窗口内被判定「无法核对」（停牌/退市）的行数。

    单独给出这个数字，是为了让「已核对 / 待核对」两个口径可解释：这些行不是漏核，
    而是标的当天根本没有行情，永远不会有实际四价。
    """
    window = _LEDGER_KEEP_DAYS if days is None else int(days)
    cutoff = (_today() - timedelta(days=window)).isoformat()
    sql = (
        "SELECT count(*) FROM next_day_forecasts WHERE unavailable_reason IS NOT NULL AND as_of_date >= ?"
    )
    params: List[Any] = [cutoff]
    if code:
        sql += " AND stock_code = ?"
        params.append(str(code).strip().upper())
    conn = _connect()
    try:
        row = conn.execute(sql, params).fetchone()
        return int(row[0]) if row else 0
    finally:
        conn.close()


def _empty_direction_diagnostics() -> Dict[str, Any]:
    """方向能力诊断的空契约：无已核对样本时也返回完整字段，前端不必另写判空分支。"""
    return {
        "effective_days": 0,
        "covered": 0,
        "coverage_pct": None,
        "always_up_hit_rate_pct": None,
        "always_down_hit_rate_pct": None,
        "baseline_hit_rate_pct": None,
        "direction_hit_rate_pct": None,
        "edge_vs_baseline_pct": None,
        "verdict": "样本不足，方向能力无法评估",
        "note": "方向命中率必须与恒定基线在同一批样本上对照；日频次日方向弱可预测，单独看命中率会高估能力。",
    }


def _direction_diagnostics(
    *,
    effective_days: int,
    covered: int,
    dir_ok: int,
    baseline_up: int,
    baseline_down: int,
) -> Dict[str, Any]:
    """把「方向命中率」放回它该在的参照系里。

    关键：恒定看涨 / 恒定看跌基线只在 **有方向判断的同一批样本**（`covered`）上计算，
    与 `direction_hit_rate_pct` 分母完全一致，才是可比的。否则一边是全体有效方向日、
    一边是覆盖内样本，边际（edge）会被分母差异污染成假优势。
    """
    baseline_n = baseline_up + baseline_down
    hit_pct = round(dir_ok / covered * 100, 2) if covered else None
    up_pct = round(baseline_up / baseline_n * 100, 2) if baseline_n else None
    down_pct = round(baseline_down / baseline_n * 100, 2) if baseline_n else None
    baseline_pct = round(max(baseline_up, baseline_down) / baseline_n * 100, 2) if baseline_n else None
    edge = round(hit_pct - baseline_pct, 2) if hit_pct is not None and baseline_pct is not None else None

    if edge is None:
        verdict = "样本不足，方向能力无法评估"
    elif edge >= 1.0:
        verdict = "方向信号优于恒定基线"
    elif edge > -1.0:
        verdict = "方向信号与恒定基线相当，按方向行动无优势"
    else:
        verdict = "方向信号弱于恒定基线，建议以观望为主"

    return {
        "effective_days": effective_days,
        "covered": covered,
        "coverage_pct": round(covered / effective_days * 100, 2) if effective_days else None,
        "always_up_hit_rate_pct": up_pct,
        "always_down_hit_rate_pct": down_pct,
        "baseline_hit_rate_pct": baseline_pct,
        "direction_hit_rate_pct": hit_pct,
        "edge_vs_baseline_pct": edge,
        "verdict": verdict,
        "note": "基线与命中率同批同分母；命中率高于 50% 不等于有方向能力，须先跑赢恒定基线。",
    }


#: 缺口专项评估口径（P2-1）：样本需覆盖的目标日下限、方向死区与分档边界。
_GAP_MIN_TARGET_DAYS = 20
_GAP_DIRECTION_MIN_MOVE_PCT = 0.2
_GAP_PRED_ZERO_BAND_PCT = 0.05
_GAP_OUTLIER_PCT = 30.0
_GAP_LIMIT_TOLERANCE = 0.0051
_GAP_BUCKETS = (
    ("flat", "平开", 0.0, 0.5),
    ("small", "小缺口", 0.5, 2.0),
    ("medium", "中缺口", 2.0, 5.0),
    ("large", "大缺口", 5.0, None),
)


def _num(value: Any) -> Optional[float]:
    """宽松数值解析：非数值/非有限值返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _mean_or_none(values: List[float]) -> Optional[float]:
    return round(sum(values) / len(values), 3) if values else None


def _median_or_none(values: List[float]) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return round(ordered[mid], 3)
    return round((ordered[mid - 1] + ordered[mid]) / 2.0, 3)


def _gap_limit_rate(code: str, name: str, cache: Dict[tuple, Optional[float]]) -> Optional[float]:
    """按统一板块口径取涨跌幅上限（带进程内缓存，避免全市场逐行重复判定）。"""
    key = (code, name)
    if key in cache:
        return cache[key]
    rate: Optional[float] = None
    if code:
        try:
            from src.core.price_limit import board_limit_rate

            rate = board_limit_rate(code, name or None)
        except Exception as exc:  # noqa: BLE001 - 规则不可用时不做限价标记
            logger.debug("[NDL] 涨跌停率解析失败 %s: %s", code, exc)
            rate = None
    cache[key] = rate
    return rate


def _gap_sample(row: Dict[str, Any]) -> Optional[Dict[str, float]]:
    """把一行台账换算成缺口口径的误差样本；缺任一价格时返回 None。"""
    anchor = _num(row.get("anchor_close"))
    actual = _num(row.get("actual_open"))
    pred = _num(_baseline_price(row, "open"))
    if not anchor or anchor <= 0 or not actual or actual <= 0 or not pred or pred <= 0:
        return None
    pred_gap = (pred / anchor - 1.0) * 100.0
    actual_gap = (actual / anchor - 1.0) * 100.0
    raw = _num(row.get("model_raw_open"))
    return {
        "code": _canonical_code(row.get("stock_code")),
        "name": str(row.get("stock_name") or ""),
        "anchor": anchor,
        "actual": actual,
        "pred": pred,
        "pred_gap": pred_gap,
        "actual_gap": actual_gap,
        # 与 ohlc_rejudge.prior_gate 同名同义：|实际开盘 − 预测开盘| / 预测开盘 × 100
        "gap_err_pct": abs(actual - pred) / pred * 100.0,
        # 缺口本身的误差（百分点）：|预测缺口% − 实际缺口%|
        "gap_err_pp": abs(pred_gap - actual_gap),
        "open_err_pct": abs(pred - actual) / actual * 100.0,
        "baseline_open_err_pct": abs(anchor - actual) / actual * 100.0,
        "raw_err_pct": (abs(float(raw) - actual) / actual * 100.0) if raw else None,
        # 9:25 重判留痕（按竞价等级分层评估用）
        "auction_level": str(row.get("auction_level") or "unknown").strip().lower(),
        "checkpoint": str(row.get("rejudge_checkpoint") or "").strip(),
        "actual_close": _num(row.get("actual_close")),
        "_fixed_close": _num(_baseline_price(row, "close")),
        "rejudge_open": _num(row.get("rejudge_open")),
        "rejudge_close": _num(row.get("rejudge_close")),
        "rejudge_gap_pct": _num(row.get("rejudge_gap_pct")),
        "rejudge_confidence": _num(row.get("rejudge_confidence")),
    }


def _gap_subset_summary(samples: List[Dict[str, Any]]) -> Dict[str, Any]:
    """一组缺口样本的汇总：开盘误差、缺口误差、对零缺口基线的胜率与方向命中。"""
    n = len(samples)
    if not n:
        return {
            "n": 0,
            "open_mape_pct": None,
            "baseline_open_mape_pct": None,
            "gap_err_pct_mean": None,
            "gap_err_pp_mean": None,
            "beat_zero_gap_baseline_pct": None,
            "gap_direction_n": 0,
            "gap_direction_hit_rate_pct": None,
        }
    dir_samples = [
        s for s in samples
        if abs(s["actual_gap"]) >= _GAP_DIRECTION_MIN_MOVE_PCT
        and abs(s["pred_gap"]) >= _GAP_PRED_ZERO_BAND_PCT
    ]
    dir_ok = sum(1 for s in dir_samples if (s["pred_gap"] > 0) == (s["actual_gap"] > 0))
    beat = sum(1 for s in samples if s["open_err_pct"] < s["baseline_open_err_pct"])
    return {
        "n": n,
        "open_mape_pct": _mean_or_none([s["open_err_pct"] for s in samples]),
        "baseline_open_mape_pct": _mean_or_none([s["baseline_open_err_pct"] for s in samples]),
        "gap_err_pct_mean": _mean_or_none([s["gap_err_pct"] for s in samples]),
        "gap_err_pp_mean": _mean_or_none([s["gap_err_pp"] for s in samples]),
        "beat_zero_gap_baseline_pct": round(beat / n * 100.0, 2),
        "gap_direction_n": len(dir_samples),
        "gap_direction_hit_rate_pct": round(dir_ok / len(dir_samples) * 100.0, 2) if dir_samples else None,
    }


def _gap_stats(
    rows: List[Dict[str, Any]],
    *,
    excluded_quality: int = 0,
    min_target_days: int = _GAP_MIN_TARGET_DAYS,
) -> Dict[str, Any]:
    """缺口专项评估 + A/B 对照（P2-1）。

    同一批已核对样本上并列三个开盘口径：
    - ``final``：台账最终口径（面板优先的 ``base_open``，退回 ``pred_open``）；
    - ``zero_gap_baseline``：零缺口基线，即直接用锚点收盘当开盘价；
    - ``raw_model``：模型原始开盘价 ``model_raw_open``（若有），用于观察校准前后差异。

    ``gap_err_pct`` 沿用 ``ohlc_rejudge.prior_gate`` 的定义（|实际−预测|/预测×100），
    ``gap_err_pp`` 是缺口百分点误差；``buckets`` 按**实际**缺口绝对值分档；
    ``quality_flags`` 中 ``limit_open_up`` / ``limit_open_down`` 用板块统一涨跌停率
    （``src.core.price_limit.board_limit_rate``）对实际开盘价判定，``gap_outlier``
    为 |实际缺口| > 30%，``ex_rights`` 取台账已标记的除权/行情错位行数（不进入样本）。
    ``prev_close_source`` 记录 ``anchor_source`` 分布；台账没有单独保存交易所
    ``pre_close``，这是前收来源可核对的替代口径。
    """
    samples: List[Dict[str, Any]] = []
    flag_counts = {"limit_open_up": 0, "limit_open_down": 0, "gap_outlier": 0}
    source_counts: Dict[str, int] = {}
    target_days = set()
    rate_cache: Dict[tuple, Optional[float]] = {}
    for row in rows:
        sample = _gap_sample(row)
        if sample is None:
            continue
        source = str(row.get("anchor_source") or "unknown").strip() or "unknown"
        source_counts[source] = source_counts.get(source, 0) + 1
        rate = _gap_limit_rate(sample["code"], sample["name"], rate_cache)
        if rate is not None:
            limit_up = round(sample["anchor"] * (1.0 + rate), 4)
            limit_down = round(sample["anchor"] * (1.0 - rate), 4)
            if abs(sample["actual"] - limit_up) <= _GAP_LIMIT_TOLERANCE:
                flag_counts["limit_open_up"] += 1
            if abs(sample["actual"] - limit_down) <= _GAP_LIMIT_TOLERANCE:
                flag_counts["limit_open_down"] += 1
        if abs(sample["actual_gap"]) > _GAP_OUTLIER_PCT:
            flag_counts["gap_outlier"] += 1
        day = str(row.get("target_date") or "")[:10]
        if day:
            target_days.add(day)
        samples.append(sample)

    overall = _gap_subset_summary(samples)
    buckets: List[Dict[str, Any]] = []
    for key, label, lower, upper in _GAP_BUCKETS:
        subset = [
            s for s in samples
            if abs(s["actual_gap"]) >= lower and (upper is None or abs(s["actual_gap"]) < upper)
        ]
        entry: Dict[str, Any] = {
            "key": key, "label": label,
            "min_abs_gap_pct": lower, "max_abs_gap_pct": upper,
        }
        entry.update(_gap_subset_summary(subset))
        buckets.append(entry)

    raw_err = [s["raw_err_pct"] for s in samples if s["raw_err_pct"] is not None]
    raw_beat = sum(
        1 for s in samples
        if s["raw_err_pct"] is not None and s["open_err_pct"] < s["raw_err_pct"]
    )
    beat = overall.get("beat_zero_gap_baseline_pct")

    # 按竞价数据等级分层：观察真实竞价 / 代理竞价 / 无竞价下的固定预测开盘误差。
    auction_counts: Dict[str, int] = {}
    by_auction_level: Dict[str, Dict[str, Any]] = {}
    for level in ("real", "proxy", "missing", "unknown"):
        subset = [s for s in samples if s["auction_level"] == level]
        if subset:
            auction_counts[level] = len(subset)
            by_auction_level[level] = _gap_subset_summary(subset)

    # 9:25 重判留痕对照：同一批样本上并列固定预测与重判的开盘/收盘误差。
    rejudge_samples = [s for s in samples if s["rejudge_open"]]
    rj_open_err = [
        abs(s["rejudge_open"] - s["actual"]) / s["actual"] * 100.0
        for s in rejudge_samples
    ]
    fixed_open_err = [s["open_err_pct"] for s in rejudge_samples]
    rj_beat = sum(1 for a, b in zip(rj_open_err, fixed_open_err, strict=True) if a < b)
    rj_close_pairs = [
        (s, abs(s["rejudge_close"] - s["actual_close"]) / s["actual_close"] * 100.0)
        for s in rejudge_samples
        if s["rejudge_close"] and s["actual_close"]
    ]
    checkpoint_counts: Dict[str, int] = {}
    for s in rejudge_samples:
        key = s["checkpoint"] or "unknown"
        checkpoint_counts[key] = checkpoint_counts.get(key, 0) + 1
    by_rj_auction: Dict[str, Dict[str, Any]] = {}
    for level in ("real", "proxy", "missing", "unknown"):
        subset = [s for s in rejudge_samples if s["auction_level"] == level]
        if subset:
            by_rj_auction[level] = {
                "n": len(subset),
                "rejudge_open_mape_pct": _mean_or_none([
                    abs(s["rejudge_open"] - s["actual"]) / s["actual"] * 100.0
                    for s in subset
                ]),
                "fixed_open_mape_pct": _mean_or_none([s["open_err_pct"] for s in subset]),
            }
    rejudge_summary = {
        "n": len(rejudge_samples),
        "coverage_pct": round(len(rejudge_samples) / len(samples) * 100.0, 2) if samples else None,
        "auction_level": {
            level: sum(1 for s in rejudge_samples if s["auction_level"] == level)
            for level in ("real", "proxy", "missing", "unknown")
            if any(s["auction_level"] == level for s in rejudge_samples)
        },
        "checkpoints": checkpoint_counts,
        "rejudge_open_mape_pct": _mean_or_none(rj_open_err),
        "fixed_open_mape_pct": _mean_or_none(fixed_open_err),
        "rejudge_beat_fixed_pct": round(rj_beat / len(rj_open_err) * 100.0, 2) if rj_open_err else None,
        "rejudge_close_mape_pct": _mean_or_none([v for _, v in rj_close_pairs]),
        "fixed_close_mape_pct": _mean_or_none([
            abs(s["_fixed_close"] - s["actual_close"]) / s["actual_close"] * 100.0
            for s, _ in rj_close_pairs
            if s.get("_fixed_close")
        ]),
        "by_auction_level": by_rj_auction,
    }

    if not samples:
        verdict = "无可用缺口样本"
    elif len(target_days) < int(min_target_days):
        verdict = "样本目标日 %d < %d，仅作参考" % (len(target_days), int(min_target_days))
    elif beat is not None and beat > 55.0:
        verdict = "最终开盘预测优于零缺口基线（缺口信息有效）"
    elif beat is not None and beat >= 45.0:
        verdict = "与零缺口基线基本持平（缺口预测未显示稳定增益）"
    else:
        verdict = "弱于零缺口基线（缺口预测可能引入噪声）"

    return {
        "n": overall["n"],
        "target_days": len(target_days),
        "min_target_days": int(min_target_days),
        "sufficient": len(target_days) >= int(min_target_days),
        "gap_err_pct_mean": overall["gap_err_pct_mean"],
        "gap_err_pct_median": _median_or_none([s["gap_err_pct"] for s in samples]),
        "gap_err_pp_mean": overall["gap_err_pp_mean"],
        "open_mape_pct": overall["open_mape_pct"],
        "baseline_open_mape_pct": overall["baseline_open_mape_pct"],
        "beat_zero_gap_baseline_pct": beat,
        "gap_direction_n": overall["gap_direction_n"],
        "gap_direction_hit_rate_pct": overall["gap_direction_hit_rate_pct"],
        "buckets": buckets,
        "quality_flags": {"ex_rights": int(excluded_quality), **flag_counts},
        "prev_close_source": source_counts,
        "auction_level": auction_counts,
        "by_auction_level": by_auction_level,
        "rejudge": rejudge_summary,
        "variants": {
            "final": {
                "n": overall["n"],
                "open_mape_pct": overall["open_mape_pct"],
                "gap_err_pp_mean": overall["gap_err_pp_mean"],
            },
            "zero_gap_baseline": {
                "n": overall["n"],
                "open_mape_pct": overall["baseline_open_mape_pct"],
                "gap_err_pp_mean": _mean_or_none([abs(s["actual_gap"]) for s in samples]),
            },
            "raw_model": {
                "n": len(raw_err),
                "open_mape_pct": _mean_or_none(raw_err),
                "calibration_beat_raw_pct": round(raw_beat / len(raw_err) * 100.0, 2) if raw_err else None,
            },
        },
        "verdict": verdict,
    }


def stats(*, days: Optional[int] = None, code: Optional[str] = None) -> Dict[str, Any]:
    """已核对记录的精度汇总：MAPE / 命中率 / 方向 / 区间覆盖 / 四档定级分布。

    「标准」= 实盘精度验收口径（MAPE 优于随机游走）；这里额外给出可读的分级，
    便于一眼看出「今天有多少单精准、多少单错了」。

    传入 ``code`` 时只汇总该标的：界面按个股过滤台账时，表头的定级分布/命中率
    必须与表格里的同一只股票对齐，否则会出现「表里只有这只股、表头却是全市场」。
    """
    unavailable = _unavailable_count(days=days, code=code)
    # 必须遍历窗口内**全部**行：``list_recent`` 按目标日倒序截断（默认 5000 条），
    # 单日全盘写入 5,576 行时最新一批就把上限占满，旧批次永远读不到 → verified 恒为 0。
    verified_rows = [r for r in _iter_ledger_rows(code=code, days=days) if r.get("actual_close")]
    # 除权/行情错位的行仍算「已核对」，但真实值不可比 → 不参与精度口径，单独计数便于解释。
    excluded = sum(1 for r in verified_rows if _is_quality_excluded(r))
    rows = [r for r in verified_rows if not _is_quality_excluded(r)]
    if not rows:
        return {
            "verified": 0,
            "excluded_quality": excluded,
            "unavailable": unavailable,
            "grades": {},
            "field_thresholds_pct": {"hit_1pct": 1.0, "hit_25pct": 2.5},
            "fields": _field_stats([]),
            "gap": _gap_stats([], excluded_quality=excluded),
            "direction_diagnostics": _empty_direction_diagnostics(),
        }
    import numpy as np

    # 汇总同样走基准口径（面板优先），与表格里的「预测 OHLC / 偏离 / 定级」同源
    ape = [abs(_baseline_price(r, "close") - r["actual_close"]) / r["actual_close"] * 100 for r in rows]
    hits = sum(1 for x in ape if x <= 1.0)
    anchor_ape = [
        abs(r["anchor_close"] - r["actual_close"]) / r["actual_close"] * 100
        for r in rows
        if r.get("anchor_close")
    ]
    grades: Dict[str, int] = {}
    dir_ok = dir_n = 0
    covered = cov_n = 0
    effective_days = 0
    baseline_up = baseline_down = 0
    for r in rows:
        g = grade_row(r)
        if g["grade"]:
            grades[g["grade"]] = grades.get(g["grade"], 0) + 1
        anchor = r.get("anchor_close")
        actual = r.get("actual_close")
        if anchor and actual is not None and float(anchor) > 0:
            if abs(float(actual) - float(anchor)) / float(anchor) * 100 >= _DIRECTION_EFFECTIVE_MOVE_PCT:
                effective_days += 1
        if g["direction_ok"] is not None:
            dir_n += 1
            dir_ok += int(g["direction_ok"])
            # 恒定基线只在「有方向判断」的同一批样本上累计，保证与命中率同分母可比。
            if anchor and actual is not None and float(anchor) > 0:
                baseline_up += int(float(actual) > float(anchor))
                baseline_down += int(float(actual) <= float(anchor))
        if r.get("range_low") is not None and r.get("range_high") is not None:
            cov_n += 1
            covered += int(r["range_low"] <= r["actual_close"] <= r["range_high"])
    result = {
        "verified": len(rows),
        "excluded_quality": excluded,
        "unavailable": unavailable,
        "mape_mean_pct": round(float(np.mean(ape)), 3),
        "mape_median_pct": round(float(np.median(ape)), 3),
        "hit_rate_pct": round(hits / len(rows) * 100, 2),
        "anchor_mape_mean_pct": round(float(np.mean(anchor_ape)), 3) if anchor_ape else None,
        "direction_hit_rate_pct": round(dir_ok / dir_n * 100, 2) if dir_n else None,
        "direction_diagnostics": _direction_diagnostics(
            effective_days=effective_days,
            covered=dir_n,
            dir_ok=dir_ok,
            baseline_up=baseline_up,
            baseline_down=baseline_down,
        ),
        "range_coverage_pct": round(covered / cov_n * 100, 2) if cov_n else None,
        "grades": grades,
        "grade_thresholds_pct": {
            "精准": _GRADE_EXACT_PCT, "标准": _GRADE_NORMAL_PCT,
            "偏离": _GRADE_DEVIATED_PCT, "错误": f">{_GRADE_DEVIATED_PCT} 或方向反转",
        },
        "field_thresholds_pct": {"hit_1pct": 1.0, "hit_25pct": 2.5},
        "fields": _field_stats(rows),
        "gap": _gap_stats(rows, excluded_quality=excluded),
    }
    markets = sorted({str(r.get("market") or "unknown") for r in rows})
    if len(markets) > 1:
        result["by_market"] = {
            market: _field_stats([
                r for r in rows if str(r.get("market") or "unknown") == market
            ])
            for market in markets
        }
    return result


#: 「最近 N 期」精度的默认期数（四价强弱榜行内摘要用）
RECENT_ACCURACY_PERIODS = 3

#: 单次 IN 查询的代码块大小：老版本 SQLite 绑定变量上限 999，
#: 全市场（5000+ 只）必须分块，否则查询直接失败。
_CODE_QUERY_CHUNK = 400


def recent_accuracy_by_code(
    codes: List[str],
    *,
    periods: int = RECENT_ACCURACY_PERIODS,
    anchor_date: Optional[str] = None,
) -> Dict[str, Dict[str, Any]]:
    """批量计算每只票「最近 N 期」的预测精度摘要（只读，供榜单行内展示）。

    期数口径：取台账里**全市场最近 N 个目标日**，而不是每只票各自最近 N 行——
    这样横向比较时所有票看的是同一批交易日，不会出现「某票停牌后拿更早的行情充近 3 期」。

    传入 ``anchor_date`` 时以该目标日为锚点向前取（榜单应传当前榜的目标日），
    避免把更新但未成批的盘中批次算进「最近 3 期」。

    每只票的同一目标日只取**最新一次写入**（与榜单排名口径一致），随后按
    :func:`grade_row` 定级并统计：四档计数、待核对 / 停牌、收盘 MAPE、≤1% 命中率、
    区间覆盖率。除权/行情错位的行（:func:`_is_quality_excluded`）不参与精度统计。

    返回 ``{code: {...}}``；窗口内没有任何记录的票不出现在结果里。
    读表失败直接抛给调用方（榜单侧会 fail-open，不影响排名）。
    """
    wanted = {_canonical_code(code) for code in codes if str(code or "").strip()}
    if not wanted:
        return {}
    size = max(1, int(periods))
    anchor = str(anchor_date)[:10] if anchor_date else None
    conn = _connect_readonly()
    try:
        if anchor:
            day_rows = conn.execute(
                "SELECT DISTINCT target_date FROM next_day_forecasts "
                "WHERE target_date <= ? ORDER BY target_date DESC",
                (anchor,),
            ).fetchall()
        else:
            day_rows = conn.execute(
                "SELECT DISTINCT target_date FROM next_day_forecasts "
                "ORDER BY target_date DESC"
            ).fetchall()
        # 归一化到 YYYY-MM-DD 后再去重并截取 N 期：个别老行 target_date 带时间后缀，
        # 直接对原始值 DISTINCT 会把同一天算成两期。
        target_days: List[str] = []
        seen_days = set()
        for row in day_rows:
            day = str(row[0] or "")[:10]
            if day and day not in seen_days:
                seen_days.add(day)
                target_days.append(day)
        target_days = target_days[:size]
        if not target_days:
            return {}
        day_marks = ",".join("?" * len(target_days))
        rows: List[Dict[str, Any]] = []
        # 全市场一次要 5000+ 个代码（四价强弱榜的高精度过滤），而老版本 SQLite 的
        # 绑定变量上限只有 999：直接拼一个超长 IN 会整条查询失败，榜单静默变空。
        # 按代码分块查询再合并；同一代码只会落在一个块里，顺序语义不变。
        ordered_codes = sorted(wanted)
        for start in range(0, len(ordered_codes), _CODE_QUERY_CHUNK):
            chunk = ordered_codes[start:start + _CODE_QUERY_CHUNK]
            code_marks = ",".join("?" * len(chunk))
            rows.extend(
                dict(row)
                for row in conn.execute(
                    f"SELECT * FROM next_day_forecasts WHERE stock_code IN ({code_marks}) "
                    f"AND target_date IN ({day_marks}) "
                    "ORDER BY stock_code ASC, target_date DESC, predicted_at DESC",
                    [*chunk, *target_days],
                ).fetchall()
            )
    finally:
        conn.close()

    # 同一 (code, target_date) 只认最新写入（SQL 已按 predicted_at 倒序）
    newest: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for row in rows:
        code = _canonical_code(row.get("stock_code"))
        day = str(row.get("target_date") or "")[:10]
        if not code or not day:
            continue
        newest.setdefault(code, {}).setdefault(day, row)

    out: Dict[str, Dict[str, Any]] = {}
    for code, by_day in newest.items():
        grades = {"精准": 0, "标准": 0, "偏离": 0, "错误": 0}
        pending = unavailable = excluded = 0
        ape: List[float] = []
        covered = covered_n = 0
        for day in target_days:
            row = by_day.get(day)
            if row is None:
                continue
            # 无面板档时基准价退回 pred_*，同时把偏离按「预测 vs 实际」重算，
            # 避免老行 dev_close_pct 为空导致有实际值却定不了级。
            _apply_baseline(row, None)
            if str(row.get("unavailable_reason") or "").strip():
                unavailable += 1
                continue
            actual = row.get("actual_close")
            if actual is None or float(actual) <= 0:
                pending += 1
                continue
            if _is_quality_excluded(row):
                excluded += 1
                continue
            grade = grade_row(row).get("grade")
            if grade in grades:
                grades[grade] += 1
            pred = _baseline_price(row, "close")
            if pred is None:
                continue
            ape.append(abs(float(pred) - float(actual)) / float(actual) * 100.0)
            low, high = row.get("range_low"), row.get("range_high")
            if low is not None and high is not None:
                covered_n += 1
                covered += int(float(low) <= float(actual) <= float(high))
        out[code] = {
            "periods": len(target_days),
            "target_dates": target_days,
            "verified": len(ape),
            "pending": pending,
            "unavailable": unavailable,
            "excluded_quality": excluded,
            "grades": grades,
            "mape_close_pct": round(sum(ape) / len(ape), 3) if ape else None,
            "hit_1pct": round(sum(1 for x in ape if x <= 1.0) / len(ape) * 100.0, 2) if ape else None,
            "range_coverage_pct": round(covered / covered_n * 100.0, 2) if covered_n else None,
        }
    return out


# CSV 导出列（顺序固定，便于本地表格/脚本直接消费）
_CSV_COLUMNS = [
    "stock_code", "stock_name", "as_of_date", "target_date", "market",
    "display_open", "display_high", "display_low", "display_close", "display_source",
    "base_open", "base_high", "base_low", "base_close", "base_source",
    "anchor_close", "pred_open", "pred_high", "pred_low", "pred_close",
    "raw_open", "raw_high", "raw_low", "raw_close",
    "model_raw_open", "model_raw_high", "model_raw_low", "model_raw_close",
    "model_raw_physical_invalid", "model_raw_limit_clipped",
    "model_raw_gap_pct", "model_raw_amplitude_pct", "model_raw_first_bar_dispersion_pct",
    "consensus_score", "path_calibration_factor", "regime",
    "shrink_k", "confidence",
    "prob_up", "prob_raw", "prob_source", "prob_sigma_pct",
    "prob_market_prior",
    "sample_high", "sample_low", "sample_band_n",
    "band_mode", "band_width_pre_pct",
    "range_low", "range_high", "range_risk",
    "actual_open", "actual_high", "actual_low", "actual_close",
    "dev_open_pct", "dev_high_pct", "dev_low_pct", "dev_close_pct", "dev_close_abs",
    "grade", "max_dev_field", "predicted_at", "verified_at", "validation_status",
    # 除权/行情错位的行不参与精度统计（见 _is_quality_excluded），导出时带出原因，
    # 便于离线核对「为什么这行被剔除」而不是让人怀疑数据丢失。
    "actual_quality_reason",
]


def render_csv(*, days: Optional[int] = None, code: Optional[str] = None) -> str:
    """把留存台账渲染成 CSV 文本（utf-8-sig BOM 由调用方决定是否加）。

    覆盖窗口内**全部**行（``_iter_ledger_rows``），不再受 ``list_recent`` 的 5000 条上限
    截断——单日全市场写入 5,576 行时，最新一批就会把上限占满，导出会悄悄丢历史行。
    """
    import csv
    import io

    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=_CSV_COLUMNS, extrasaction="ignore")
    w.writeheader()
    for r in _iter_ledger_rows(code=code, days=days):
        w.writerow({**r, "grade": r.get("grade")})
    return buf.getvalue()


def export_csv(*, path: Optional[str] = None, days: Optional[int] = None,
               code: Optional[str] = None) -> Dict[str, Any]:
    """把留存台账导出为 CSV 文件（含 BOM，Excel 可直接打开）。返回 ``{"path", "rows"}``。"""
    if path is None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path = str(_ledger_path().parent / f"kronos_next_day_ledger_{stamp}.csv")
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    rows = sum(1 for _ in _iter_ledger_rows(code=code, days=days))
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        f.write(render_csv(days=days, code=code))
    return {"path": path, "rows": rows}


# ─────────────────────────────────────────────────────────────────────────────
# 收盘后自动回测
# ─────────────────────────────────────────────────────────────────────────────
def _meta_get(key: str) -> Optional[str]:
    conn = _connect()
    try:
        row = conn.execute("SELECT value FROM ledger_meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None
    finally:
        conn.close()


def _meta_set(key: str, value: str) -> None:
    conn = _connect()
    try:
        conn.execute(
            "INSERT INTO ledger_meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        conn.commit()
    finally:
        conn.close()


def is_backtest_enabled() -> bool:
    """是否启用收盘后自动回测（`KRONOS_NEXT_DAY_BACKTEST_ENABLED=0` 可关闭）。"""
    raw = str(os.getenv("KRONOS_NEXT_DAY_BACKTEST_ENABLED", "1")).strip().lower()
    return raw not in ("0", "false", "no", "off")


def is_write_disabled() -> bool:
    """诊断模式：`KRONOS_NEXT_DAY_LEDGER_DISABLE_WRITE=1` 时不写台账。

    用于复现类排查 —— 例如 monkeypatch 历史数据后重跑 ``forecast_klines``，
    这类运行会产生线上不可能出现的记录（如 ``as_of_date`` 是上一交易日），
    一旦入库就会按"真实预测"参与回测与定级统计。
    """
    raw = str(os.getenv("KRONOS_NEXT_DAY_LEDGER_DISABLE_WRITE", "")).strip().lower()
    return raw in ("1", "true", "yes", "on")


def _window_gate(now: datetime, *, start_minute: int, done_key: str, ok_reason: str) -> tuple:
    """统一调度闸门：交易日 + 已过窗口起点 + 当日未跑过。

    收盘后回测与全盘留存共用同一套判定，避免两处闸门漂移（改一处漏一处）。
    """
    if now.hour * 60 + now.minute < start_minute:
        return False, "before_window"
    try:
        from src.core.trading_calendar import is_market_open

        if not is_market_open("cn", now.date()):
            return False, "non_trading_day"
    except Exception:  # noqa: BLE001 - 日历不可用时不阻断（任务本身幂等）
        pass
    if _meta_get(done_key) == now.date().isoformat():
        return False, "already_done"
    return True, ok_reason


def should_run_now(now: Optional[datetime] = None) -> tuple:
    """是否需要执行收盘后回测：(bool, 原因)。交易日 + 已过窗口起点 + 当日未跑过。"""
    now = now or datetime.now(ZoneInfo("Asia/Shanghai"))
    return _window_gate(
        now, start_minute=_BACKTEST_START_MINUTE,
        done_key="last_backtest_date", ok_reason="in_window",
    )


def latest_closed_session() -> Optional[str]:
    """最近一个已收盘交易日（YYYY-MM-DD）；日历不可用时返回 None。"""
    try:
        from src.core.trading_calendar import get_effective_trading_date

        return str(get_effective_trading_date("cn"))[:10]
    except Exception as exc:  # noqa: BLE001 - 日历不可用则不阻断回测
        logger.debug("[NDL] 取最近已收盘交易日失败: %s", exc)
        return None


def warehouse_bar_count(day: Optional[str]) -> Optional[int]:
    """仓库里某交易日的日线行数；仓库不可读 / 未给日期时返回 None（按「未知」处理，不拦截）。"""
    if not day:
        return None
    path = _warehouse_path()
    if not path.is_file():
        return None
    try:

        con = open_duckdb_readonly(str(path))
        try:
            row = con.execute(
                "SELECT count(*) FROM daily_bars WHERE CAST(trade_date AS VARCHAR) = ?", [str(day)]
            ).fetchone()
            return int(row[0]) if row else 0
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001 - 仓库被写锁占用等，按「未知」处理
        logger.debug("[NDL] 统计仓库 bar 数失败 %s: %s", day, exc)
        return None


def run_daily_backtest(
    *, export: bool = True, min_bar_coverage: Optional[int] = None
) -> Dict[str, Any]:
    """收盘后回测：回填实际值/偏离 → 汇总精度与定级 → （可选）导出当天 CSV 快照。

    幂等：``verify_pending`` 只填一次；重复执行不会改写已核对的历史。

    前置检查（2026-10-14 新增）
        先看仓库里「最近一个已收盘交易日」的日线是否已刷新（行数 ≥ ``_BACKTEST_MIN_BARS``）。
        未刷新时**整轮延后**并返回 ``{"deferred": True, ...}``：此时回填只能逐只走行情快照，
        既慢又会反复打行情源；延后不写 ``last_backtest_date``，调度线程下一轮（默认 5 分钟）
        会重新检查，仓库刷新后自然补上。
    """
    threshold = _BACKTEST_MIN_BARS if min_bar_coverage is None else int(min_bar_coverage)
    session_day = latest_closed_session()
    bar_count = warehouse_bar_count(session_day)
    if session_day and bar_count is not None and bar_count < threshold:
        logger.info(
            "[NDL] 回测延后：仓库 %s 仅 %d 行日线（阈值 %d），等待盘后增量刷新",
            session_day, bar_count, threshold,
        )
        return {
            "deferred": True,
            "reason": "warehouse_not_refreshed",
            "session_date": session_day,
            "bar_count": bar_count,
            "threshold": threshold,
        }

    filled = verify_pending()
    summary = stats()
    # 回填后立刻按偏离定级刷新每条留存的校验状态（含参数建议），让口径与 stats 同源。
    validation = validate_ledger(with_precision=False)
    out: Dict[str, Any] = {"filled": filled, "stats": summary, "validation": validation}
    if export:
        try:
            today = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
            out["export"] = export_csv(
                path=str(_ledger_path().parent / "kronos_next_day_csv" / f"next_day_ledger_{today}.csv")
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[NDL] CSV 快照导出失败: %s", exc)
    _meta_set("last_backtest_date", datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat())
    logger.info(
        "[NDL] 收盘后回测完成：回填 %d 条，已核对 %d 条，定级 %s",
        filled, summary.get("verified", 0), summary.get("grades"),
    )
    return out


# ── 全盘留存（每夜把全市场跑一遍写进台账）───────────────────────────────────
#
# 为什么单独一条链路：Tier 1 Kronos 单只实测 ~37 秒，5300 只 ≈ 55 小时/轮，
# 物理上跑不完一天一轮；Tier 2（自有引擎 engine-v3）实测 ~0.73 秒/只 → 全盘约 1 小时，
# 可以每夜跑。全盘留存只为「预测 vs 实际」的历史回测服务，所以行里标注 engine_tier，
# 回测时可以按来源分别统计，不和 Kronos 的留存混在一起算偏离。
_MARKET_RETENTION_START_MINUTE = int(
    os.getenv("KRONOS_NEXT_DAY_MARKET_RETENTION_MINUTE", "1150") or 1150  # 19:10
)
_MARKET_RETENTION_INTERVAL_SECONDS = int(
    os.getenv("KRONOS_NEXT_DAY_MARKET_RETENTION_INTERVAL_SECONDS", "300") or 300
)


def is_market_retention_enabled() -> bool:
    """全盘每夜留存开关（默认关闭；跑一轮约 1 小时，由运营显式开启）。"""
    return str(os.getenv("KRONOS_NEXT_DAY_MARKET_RETENTION_ENABLED", "")).strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _market_codes(*, limit: int = 0, min_amount_yi: float = 0.0) -> List[str]:
    """取最近一个交易日全市场代码（可按成交额门槛 / 条数收窄），按成交额降序。"""
    path = _warehouse_path()
    if not path.is_file():
        return []
    try:

        con = open_duckdb_readonly(str(path))
        try:
            latest = con.execute("SELECT max(trade_date) FROM daily_bars").fetchone()[0]
            if latest is None:
                return []
            rows = con.execute(
                "SELECT code, sum(amount) AS amt FROM daily_bars WHERE trade_date = ? GROUP BY code",
                [latest],
            ).fetchall()
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001 - 仓库不可用时不误写
        logger.warning("[NDL] 全盘留存取代码列表失败: %s", exc)
        return []

    items = [(str(code), float(amount or 0.0)) for code, amount in rows]
    if min_amount_yi > 0:
        items = [item for item in items if item[1] >= float(min_amount_yi) * 1e8]
    items.sort(key=lambda item: item[1], reverse=True)
    codes = [code for code, _ in items]
    return codes[: int(limit)] if limit and limit > 0 else codes


def run_market_retention(
    *,
    limit: int = 0,
    min_amount_yi: float = 0.0,
    progress_every: int = 200,
    now: Any = None,
) -> Dict[str, Any]:
    """按系统设置的单一口径跑一遍全市场并写入台账；可重入，已存在的目标日自动跳过。

    2026-10-30 变更：本路径此前**跳过** ``_finalize_display_prices`` 的分档加宽，
    导致全市场行 ``band_mode`` 全空、带宽比仅 1.06x。现在写入前统一调
    :func:`_apply_band_calibration`（与面板档同一张 ``_BAND_K_TABLES``），
    因此本路径写入的行也会带 ``band_mode`` / ``band_width_pre_pct``，可正常参与离线复核。
    """
    codes = _market_codes(limit=limit, min_amount_yi=min_amount_yi)
    if not codes:
        return {"success": False, "message": "仓库不可用或没有可用代码", "total": 0}

    from src.services.kronos.forecast_mode import (
        MODE_ENGINE,
        MODE_KRONOS,
        MODE_RANDOM,
        get_forecast_mode,
    )

    mode = get_forecast_mode()
    if mode == MODE_KRONOS:
        # 全盘留存要逐只跑完整模型（约 37s/只），Kronos 口径下全市场需数十小时，
        # 不能作为夜间任务执行；按单选口径也不允许偷换成引擎，因此明确跳过并告警。
        logger.warning(
            "[NDL] 全盘留存跳过：当前口径为 Kronos，逐只全市场推理成本过高；"
            "如需全盘留存请在系统设置切换到 engine 或 random。"
        )
        return {
            "success": False,
            "skipped": True,
            "reason": "kronos_mode_full_market_retention_unsupported",
            "message": "Kronos 口径不支持全市场夜间留存，请切换到 engine 或 random。",
            "total": 0,
        }
    if mode == MODE_RANDOM:
        from src.services.kronos.deterministic import fallback_forecast as _forecast
    else:
        from src.services.kronos.deterministic import deterministic_forecast as _forecast

    conn = _connect()
    try:
        done = {
            (str(code).strip().upper(), str(target)[:10])
            for code, target in conn.execute("SELECT stock_code, target_date FROM next_day_forecasts")
        }
    finally:
        conn.close()

    started = datetime.now(ZoneInfo("Asia/Shanghai"))
    written = skipped = failed = skipped_unfinished = 0
    target_date = ""
    for index, code in enumerate(codes, start=1):
        try:
            result = _forecast(code)
        except Exception as exc:  # noqa: BLE001 - 单只失败不影响全盘
            failed += 1
            logger.debug("[NDL] 全盘留存单只失败 %s: %s", code, exc)
            continue
        if not result.get("success"):
            failed += 1
            continue
        target = str(result.get("next_trading_date") or "")[:10]
        target_date = target or target_date
        market = result.get("market") or _market_of(code)
        if _anchor_is_unfinished(str(result.get("as_of_date") or ""), market):
            # 锚点是今天且尚未收盘：盘中快照不留存（与预测主链路同一守卫）
            skipped_unfinished += 1
            continue
        if not target or (str(code).strip().upper(), target) in done:
            skipped += 1
            continue
        summary = result.get("summary") or {}
        # 引擎档补「区间分档加宽」：本路径不走面板档的 _finalize_display_prices，
        # 不补就等于 v3 校准只标定不生效（线上 6 万余行 band_mode 全空的成因）。
        # 这些标定只属于 engine 口径，Kronos / 随机口径不得套用。
        if mode == MODE_ENGINE:
            anchor_close = _round(summary.get("last_close")) or 0.0
            summary = _apply_band_calibration(
                summary,
                code=code,
                anchor_close=anchor_close,
                name=result.get("stock_name"),
                as_of=target,
            )
            # 引擎档补「收盘口径」：同一路径此前也绕过 KRONOS_NEXT_DAY_CLOSE_MODE，
            # 模型收盘 MAPE 2.711% 输给昨收基线 2.649%（VER-1）。
            summary = _apply_close_mode(summary, code=code, anchor_close=anchor_close)
            # 引擎档补「高低振幅地板」：同路径此前也绕过 HIGH/LOW_FLOOR_PCT。
            # 必须排在加宽与收盘口径之后——地板是最终包络下沿，先夹会被加宽结果覆盖。
            summary = _apply_high_low_floor(
                summary,
                code=code,
                anchor_close=anchor_close,
                name=result.get("stock_name"),
                as_of=target,
            )
        if record_forecast(
            stock_code=code,
            stock_name=result.get("stock_name"),
            as_of_date=result.get("as_of_date"),
            target_date=target,
            summary=summary,
            market=market,
            engine_tier=(
                "random"
                if mode == MODE_RANDOM
                else str(result.get("engine_tier") or result.get("model_type") or mode)
            ),
            # 写入来源审计：全盘留存先于 20:30 全量执行时，台账首写者会是本路径；
            # 落 source_path 后可直接区分「market-retention」与「fourprice-all」的行，
            # 避免展示值（全量产物）与台账值不同源却无从追溯。
            source_path="market-retention",
            now=now,
        ):
            written += 1
            done.add((str(code).strip().upper(), target))
        else:
            skipped += 1
        if progress_every > 0 and index % progress_every == 0:
            logger.info(
                "[NDL] 全盘留存进度 %d/%d：写入 %d、跳过 %d、失败 %d",
                index, len(codes), written, skipped, failed,
            )

    elapsed = (datetime.now(ZoneInfo("Asia/Shanghai")) - started).total_seconds()
    out = {
        "success": True,
        "total": len(codes),
        "written": written,
        "skipped": skipped,
        "skipped_unfinished_anchor": skipped_unfinished,
        "failed": failed,
        "target_date": target_date,
        "engine_tier": mode,
        "elapsed_seconds": round(elapsed, 1),
    }
    logger.info(
        "[NDL] 全盘留存完成：%d 只，写入 %d、跳过 %d（其中锚点未收盘 %d）、失败 %d，目标日 %s，耗时 %.0f 秒",
        len(codes), written, skipped, skipped_unfinished, failed, target_date or "-", elapsed,
    )
    return out


def _market_of(code: str) -> str:
    try:
        from src.core.trading_calendar import get_market_for_stock

        return get_market_for_stock(code) or "cn"
    except Exception:  # noqa: BLE001
        return "cn"


def _anchor_is_unfinished(anchor_day: str, market: str = "cn") -> bool:
    """锚点是「今天」且今天还没收盘 → 盘中快照，不留存。

    与预测主链路共用同一口径（``_anchor_is_unfinished_today``）：手动在盘中跑全盘时，
    数据源往往会带出「今天」这根未收盘的 bar，若照写，偏离会被锚点误差污染，
    还会按「同标的同目标日保留首条」把收盘后的正式行挤掉。
    """
    if not anchor_day:
        return False
    try:
        anchor = date.fromisoformat(str(anchor_day)[:10])
    except Exception:  # noqa: BLE001
        return False
    try:
        from src.core.trading_calendar import get_market_now, infer_market_phase
        from src.services.kronos.service import _anchor_is_unfinished_today

        now = get_market_now(market or "cn")
        phase = infer_market_phase(market or "cn", now)
    except Exception:  # noqa: BLE001 - 没有日历就按当地时间兜底
        from src.services.kronos.service import _anchor_is_unfinished_today

        now, phase = datetime.now(), None
    return _anchor_is_unfinished_today(anchor, now, market or "cn", phase)


def should_run_market_retention_now() -> tuple[bool, str]:
    """是否该跑全盘留存：交易日、过了 19:10、且今天还没跑过。"""
    return _window_gate(
        datetime.now(ZoneInfo("Asia/Shanghai")),
        start_minute=_MARKET_RETENTION_START_MINUTE,
        done_key="last_market_retention_date", ok_reason="ok",
    )


def start_market_retention_scheduler() -> "threading.Thread":
    """启动后台守护线程：交易日 19:10 起跑一次全盘留存。"""

    def _mark_done() -> None:
        _meta_set(
            "last_market_retention_date",
            datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat(),
        )

    return _start_scheduler(
        name="next-day-market-retention",
        start_message="[NDL] 全盘留存调度线程已启动（交易日 %02d:%02d 起）" % (
            _MARKET_RETENTION_START_MINUTE // 60, _MARKET_RETENTION_START_MINUTE % 60,
        ),
        should_run=should_run_market_retention_now,
        task=run_market_retention,
        interval_seconds=_MARKET_RETENTION_INTERVAL_SECONDS,
        on_success=_mark_done,
    )


def _lower_scheduler_priority() -> None:
    """把当前（后台调度）线程降到最低优先级，让 API/网关始终优先拿到 CPU。

    2026-10-14 线上 504：全市场留存与回测在 API 进程内全速跑，2 核机器被吃满，
    连健康接口都排队。nice=19 后这两个后台任务只在有空闲算力时推进。
    """
    try:
        os.setpriority(os.PRIO_PROCESS, 0, 19)
    except (AttributeError, OSError, ValueError):
        pass


def _start_scheduler(
    *,
    name: str,
    start_message: str,
    should_run,
    task,
    interval_seconds: int,
    on_success=None,
) -> "threading.Thread":
    """后台守护线程：按闸门检查 → 降优先级跑任务 → 固定间隔重试。

    收盘后回测与全盘留存的循环骨架完全一致，这里只留一份，避免新增调度任务时复制粘贴。
    """
    interval = int(interval_seconds)

    def _loop() -> None:
        logger.info(start_message)
        while True:
            try:
                ok, reason = should_run()
                if ok:
                    _lower_scheduler_priority()
                    task()
                    if on_success is not None:
                        on_success()
                elif reason not in ("before_window", "already_done"):
                    logger.debug("[NDL] %s 本轮跳过，原因=%s", name, reason)
            except Exception:  # noqa: BLE001 - 调度循环永不退出
                logger.exception("[NDL] %s 调度异常", name)
            time.sleep(interval)

    thread = threading.Thread(target=_loop, daemon=True, name=name)
    thread.start()
    return thread


def start_backtest_scheduler(interval_seconds: Optional[int] = None) -> "threading.Thread":
    """启动后台守护线程：收盘后窗口内每 5 分钟检查一次，每个交易日跑一次回测。"""
    return _start_scheduler(
        name="next-day-backtest-scheduler",
        start_message="[NDL] 收盘后回测调度线程已启动（窗口起点 %02d:%02d，交易日）" % (
            _BACKTEST_START_MINUTE // 60, _BACKTEST_START_MINUTE % 60,
        ),
        should_run=should_run_now,
        task=run_daily_backtest,
        interval_seconds=int(interval_seconds or _BACKTEST_INTERVAL_SECONDS),
    )


def _main() -> int:
    ap = argparse.ArgumentParser(description="下一交易日预测历史留存台账")
    ap.add_argument("cmd", choices=["verify", "repair", "prune", "list", "stats", "export", "backtest", "market", "validate"])
    ap.add_argument("--code", default="")
    ap.add_argument("--days", type=int, default=None)
    ap.add_argument("--limit", type=int, default=0,
                    help="0=默认（list 缺省 200 条；verify 只作页大小、缺省 500，扫描不设上限）")
    ap.add_argument("--out", default="", help="export 的输出路径（缺省自动命名）")
    ap.add_argument("--target-date", default="", help="repair：只修该目标日（缺省修窗口内全部）")
    ap.add_argument("--tolerance-pct", type=float, default=None,
                    help=f"repair：与仓库日线的容差（缺省 {_REPAIR_TOLERANCE_PCT}%%）")
    ap.add_argument("--dry-run", action="store_true", help="repair：只统计不写库")
    ap.add_argument("--min-amount-yi", type=float, default=0.0,
                    help="market：只留存当日成交额不低于该值（亿元）的标的，0=全盘")
    args = ap.parse_args()

    if args.cmd == "verify":
        # verify_pending 现在会**按页扫完**所有待核对行（最老优先）；--limit 只决定页大小，
        # 0（未传）时用默认页。手工补跑不再只扫最近若干条。
        print(f"回填 {verify_pending(limit=args.limit or 500)} 条")
    elif args.cmd == "repair":
        print(json.dumps(
            repair_verified(
                days=args.days,
                target_date=args.target_date or None,
                tolerance_pct=args.tolerance_pct,
                dry_run=args.dry_run,
            ),
            ensure_ascii=False,
            indent=2,
        ))
    elif args.cmd == "prune":
        print(f"清理 {prune(keep_days=args.days)} 条")
    elif args.cmd == "export":
        info = export_csv(path=args.out or None, days=args.days, code=args.code or None)
        print(f"已导出 {info['rows']} 行 -> {info['path']}")
    elif args.cmd == "backtest":
        print(json.dumps(run_daily_backtest(export=False), ensure_ascii=False, indent=2))
    elif args.cmd == "validate":
        # 全量批量偏离校验：重算并回写 validation_status，同时给出四价收缩系数建议值
        print(json.dumps(
            validate_ledger(days=args.days, code=args.code or None),
            ensure_ascii=False,
            indent=2,
        ))
    elif args.cmd == "market":
        # 全盘留存（Tier 2 引擎）：默认全市场，--limit 截断、--min-amount-yi 过滤。
        print(json.dumps(
            run_market_retention(limit=args.limit, min_amount_yi=args.min_amount_yi),
            ensure_ascii=False,
            indent=2,
        ))
    elif args.cmd == "list":
        for r in list_recent(code=args.code or None, days=args.days, limit=args.limit or 200):
            print(json.dumps(r, ensure_ascii=False))
    else:
        print(json.dumps(stats(days=args.days), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
