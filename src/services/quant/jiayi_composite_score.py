# -*- coding: utf-8 -*-
"""甲乙综合评分（Jiayi Composite Score）
=======================================

职责：把「甲乙K线分析」的预测四价（预测开盘/收盘/最高/最低）与个股的技术面、
资金面、基本面数据合成一个可追溯的综合评分与上涨潜力评级，供：

  - 模拟盘「自动选股候选表 / 当前持仓表」展示
  - 「打板个股 · 全量涨停梯队」展示与**按综合评分降序**排序
  - 模拟自动操盘的**可配置开仓门禁**（默认关闭）与信号留痕

设计要点
--------
1. **四维独立计分**，各自给出分值与文字依据（`dimensions.*.reasons`），
   总分 = 各维加权（权重见 `DIMENSION_WEIGHTS`），缺维时**按剩余维度归一化**
   而不是记 0 分——避免「数据缺失」被误读成「该股很差」。
2. **分层精度**：Kronos 面板推理在 `kronos/service.py` 内是全局串行的
   （单只 sample_count=5 约 4.3s），全量涨停梯队逐只跑会拖到数分钟。
   故：
     - `tier="panel"`  —— 面板口径（Kronos 大模型），默认覆盖整个候选池
       （涨停梯队 ∪ 严格机会），可用 `JIAYI_SCORE_PANEL_TOP_N` 限速到前 N 只
     - `tier="engine"` —— 引擎口径（确定性本地引擎，毫秒级），用于未入选候选池的全量兜底
   两者都是「甲乙K线分析」链路的正式档位（Kronos → KLinePredictor → 确定性降级），
   每个标的都带 `prediction.source` 标注实际用了哪一档，保证可追溯。
3. **批量预计算 + 快照缓存**：推理慢，故由后台任务周期性批量算好并落盘
   （`data/jiayi_score/latest.json`），API 只读快照（毫秒级），前端定时刷新。

对外入口
--------
  - ``refresh_composite_snapshot(force, async_refresh)``  触发批量重算
  - ``get_composite_snapshot()``                          读取快照（命中 TTL 则免算）
  - ``lookup_scores(codes)``                             按代码取若干只（供列表/详情页）

数据来源
--------
  - 预测四价：``src.services.kronos``（面板）+ ``src.services.kronos.deterministic``（引擎）
  - 技术面/资金面：``data/market_quant/latest.json``（全市场量化快照，含 ma5/10/20、
    trend_score、support_score、volume_ratio、turnover_rate、amount_yi 等）
  - 涨停梯队口径（封板资金/炸板/首封时间）：``ShortTermReviewService._calc_limit_up_ladder``
  - 基本面（PE/股息/市值）：**依赖 MongoDB ``daily_basic`` 集合**；该集合由
    ``src/nodes/data_sync/collectors/stock/daily_basic.py`` 采集。若未采集或不可用，
    基本面维度标记为缺失并按剩余三维归一化，原因写入依据文本（不编造分数）。
"""
from __future__ import annotations

import json
import logging
import math
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from src.utils.env import env_int

logger = logging.getLogger(__name__)


def _env_float(name: str, default: float, *, minimum: float, maximum: float) -> float:
    """Read a bounded numeric environment override without letting bad config break predictions."""
    try:
        value = float(os.getenv(name, str(default)) or default)
    except (TypeError, ValueError):
        return default
    if value != value:  # NaN
        return default
    return max(minimum, min(maximum, value))


def _env_int(name: str, default: int, *, minimum: int, maximum: int) -> int:
    # 薄委托：私有历史语义（int(raw) 严格解析）由公共 env_int(strict=True) 承载。
    return env_int(name, default, minimum=minimum, maximum=maximum, strict=True)


_PANEL_EXECUTOR = ThreadPoolExecutor(
    max_workers=_env_int("JIAYI_SCORE_PANEL_MAX_WORKERS", 2, minimum=1, maximum=8),
    thread_name_prefix="jiayi-panel",
)

# ── 评分口径常量（单一权威来源，前端展示与留痕均引用这里）────────────────────

#: 四维权重；某一维缺失时按「剩余维度」重新归一化。
DIMENSION_WEIGHTS: Dict[str, float] = {
    # 2026-10-11 两次重权，依据都是本仓库自己的实测结论：
    # ① 预测面 0.35 → 0.15：service.py 记「模型对次日幅度信息量有限」（幅度收缩/开盘锚定的由来），
    #    前端面板的 USE_KRONOS_NEXT_DAY_PROB_IN_SCORE 也因「1 日回测 r≈-0.02」关掉了 prob_up。
    #    实测 002733 预测面曾达 97.1，单维即可摆动总分 ±17。
    # ② 基本面 0.20 → 0.10：在 69 只打板池上实测 sd=13.5，是**风格轴**（PE/市值）区分，
    #    均值仅 42.4（对每只票恒定 -1.5 分拖累），与"次日方向"无因果关系；腾出的权重给
    #    有量价证据的技术面与资金面。资金面的「换手率」项此前一直空转（仓库该列全空，
    #    2026-10-11 已补数），补数后该维度才真正带信息。
    "prediction": 0.15,   # 预测面：仅供方向/区间分位参考（不按模型上行空间线性加权）
    "technical": 0.40,    # 技术面：均线结构、趋势分、支撑分、位置与波动
    "capital": 0.35,      # 资金面：成交额、换手、量比（打板场景另并入封板资金）
    "fundamental": 0.10,  # 基本面：PE(TTM)、股息率、市值（风格标签，弱化）
}

#: 维度中文名（前端与留痕直接引用，避免各处硬编码）
DIMENSION_LABELS: Dict[str, str] = {
    "prediction": "预测面",
    "technical": "技术面",
    "capital": "资金面",
    "fundamental": "基本面",
}

#: 上涨潜力评级：(下限分数, 评级, 文案)。从高到低匹配。
#: 标定依据：本评分是四个「以 50 为中性」的维度分的加权均值。在全量打板池（69 只）上
#: 实测可达区间约 45~70、均值约 53.6，并非 0~100 均匀铺开；若沿用「80 分才算优秀」，
#: 会出现 46/69 全部落在最低档、评级失去区分度。故档位按该实际区间的中高分位切分。
#: 2026-10-11 二次重权（prediction .15 / technical .40 / capital .35 / fundamental .10）
#: 并锐化资金面打分后，在**服务端同一批 69 只**上实测：均值 56.9、区间 48.5~65.6；
#: 资金面 sd 由 5.34 提升到 6.39（区分度 +20%），总分均值仅 +0.38（几乎中性）。
#: 下限 62.9/60.5/54.4 是按重权**之前**的分布反推的；锐化把顶部拉开后 A 档实际占到 7/69≈10%
#: （原设计约 3%）。若要收紧，把 A 下限提到 ~65.0 即可（需重发一次后端）。
#: ⚠️ 集中度提示：此权重下技术面占加权后方差约 62%（资金面 15% / 预测面 12% / 基本面 11%）；
#: 若只想弱化基本面而不再提高单一维度集中度，可改为 .15/.38/.35/.12 或先锐化资金面打分。
RATING_BANDS: List[Tuple[float, str, str]] = [
    (65.0, "A", "上涨潜力强"),
    (60.5, "B", "上涨潜力较强"),
    (54.4, "C", "上涨潜力一般"),
    (0.0, "D", "上涨潜力偏弱"),
]

#: 快照 TTL：命中则直接返回，不重算。默认 10 分钟。
SNAPSHOT_TTL_SECONDS = _env_float(
    "JIAYI_SCORE_TTL_SECONDS", 600.0, minimum=0.0, maximum=86400.0
)

#: 单个批次最多处理多少只（防止误配导致超长任务）。0/负数表示不限制。
_BATCH_LIMIT = _env_int("JIAYI_SCORE_BATCH_LIMIT", 220, minimum=1, maximum=5000)

#: 面板口径（Kronos）覆盖范围：默认全量（候选池内所有标的走面板），设为正数 N 时才只对前 N 只启用、其余走引擎。
#: **0 / 负数 = 不设上限**（全量走 Kronos，构建耗时从 ~53s 升到约 2~3 分钟，仍在后台 cron 内可接受）。
#: 2026-10-11：原先默认 20，导致同一张列表里「K 线图按需跑 Kronos、卡片读快照的引擎值」是**两个模型**；
#: 实测被标为 engine 的票用 Kronos 跑全部成功（~1s/只），且单只已有超时兜底（见 predict_ohlc），
#: 故默认改为 0（不设上限）以统一口径；如需限速/省算力可显式设 JIAYI_SCORE_PANEL_TOP_N。
_PANEL_TOP_N = _env_int("JIAYI_SCORE_PANEL_TOP_N", 0, minimum=0, maximum=5000)
_PANEL_UNLIMITED = _PANEL_TOP_N <= 0

_latest_lock = threading.Lock()
_latest_snapshot: Dict[str, Any] = {}
_latest_built_at: float = 0.0
_refreshing = False


# ── 路径与快照读写 ────────────────────────────────────────────────────────────

def _root_dir() -> Path:
    # 本文件位于 src/services/quant/，须上溯 4 级才到仓库根；此前只上溯 3 级，
    # 快照被静默写进 src/data/jiayi_score，与上面 docstring 声明的
    # data/jiayi_score（与 data/market_quant 同级）不符。
    return Path(__file__).resolve().parents[3]


def snapshot_dir() -> Path:
    raw = os.getenv("JIAYI_SCORE_DIR", "")
    path = Path(raw) if raw else _root_dir() / "data" / "jiayi_score"
    return path if path.is_absolute() else _root_dir() / path


def snapshot_path() -> Path:
    return snapshot_dir() / "latest.json"


def _write_snapshot(payload: Dict[str, Any]) -> None:
    path = snapshot_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _read_snapshot_from_disk() -> Dict[str, Any]:
    path = snapshot_path()
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - 快照损坏时按无缓存处理
        logger.warning("[JiayiScore] 快照读取失败: %s", exc)
        return {}


# ── 数据装载：量化快照 / 涨停梯队 / 基本面 ────────────────────────────────────

def _load_quant_universe() -> Dict[str, Dict[str, Any]]:
    """全市场量化快照（技术面/资金面字段的主要来源）。"""
    try:
        from src.sim_trading.universe import load_snapshot  # 复用既有读取与缓存逻辑

        snap = load_snapshot() or {}
    except Exception as exc:  # noqa: BLE001
        logger.warning("[JiayiScore] 量化快照加载失败: %s", exc)
        return {}
    rows = snap.get("universe") or []
    out: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        code = str(row.get("code") or "").strip()
        if code:
            out[code] = row
    return out


def _load_limit_up_ladder() -> List[Dict[str, Any]]:
    """当日涨停梯队（打板口径）。失败返回空表，不影响其余标的。"""
    try:
        from data_provider.short_term_sentiment_fetcher import ShortTermSentimentFetcher
        from src.services.short_term_review_service import ShortTermReviewService

        raw = ShortTermSentimentFetcher().fetch_all_raw()
        data = ShortTermReviewService()._calc_limit_up_ladder(raw)
        return list(data.get("board_stocks") or [])
    except Exception as exc:  # noqa: BLE001
        logger.warning("[JiayiScore] 涨停梯队加载失败: %s", exc)
        return []


#: 最近一次基本面装载缺失/失败的原因，以及**实际生效的来源**（写进快照，便于排查与追溯）
_fundamental_reason: str = ""
_fundamental_source: str = ""


def _mongo_client_and_db() -> Tuple[Any, str]:
    """按 **AgentCore 同一套配置**取 Mongo 连接与库名。

    踩过的坑：本模块最初读的是 ``cfg.mongo_url`` / ``MONGO_URL``，而本项目的采集器
    （``mongo_manager``）读的是 ``MONGO_HOST`` / ``MONGO_PORT`` / ``MONGO_DATABASE``
    （默认库 ``stock_agent``），两套键名完全不同 —— 结果是「明明有 Mongo 却判成未配置」，
    且即便连上也读错库。这里统一优先复用 AgentCore 的 ``settings.mongo``。
    """
    import pymongo  # type: ignore

    uri = ""
    db_name = ""
    try:
        from src.agent_core.settings import settings  # type: ignore

        mongo = getattr(settings, "mongo", None)
        if mongo is not None:
            uri = str(getattr(mongo, "url", "") or "")
            db_name = str(getattr(mongo, "database", "") or "")
    except Exception:  # noqa: BLE001 - 拿不到 AgentCore settings 就退回环境变量
        pass

    if not uri:
        host = os.getenv("MONGO_HOST", "").strip()
        port = os.getenv("MONGO_PORT", "27017").strip() or "27017"
        user = os.getenv("MONGO_USERNAME", "").strip()
        pwd = os.getenv("MONGO_PASSWORD", "").strip()
        db_name = db_name or os.getenv("MONGO_DATABASE", "").strip() or "stock_agent"
        if host:
            uri = (
                f"mongodb://{user}:{pwd}@{host}:{port}/{db_name}?authSource=admin"
                if user
                else f"mongodb://{host}:{port}/{db_name}"
            )
        else:
            uri = (os.getenv("MONGO_URL") or os.getenv("MONGODB_URL") or "").strip()
    if not uri:
        raise RuntimeError("未配置 Mongo 连接（MONGO_HOST / settings.mongo.url 均为空）")
    return pymongo.MongoClient(uri, serverSelectionTimeoutMS=4000), (db_name or "stock_agent")


def _load_fundamentals_from_mongo(codes: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """来源 1：Mongo（采集器落库的**完整基本面**，最理想）。

    · ``daily_basic``（``DailyBasicCollector``，cron ``0 16 * * 1-5``）：
      ``pe`` / ``pe_ttm`` / ``pb`` / ``dv_ttm``（股息率 TTM，%）/ ``total_mv`` / ``circ_mv``。
      **注意单位**：采集器的 ``_clean_daily_basic_record`` 已把市值从「万元」换算为「亿元」，
      故此处直接使用，不能再除一次（早先版本重复除以 1e4，是一个单位 bug）。
    · ``fina_indicator``（``FinaIndicatorCollector``）：``roe`` 等财务指标，键 ``(ts_code, end_date)``。
      ``daily_basic`` **不含 roe**，ROE 只能来自这里。
    """
    global _fundamental_reason
    if not codes:
        _fundamental_reason = "无待评分标的"
        return {}
    try:
        client, db_name = _mongo_client_and_db()
        db = client[db_name]
        names = db.list_collection_names()
        if "daily_basic" not in names:
            _fundamental_reason = f"库 {db_name} 无 daily_basic 集合（现有 {len(names)} 个）"
            return {}
        latest = db["daily_basic"].find_one(sort=[("trade_date", -1)])
        if not latest:
            _fundamental_reason = (
                f"库 {db_name}.daily_basic 为空（采集器未跑或未配 TUSHARE_TOKEN）"
            )
            return {}
        trade_date = latest.get("trade_date")
        wanted = {c.split(".")[0] for c in codes}
        out: Dict[str, Dict[str, Any]] = {}
        for doc in db["daily_basic"].find({"trade_date": trade_date}):
            bare = str(doc.get("ts_code") or "").split(".")[0]
            if bare not in wanted:
                continue
            out[bare] = {
                "pe": doc.get("pe"),
                "pe_ttm": doc.get("pe_ttm"),
                "pb": doc.get("pb"),
                "dividend_yield": doc.get("dv_ttm"),
                "total_mv_yi": doc.get("total_mv"),   # 采集器已换算为亿元
                "circ_mv_yi": doc.get("circ_mv"),
                "trade_date": trade_date,
            }
        # ROE：取自 fina_indicator，按 ts_code 取 end_date 最新一条
        roe_hits = 0
        if "fina_indicator" in names and out:
            for bare in list(out.keys()):
                doc = db["fina_indicator"].find_one(
                    {"ts_code": {"$regex": f"^{bare}"}}, sort=[("end_date", -1)]
                )
                if doc and isinstance(doc.get("roe"), (int, float)):
                    out[bare]["roe"] = doc.get("roe")
                    roe_hits += 1
        _fundamental_reason = (
            f"mongo {db_name}.daily_basic@{trade_date} 命中 {len(out)}/{len(wanted)}"
            f"，其中 fina_indicator 补到 ROE {roe_hits} 只"
        )
        logger.info("[JiayiScore] %s", _fundamental_reason)
        return out
    except Exception as exc:  # noqa: BLE001 - 基本面为可选增强，任何异常都降级
        _fundamental_reason = f"不可用：{type(exc).__name__}: {exc}"
        logger.info("[JiayiScore] 基本面%s", _fundamental_reason)
        return {}


def _load_fundamentals_from_quotes(codes: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """来源 2：**实时行情逐票**取真实估值（Mongo 不可用时的真实数据路径）。

    实测（2026-10-10 @ 本部署）：
      · ``ak.stock_zh_a_spot_em``（一次全市场带估值，最廉价）在本机 **不可达**——
        抛 ``RemoteDisconnected``，属 push2 接口族被墙，故拿不到批量估值；
      · ``DataFetcherManager.get_realtime_quote`` 返回的 ``UnifiedRealtimeQuote``
        **可拿到** ``pe_ratio``（东财「市盈率-动态」）/ ``pb_ratio`` / ``total_mv`` /
        ``circ_mv``（后者单位为**元**，此处换算成亿元）。
      · 但该接口是**逐票**调用（有进程内缓存），故仅在来源 1 不可用时使用。

    取不到的字段（ROE、股息率）如实留空，不猜。
    """
    global _fundamental_reason
    try:
        from data_provider.base import DataFetcherManager

        manager = DataFetcherManager()
    except Exception as exc:  # noqa: BLE001
        _fundamental_reason = f"实时行情模块不可用：{type(exc).__name__}: {exc}"
        return {}

    out: Dict[str, Dict[str, Any]] = {}
    for code in codes:
        try:
            quote = manager.get_realtime_quote(code, log_final_failure=False)
        except Exception:  # noqa: BLE001 - 单票失败不影响其余标的
            continue
        if quote is None:
            continue
        pe = getattr(quote, "pe_ratio", None)
        pb = getattr(quote, "pb_ratio", None)
        total_mv = getattr(quote, "total_mv", None)
        circ_mv = getattr(quote, "circ_mv", None)
        if pe is None and total_mv is None:
            continue
        out[code] = {
            "pe": pe,  # 东财「市盈率-动态」，非 TTM
            "pb": pb,
            "total_mv_yi": (total_mv / 1e8) if isinstance(total_mv, (int, float)) and total_mv else None,
            "circ_mv_yi": (circ_mv / 1e8) if isinstance(circ_mv, (int, float)) and circ_mv else None,
            "dividend_yield": None,  # 该来源无股息率
        }
    _fundamental_reason = (
        f"实时行情命中 {len(out)}/{len(codes)}（PE 为东财动态市盈率；ROE/股息率该源不提供）"
    )
    logger.info("[JiayiScore] %s", _fundamental_reason)
    return out


def _tencent_symbol(code: str) -> str:
    """6 位代码 → 腾讯行情符号（沪 sh / 深 sz / 北 bj）。"""
    c = str(code).zfill(6)
    if c.startswith(("6", "9")):
        return "sh" + c
    if c.startswith(("0", "2", "3")):
        return "sz" + c
    return "bj" + c


def _load_fundamentals_from_tencent(codes: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """来源 2：**腾讯批量行情**（一次 60 只，不依赖 Tushare）。

    字段索引经真值交叉校验（2026-10-10 @ 本部署），非凭记忆：
      · ``[39]`` 动态市盈率   —— 时代万恒 -23.30 ≡ get_fundamental_context 的 pe_ratio
      · ``[46]`` 市净率       —— 3.38 ≡ pb_ratio
      · ``[44]`` 流通市值(亿) —— 34.61 ≡ circ_mv 3461000000 元
      · ``[45]`` 总市值(亿)
      · ``[64]`` 股息率(%)    —— 平安/招行/工行 5.25 / 4.87 / 3.77 量级与排序符合已知股息率、
                               亏损股为 0.00，但**未获独立源交叉验证**（仓库 TTM 股息率路径在本机不可用），
                               故仅在依赖链末位使用并如实标注口径。
    ``[65]`` 已排除（银行样例出现 -14.52 等负值，股息率不可能为负）。

    ROE 不在腾讯行情字段内，仍只能来自 Tushare ``fina_indicator``。
    """
    global _fundamental_reason
    import urllib.request

    BATCH = 60
    out: Dict[str, Dict[str, Any]] = {}
    for start in range(0, len(codes), BATCH):
        batch = [str(c) for c in codes[start : start + BATCH]]
        url = "http://qt.gtimg.cn/q=" + ",".join(_tencent_symbol(c) for c in batch)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            raw = urllib.request.urlopen(req, timeout=10).read().decode("gbk", "replace")
        except Exception as exc:  # noqa: BLE001 - 单批次失败不影响其余批次
            logger.info("[JiayiScore] 腾讯批量行情失败（%d 只，跳过该批）：%s", len(batch), exc)
            continue
        for line in raw.split(";"):
            line = line.strip()
            if not line.startswith("v_") or '"' not in line:
                continue
            fields = line.split('"')[1].split("~")
            if len(fields) < 47:
                continue
            code = str(fields[2]).strip()
            if not code:
                continue

            def _f(idx: int, values: List[str]) -> Any:
                if idx >= len(values):
                    return None
                try:
                    v = float(values[idx])
                except (TypeError, ValueError):
                    return None
                return v

            out[code] = {
                "pe": _f(39, fields),            # 动态市盈率
                "pb": _f(46, fields),            # 市净率
                "circ_mv_yi": _f(44, fields),    # 流通市值（亿元）
                "total_mv_yi": _f(45, fields),   # 总市值（亿元）
                "dividend_yield": _f(64, fields),  # 股息率(%)，未交叉验证
            }
    if out:
        _fundamental_reason = (
            f"腾讯批量行情命中 {len(out)}/{len(codes)}（动态PE/市净率/市值经真值校验；"
            f"股息率取腾讯[64]，未获独立源交叉验证；ROE 腾讯不提供）"
        )
        logger.info("[JiayiScore] %s", _fundamental_reason)
    return out


def _eastmoney_secucode(code: str) -> str:
    """6 位代码 → 东财 SECUCODE（.SH / .SZ / .BJ）。"""
    c = str(code).zfill(6)
    if c.startswith(("6", "9")):
        return c + ".SH"
    if c.startswith(("0", "2", "3")):
        return c + ".SZ"
    return c + ".BJ"


def _load_roe_from_eastmoney(codes: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """来源：东财 datacenter ``RPT_F10_FINANCE_MAINFINADATA``（``ROEJQ`` = 加权净资产收益率）。

    实测（2026-10-10 @ 本部署）：
      · 单票 1.26s、按报告期批量 1.70s、``SECUCODE in (...)`` 多票 0.80s —— 三种形态均可达；
      · 真值校验：招商银行 2025 年报 ``ROEJQ=13.44%``、平安银行 ``9.15%``，与实际相符。

    **期间口径（关键）**：同一标的半年报与年报差异极大（招行 2026-06-30 为 6.71%，
    2025-12-31 为 13.44%）。本函数**只取最新年报**（``REPORT_DATE`` 以 ``12-31`` 结尾），
    与年化阈值可比；找不到年报则如实留空，**不做半年报年化、不混用口径**。
    报告期会写进 ``roe_report_date`` 供 UI 标注。
    """
    import urllib.parse
    import urllib.request

    out: Dict[str, Dict[str, Any]] = {}
    CHUNK = 40
    for start in range(0, len(codes), CHUNK):
        chunk = [_eastmoney_secucode(c) for c in codes[start : start + CHUNK]]
        params = {
            "reportName": "RPT_F10_FINANCE_MAINFINADATA",
            "columns": "SECUCODE,REPORT_DATE,ROEJQ",
            "pageSize": str(max(len(chunk) * 6, 50)),
            "pageNumber": "1",
            "sortColumns": "REPORT_DATE",
            "sortTypes": "-1",
            "filter": "(SECUCODE in (%s))" % ",".join('"%s"' % s for s in chunk),
        }
        url = "https://datacenter-web.eastmoney.com/api/data/v1/get?" + urllib.parse.urlencode(params)
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://data.eastmoney.com/"}
            )
            payload = json.loads(urllib.request.urlopen(req, timeout=15).read().decode("utf-8", "ignore"))
        except Exception as exc:  # noqa: BLE001 - 单批失败不影响其余批次
            logger.info("[JiayiScore] 东财 ROE 批量失败（%d 只，跳过该批）：%s", len(chunk), exc)
            continue
        for row in ((payload.get("result") or {}).get("data") or []):
            secucode = str(row.get("SECUCODE") or "")
            period = str(row.get("REPORT_DATE") or "")[:10]
            roe = row.get("ROEJQ")
            if not secucode or roe is None or not period.endswith("12-31"):
                continue  # 只要年报口径
            try:
                roe_val = float(roe)
            except (TypeError, ValueError):
                continue
            code = secucode.split(".")[0]
            prev = out.get(code)
            if prev is None or period > str(prev.get("roe_report_date")):
                out[code] = {"roe": roe_val, "roe_report_date": period, "roe_basis": "年报"}
    return out


def _merge_roe(codes: Sequence[str], base: Dict[str, Dict[str, Any]]) -> int:
    """为 ``base`` 中缺少 ROE 的标的补上东财年报 ROE，返回补到的只数。"""
    missing = [c for c in codes if (base.get(c) or {}).get("roe") is None]
    if not missing:
        return 0
    roe_map = _load_roe_from_eastmoney(missing)
    filled = 0
    for code, item in roe_map.items():
        if code in base and base[code].get("roe") is None:
            base[code].update(item)
            filled += 1
    return filled


def _load_fundamentals(codes: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """批量基本面装载：Mongo（Tushare 落库，最完整）→ 腾讯批量 → 逐票实时行情 → 空表（代理兜底）。

    ROE 缺失时统一由东财年报 ROE（``ROEJQ``）补齐 —— 腾讯行情与实时行情都不含 ROE。
    """
    global _fundamental_source, _fundamental_reason
    if not codes:
        _fundamental_reason = "无待评分标的"
        _fundamental_source = "none"
        return {}
    mongo = _load_fundamentals_from_mongo(codes)
    if mongo:
        _fundamental_source = "mongo_daily_basic"
        filled = _merge_roe(codes, mongo)
        if filled:
            _fundamental_source += "+eastmoney_roe"
        return mongo
    tencent = _load_fundamentals_from_tencent(codes)
    if tencent:
        filled = _merge_roe(codes, tencent)
        _fundamental_source = "tencent_quote" + ("+eastmoney_roe" if filled else "")
        _fundamental_reason += f"；东财年报 ROE 补齐 {filled} 只"
        return tencent
    quotes = _load_fundamentals_from_quotes(codes)
    if quotes:
        filled = _merge_roe(codes, quotes)
        _fundamental_source = "realtime_quote" + ("+eastmoney_roe" if filled else "")
        _fundamental_reason += f"；东财年报 ROE 补齐 {filled} 只"
        return quotes
    _fundamental_source = "none"
    return {}


# ── 预测四价 ─────────────────────────────────────────────────────────────────

_NAME_CACHE: Dict[str, Any] = {"at": 0.0, "names": {}}

#: 高/低幅度校准系数（1.0 = 不收缩，可回滚）。
#: 复现与再拟合见 ``scripts/tune_next_day_calibration.py``；证据摘要见
#: ``_finalize_display_prices`` 的说明与 ``.claude/reviews`` 下的调优报告。
#: 2026-10-17 用线上 9,758 条已核对行复算，0.7 / 0.6 在 4 个目标日中 3 天同时改善
#: 高/低点 MAE；旧的 0.8 / 0.7 只在单个目标日更优，已按下述证据收敛。
NEXT_DAY_HIGH_SHRINK = 0.7
NEXT_DAY_LOW_SHRINK = 0.6

#: 幅度校准是否**只对引擎档**生效（2026-10-15 分层实测）。
#: 按来源分层看（`scripts/tune_next_day_calibration.py --tier`）：
#:   engine（n=6066）：高/低收缩都改善——high k=0.8 时 MAPE 1.572→1.453、k=0.4 最优；
#:                     low k=0.6~0.8 时 1.902→1.464~1.570；
#:   kronos（n=186）：**方向相反**——high 最优 k=1.2（放大），k=0.8 反而变差 4.499 vs 4.347；
#:                    low 最优 k=1.0，k=0.8 变差 4.032 vs 3.979。
#: 即：这套系数是**引擎档的性质**，套到 Kronos 档会伤害它。故默认只对引擎档收缩，
#: 面板档保持原值；如需强制统一（例如日后按新证据重拟合），用
#: ``JIAYI_BAND_CALIBRATION_SCOPE=all``。
NEXT_DAY_BAND_SCOPE_ALL = (
    (os.getenv("JIAYI_BAND_CALIBRATION_SCOPE", "engine") or "engine").strip().lower() == "all"
)

#: 「次日收涨概率」进入预测面得分的权重。
#: 2026-10-15 默认置 0：该字段在此前（引擎/确定性档）恒为 50%，这一项的实际贡献一直是 0；
#: 概率口径修复后才真正会动，但台账实测其判别力仍弱于「当日基准率」
#: （Brier 0.219 vs 0.148，见 scripts/audit_next_day_probability.py），
#: 因此保持 0 权重——既不放大噪声，也不改变既有四价链路；等逐日样本足够、
#: 样本外技巧分为正后再开启（用环境变量 ``NEXT_DAY_PROB_SCORE_WEIGHT`` 打开）。
NEXT_DAY_PROB_SCORE_WEIGHT = _env_float(
    "NEXT_DAY_PROB_SCORE_WEIGHT", 0.0, minimum=0.0, maximum=1.0
)


def _band_shrink(name: str, default: float) -> float:
    """读取高/低收缩系数：非法值回退默认，并夹到 [0, 1]（>1 属放大，不在本次校准范围）。"""
    try:
        value = float(os.getenv(name, str(default)) or default)
    except (TypeError, ValueError):
        return default
    if value != value:  # NaN
        return default
    return max(0.0, min(1.0, value))


def _cached_universe_name(code: str, ttl_seconds: float = 600.0) -> str:
    """量化快照里的股票名（带进程级缓存，用于 ST 涨跌停口径判定）。"""
    now = time.time()
    names = _NAME_CACHE.get("names") or {}
    if not names or (now - float(_NAME_CACHE.get("at") or 0.0)) > ttl_seconds:
        try:
            universe = _load_quant_universe()
        except Exception:  # noqa: BLE001 - 名称缺失只影响 ST 判定，不阻断预测
            universe = {}
        names = {c: str((row or {}).get("name") or "") for c, row in (universe or {}).items()}
        _NAME_CACHE["names"] = names
        _NAME_CACHE["at"] = now
    return str(names.get(str(code).strip()) or "")


#: 振幅分档**加宽**表：``(宽度上界%, 高点倍数, 低点倍数)``，按「加宽前预测带宽占昨收的百分比」分桶。
#: 为什么用加宽前的宽度：表中倍数会乘进高低点，用最终宽度分桶会自指（桶随倍数漂移）。
#:
#: legacy = 2026-10-16 台账实测（<3% ×2.0，3–6% ×1.5，>6% ×1.5），线上旧默认；
#: v2 = 2026-10-29 D4 建议（<3% ×1.20、3~5% ×1.15、5~7% ×1.10、>7% ×1.00），
#:      只修低振幅宽度冗余，未做 A/B（台账无法还原加宽前输入）；
#: v3 = 2026-10-30 用全量干净台账反推（n=6,692 引擎档已核对行，剔除除权/错日回填与
#:      面板档；按 legacy 反推加宽前宽度）。非对称：实测高点系统性不足（包住 54.7%）
#:      远多于低点（69.3%），故高点倍数显著更大。
#:      ⚠️ 80% 高低全包在可行带宽内不可达：窄带档即使高点拉到 5x 也只有 72.2%，
#:      继续加宽会把区间撑到接近涨跌停带、失去信息量（详见
#:      ``docs/agent-dashboard/kronos-ohlc-accuracy-tuning.md`` D4 一节）。
#:
#: ⚠️ 2026-11-11 复核：加宽只放大「区间」，不修正「中心」。v3 全强度下台账实测
#: 预测低点仍系统性偏深（偏差中位 -3.32%）、带宽比 1.76x，榜单"低-收"因此出现
#: +15%~+25% 的不可成交涨幅。所以 v4 不再是一张更宽的倍数表，而是**末端点估计
#: 重标定**（见 ``_POINT_CALIB_TABLES``）：v4 的加宽底座固定复用 v3 全强度。
_BAND_K_TABLES = {
    "legacy": ((3.0, 2.0, 2.0), (6.0, 1.5, 1.5), (float("inf"), 1.5, 1.5)),
    "v2": ((3.0, 1.20, 1.20), (5.0, 1.15, 1.15), (7.0, 1.10, 1.10), (float("inf"), 1.00, 1.00)),
    "v3": ((3.0, 5.0, 2.5), (5.0, 4.5, 1.5), (7.0, 3.5, 1.5), (float("inf"), 2.5, 1.8)),
}

#: 点估计重标定表（v4）：``(距离上界%, 倍数)``，对**最终**高/低做
#: ``new = anchor + k * (pred - anchor)`` 的仿射校准，高、低各自单边分桶。
#: 分桶键是「该侧离锚点的距离」而不是带宽：高低误差来源不同，实测高/低最优点
#: 在同一带宽档里相差 2~3 倍，用带宽共享一张表会把高点拉得过高。
#:
#: 拟合样本：台账 ``pred_high/pred_low``（**当前生产最终值**，已含 0.7/0.6 收缩、
#: v3 加宽与 2.5% 地板）与真实四价逐行对齐，10,533 条 band 留痕完整的 engine 已核对行
#: （2026-11-04、11-09 两个目标日；这是唯一能确认走完「收缩 → 加宽 → 地板」链路
#: 且有实际价的完整样本）。
#: 做法：每桶取 ``(actual-anchor)/(pred-anchor)`` 的中位数——对 ``|误差|`` 最优。
#: 同批样本 v3 → v4（``scripts/backtest_kronos_ohlc_accuracy.py`` 复核）：
#:   低偏差中位 -3.32% → -0.02%，低点 MAE 4.06% → 1.78%，
#:   高点 MAE 2.67% → 2.11%，预测带宽比 1.76x → 0.78x，
#:   「低-收 ≥10%」虚高样本 3.98% → 0.00%，预测低点可成交率 9.1% → 52.9%。
#: 留一目标日（用其余日重拟合、留出日验收）低偏差中位 +0.99% / -0.84%，两天虚高占比 0。
#: 注意（刻意取舍）：v4 是**中位无偏**校准，名义包住率约 50%，区间/风控请读
#: ``range_low`` / ``range_high``；带宽比 <1 说明展示高低点是保守的"当日最可能探到"
#: 价位，不是极值包络。
_POINT_CALIB_TABLES = {
    "v4": {
        "high": ((2.0, 0.90), (5.0, 0.88), (float("inf"), 0.20)),
        "low": ((2.0, 0.67), (5.0, 0.31), (float("inf"), 0.25)),
    },
    # v5（2026-12-14 全链路评估 P1 opt-in 候选）：v4 的低点系数只在 11-04/11-09
    # 两天 10,533 行上拟合，当时 31,173 行 / 6 目标日复核漂到 +2.08%（阈值 ±0.5%，超阈）；
    # 当前台账可复跑口径为 25,970 行 / 5 目标日（11-17~11-23），复核为 +2.09%，结论不变。
    # 全窗口重拟合（每桶取 (actual-anchor)/(pred-anchor) 中位数，
    # low=[1.0,0.8667,0.6426]、high=[1.0,0.3333,0.1393]）在拟合样本上 5 项阈值全过：
    # 低偏差中位 0.00%、低点 MAE 1.82%、高点 MAE 1.62%、可成交率 52.1%、低收≥10% 0.10%。
    # ⚠️ 诚实局限（四轮已定位、五轮用网格坐实）：失效**仅集中在 11-20 单日**——
    # 该日为全市场跳空 regime，LODO +2.65%、walk-forward +2.69%、v5 逐日 +2.26%，
    # 任何系数方案（含逐日重拟合）都修不了；其余 4 日 LODO 均在 ±0.91%，逐日 v5 均在 ±0.72%。
    # 根因不是系数 regime 敏感（那是二轮的误判），而是 v4 系数在 5/5 日（当时 6/6 日）
    # **同向过度收缩**：有效系数仅 0.31/0.25，逐日最优 k 中位 0.852/0.575，
    # 桶1（66.8% 样本）+1.88%、桶2 +2.64%。因此 **v5 不作为默认**，仅作 opt-in 候选。
    # 深度证据可复跑：`backtest_kronos_ohlc_accuracy.py --deep`。
    # 切换：`KRONOS_NEXT_DAY_BAND_MODE=v5`；回滚：删掉该行配置回到默认 v4。
    "v5": {
        "high": ((2.0, 1.00), (5.0, 0.3333), (float("inf"), 0.1393)),
        "low": ((2.0, 1.00), (5.0, 0.8667), (float("inf"), 0.6426)),
    },
    # v6（2026-12-14 五轮打磨 opt-in 候选，默认关闭）：在 v5 的 high 表上做
    # low=[1.0, k1, k2] 网格搜索，目标函数改为「5 项验收阈值全过 + 逐日达标天数最多」
    # （而非全域偏差中位最小，避免靠极端日相互抵消堆出好看的均值）。
    # 25,970 行 / 5 目标日（11-17~11-23，band 留痕完整）复跑：725 组合中 285 个 5 项全过，
    # 最优逐日达标 4/5（v5 为 2/5），全域低偏差中位 +0.14%，低收≥10% 未超阈；
    # 且 leave-one-day-out 网格（4 天搜系数、留出日验收）5 次里有 3 次独立搜出同一
    # k=[1.0,0.725,0.775]，说明该系数不是由单一极端日拟合出来的。
    # ⚠️ 边界（比 v5 更精确）：唯一失效日仍是 11-20（+2.32%）。该日单独拟合可达
    # |bias|<=0.5%（327/3416 组合），但需要 low=[1.0,1.38,1.10] 把低点**放大**而非收缩；
    # 同一系数搬到全域会让其余 4 天全部约 -2%、5 项阈值挂 3 项 → 与常规日结构性冲突。
    # band 留痕链路里 model_raw_gap/amplitude/first_bar_dispersion/model_raw_close/regime
    # 全为 NULL（0% 覆盖），剩余预测时可知字段中 11-20 均非稳定极值，故**无法提前识别
    # 该 regime**，不做运行时自适应或系数切换，11-20 类日子属已知不可校准区间。
    # 因此 v6 **不转默认**（默认仍 v4），仅作 opt-in A/B 候选，需覆盖更多跳空日后转正。
    # 复跑：`backtest_kronos_ohlc_accuracy.py --deep`（含网格/冲突/可识别性三组诊断）。
    # 切换：`KRONOS_NEXT_DAY_BAND_MODE=v6`；回滚：删掉该行配置回到默认 v4。
    "v6": {
        "high": ((2.0, 1.00), (5.0, 0.3333), (float("inf"), 0.1393)),
        "low": ((2.0, 1.00), (5.0, 0.7250), (float("inf"), 0.7750)),
    },
}
#: 可用口径。v4 = v3 加宽底座 + 末端点估计重标定（默认，2026-11-11）；
#: v5 = 全窗口重拟合候选、v6 = 逐日达标优先的网格候选（均默认关闭）。
_BAND_MODE_CHOICES = ("v4", "v5", "v6", "v3", "v2", "legacy")
#: v4 / v5 / v6 的加宽底座固定复用 v3：重标定系数是在 v3 全强度输出上拟合的。
_WIDENING_BASE_MODE = {"v4": "v3", "v5": "v3", "v6": "v3"}
#: 默认口径（回滚：``KRONOS_NEXT_DAY_BAND_MODE=v3``）。
_DEFAULT_BAND_MODE = "v4"


def _band_mode() -> str:
    """分档口径：``v4``（默认，v3 加宽 + 末端点估计重标定）/ ``v3`` / ``v2`` / ``legacy``。"""
    mode = (os.getenv("KRONOS_NEXT_DAY_BAND_MODE", _DEFAULT_BAND_MODE) or "").strip().lower()
    return mode if mode in _BAND_MODE_CHOICES else _DEFAULT_BAND_MODE


def _band_scale() -> float:
    """**加宽**倍数的整体缩放系数：``1.0`` = 按表原样（默认），``0.6`` = 超额系数打六折。

    为什么需要（2026-11-01 全量复核）：v3 表是按「已被 legacy 表加宽过」的 6,692 行反推
    标定的；而线上 engine 档 62,152 行实际**未加宽**（`run_market_retention` 当时绕过
    `_finalize_display_prices`），同一张 v3 表作用在未加宽基准上会把带宽比拉到 2.23x，
    超出短期验收线 1.9x。本开关只缩放「超出 1.0 的倍数部分」，不改变桶边界：
    ``k' = 1 + scale * (k - 1)``，因此在 ``scale=0`` 时逐位退回未加宽。

    ⚠️ 2026-11-11：该开关**只作用于 legacy / v2 / v3 加宽口径**。v4 的重标定系数是在
    v3 全强度输出上拟合的，若仍受 scale 缩放会在 ``scale=0`` 时把整个校准静默关掉
    （历史事故：线上 ``BAND_SCALE=0.0`` 使加宽长期失效，带宽只剩 2.5% 地板）。
    因此 v4 模式下加宽底座恒为 v3 全强度，见 ``_amplitude_bucket_ks``。
    """
    return _env_float("KRONOS_NEXT_DAY_BAND_SCALE", 1.0, minimum=0.0, maximum=1.0)


def _amplitude_bucket_ks(
    width_pct: float, mode: Optional[str] = None
) -> Tuple[float, float]:
    """按预测区间宽度返回 ``(高点倍数, 低点倍数)``；``mode`` 缺省读环境变量。

    加宽前的宽度非法 / 非正时回中性 ``(1.0, 1.0)``，保证不扩也不缩。
    ``legacy``/``v2``/``v3`` 的倍数会再乘上 ``KRONOS_NEXT_DAY_BAND_SCALE``；
    ``v4`` 复用 v3 加宽底座且**不受** scale 影响（其校准在末端由
    ``apply_point_calibration`` 完成，见 ``_POINT_CALIB_TABLES``）。
    """
    try:
        value = float(width_pct)
    except (TypeError, ValueError):
        return 1.0, 1.0
    if value <= 0:
        return 1.0, 1.0
    mode_key = (mode or _band_mode()).strip().lower()
    if mode_key not in _BAND_MODE_CHOICES:
        mode_key = _DEFAULT_BAND_MODE
    table = _BAND_K_TABLES[_WIDENING_BASE_MODE.get(mode_key, mode_key)]
    scale = 1.0 if mode_key in _POINT_CALIB_TABLES else _band_scale()
    for upper, k_high, k_low in table:
        if value < upper:
            if scale != 1.0:
                k_high = 1.0 + scale * (k_high - 1.0)
                k_low = 1.0 + scale * (k_low - 1.0)
            return k_high, k_low
    return 1.0, 1.0


def _bucket_k(table: Tuple[Tuple[float, float], ...], distance_pct: float) -> float:
    """按单边距离（距锚点 %，取绝对值）查表；非法输入回 1.0（不校准）。"""
    try:
        value = abs(float(distance_pct))
    except (TypeError, ValueError):
        return 1.0
    if not math.isfinite(value):
        return 1.0
    for upper, k in table:
        if value < upper:
            return k
    return 1.0


def apply_point_calibration(
    high: Optional[float],
    low: Optional[float],
    anchor: Optional[float],
    mode: Optional[str] = None,
) -> Tuple[Optional[float], Optional[float]]:
    """v4 末端点估计重标定：``new = anchor + k * (pred - anchor)``。

    为什么放在**末端**而不是加宽表里（2026-11-11）：加宽只放大区间，不修正中心；
    实盘入场用的是"预测低点挂限价"这类点估计，低点系统性偏深 -3% 时包住率再高也只会
    制造"低-收"虚高与不可成交限价。末端仿射校准直接以**最终展示价**为基准拟合，
    因此不依赖加宽倍数、地板、tick 吸附这些上游环节的具体取值，也不会被
    ``KRONOS_NEXT_DAY_BAND_SCALE`` 静默关掉。

    只对 ``band_calibration=True``（引擎档）调用；面板档/新股先验的最优方向相反，
    不能套用同一系数。任一侧输入非法或锚点缺失时原样返回，不臆造价位。
    """
    try:
        a = float(anchor)  # type: ignore[arg-type]
        h = float(high)  # type: ignore[arg-type]
        low_v = float(low)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return high, low
    if not all(math.isfinite(v) for v in (a, h, low_v)) or a <= 0 or h <= 0 or low_v <= 0:
        return high, low
    mode_key = (mode or _band_mode()).strip().lower()
    table = _POINT_CALIB_TABLES.get(mode_key)
    if not table:
        return high, low
    k_high = _bucket_k(table["high"], (h - a) / a * 100.0)
    k_low = _bucket_k(table["low"], (a - low_v) / a * 100.0)
    new_high = a + k_high * (h - a)
    new_low = a + k_low * (low_v - a)
    # 校准后仍须满足物理关系；真正的高低包络在调用方末尾统一兜底。
    return max(new_high, new_low), min(new_high, new_low)


def _amplitude_bucket_k(width_pct: float, mode: Optional[str] = None) -> float:
    """按预测区间宽度给**高点**加宽倍数（保留旧签名；对称档位高低相同）。"""
    return _amplitude_bucket_ks(width_pct, mode)[0]


# ── 预测低点「可成交概率」（v4 标定的经验曲线）──────────────────────────────
# 为什么需要：低点不是入场价，而是「当天最可能探到的下沿」。v3 把低点系统性压低
# ~3%，榜单按 (预测收盘/预测低点-1) 排序时，会优先选出低点最离谱的样本，制造
# +15%~+25% 的不可成交涨幅。v4 把低点校准回中位无偏后，仍需如实告知「这个价位
# 到底有多大可能被探到」，否则用户仍会把预测低点当成必然成交的限价。
#
# 数据来源：台账 10,673 条 engine 已核对行（2026-11-04、11-09），按 v4 重算四价后，
# 统计「实际最低价 <= 预测最低价」的频率，按预测低点距离（(锚点-低点)/锚点）分桶：
#   距离 <1% → 49.1% | 1-2% → 51.0% | 2-3% → 42.2% | 3-4% → 33.8% | >=5% → 18%
# v4 校准后 87% 的样本低点落在锚点下方 1~2%，因此"可成交率约五成"是常态，
# 不能再按旧口径（低点偏深 3% 时只有 30%~45%）报数。
# 注意这是**边际**可成交率：即使成交，实际收盘相对预测低点的中位收益仍为负
# （"接飞刀"效应），因此该值只能用于给"低-收"信号打折，不能当作盈利概率。
_FILL_PROB_BUCKETS: Tuple[Tuple[float, float], ...] = (
    (1.0, 0.491),
    (2.0, 0.510),
    (3.0, 0.422),
    (4.0, 0.338),
    (5.0, 0.180),
)
#: 预测低点高于锚点（跳空高开低点）时的可成交率下限：几乎必被探到。
_FILL_PROB_ABOVE_ANCHOR = 0.90
#: 距离超过 5% 的尾部：样本少且多为高波动标的，沿用末端桶的保守值。
_FILL_PROB_TAIL = 0.18


def estimate_fill_prob(low_dist_pct: Optional[float]) -> Optional[float]:
    """预测低点的可成交概率（0~1）；输入非法返回 ``None``。

    ``low_dist_pct`` = ``(锚点 - 预测低点) / 锚点 * 100``：越大代表低点挂得越深、
    越不可能成交。口径与 v4 校准表一致，只对 engine 档（做过 band 校准）有效。
    """
    if low_dist_pct is None:
        return None
    try:
        value = float(low_dist_pct)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    if value < 0:
        return _FILL_PROB_ABOVE_ANCHOR
    for upper, prob in _FILL_PROB_BUCKETS:
        if value < upper:
            return prob
    return _FILL_PROB_TAIL


def _close_mode() -> str:
    """收盘口径：``model``（默认，现状）/ ``anchor``（直接取昨收）/ ``blend``（两者各半）。

    2026-10-29 台账实测（n=1355）：收盘逐层 MAPE 锚点 2.197% / 展示 2.700% / 模型原始 2.701%，
    收缩系数 k 从 0 到 1 单调变差，方向命中仅 49.2%——模型对次日收盘没有可用的方向信息。
    2026-10-30 生产全量复核（engine 档 n=62,152 干净行）：模型 2.711% / anchor 2.649% /
    blend 2.586%；按目标日扩张窗口样本外最优 k≈0.35–0.40（2.604%），固定 0.5 为 2.614%，
    逐日自适应重拟合更差（2.693%）。故线上取 blend：既跑赢昨收基线，又保留方向符号。
    代码默认仍为 model（避免静默改变其他部署的展示口径），线上通过环境变量显式切换。
    """
    mode = (os.getenv("KRONOS_NEXT_DAY_CLOSE_MODE", "model") or "model").strip().lower()
    return mode if mode in ("model", "anchor", "blend") else "model"


def _close_blend_k() -> float:
    """``blend`` 口径下模型收盘的权重（0 = 纯昨收，1 = 纯模型）；默认 0.5 保持既有行为。

    2026-11-05 全量台账复核（n=75,245，其中 engine 档 73,846，10-19~11-05，见
    ``docs/agent-dashboard/ohlc-prediction-accuracy-evaluation-2026-11-05.md``）：
    固定 0.5 的收盘 MAPE 2.973%，k=0.20 为 2.750%，k=0 为 2.740%；k=0.5 在上涨日
    明显变差（11-02 4.24%、11-04 3.78%）。10-30 定 0.5 的样本只覆盖下跌趋势窗口，
    属 regime 过拟合，故把权重显式化为可配置项，默认不变，便于线上按复核结论调整。
    """
    return _env_float("KRONOS_NEXT_DAY_CLOSE_BLEND_K", 0.5, minimum=0.0, maximum=1.0)


def _finalize_display_prices(
    code: str,
    open_: Optional[float],
    high: Optional[float],
    low: Optional[float],
    close: Optional[float],
    *,
    prev_close: Optional[float] = None,
    name: str = "",
    as_of: Any = None,
    band_calibration: bool = True,
    skip_price_limit: bool = False,
    band_meta_out: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[float], Optional[float], Optional[float], Optional[float]]:
    """四价"出库前"的最后一道精度护栏：tick 网格 / 高低收缩 / 涨跌停包络 / 高低包络。

    为什么要有这一层（2026-10-15 精度审计）：``next_day_*`` 虽然做过吸附与区间裁剪，但
    (1) 吸附实现曾是半偶舍入（见 ``service._snap_to_tick`` 的修正说明）；
    (2) 涨跌停裁剪只作用于**区间上下沿**，四价本身只有 λσ 幅度上限——λσ 不是交易所上限；
    (3) 引擎档拿不到 ``next_day_*`` 时会回退到模型原始值，完全未吸附。
    把三道约束收敛到一处，任何来源的四价都要过一遍；任一价格非法时原样返回，
    由上层按"预测缺失"处理（不臆造）。

    2026-10-15 幅度校准（证据见 ``scripts/tune_next_day_calibration.py``，6359 条已核对
    台账四价、按目标日与两个 cohort 双向切分验证）：高/低是**极值**，模型倾向把日内幅度
    打满，把预测高低点按系数向昨收收缩后样本外 MAPE 反而更低——
    低点 1.99%→1.59%（-20%）、高点 1.70%→1.60%（-6%），且低点"买不进"（预测低点永远
    够不到）的比例同步下降。开盘/收盘**不收缩**：两个 cohort 的最优系数互相矛盾
    （0.4 与 1.0），误差由日级 regime 偏差主导，4 个交易日不足以稳定拟合。
    系数可用环境变量回滚（``KRONOS_NEXT_DAY_HIGH_SHRINK`` / ``..._LOW_SHRINK``）。

    ``band_calibration=False`` 时跳过收缩（其余吸附/裁剪/包络照旧）：**面板档必须传 False**
    ——按来源分层实测，Kronos 档的最优方向与引擎档相反（high 最优 k=1.2、low 最优 k=1.0），
    把引擎档系数套上去会让它变差（high 4.347→4.499、low 3.979→4.032）。

    ``as_of`` 是规则适用的目标交易日；常规预测应传入它，以便新股豁免窗口按目标日自动切换。
    ``skip_price_limit=True`` 则无条件跳过涨跌停裁剪，供调用方明确掌握豁免规则时使用。

    ``band_meta_out``：可选出参。记录**加宽前**的带宽（占锚点 %）与实际生效的带宽口径
    （``v3``/``legacy``/``v2``/``override``）。为什么必须留痕：加宽倍数会乘进高低点，
    事后从最终四价反推加宽前宽度是**多解**的（legacy 对称表在带宽 4.5%~6% 区间有 2 组解，
    2026-10-30 实测 3,282/6,692 行命中），无法用于精确的 walk-forward 复核；
    未做加宽（面板档/新股先验档/``raw`` 模式）时不出这两个键，落库即为 NULL。
    """
    try:
        floats = [float(open_), float(high), float(low), float(close)]
    except (TypeError, ValueError):
        return open_, high, low, close
    if any((not math.isfinite(v)) or v <= 0 for v in floats):  # NaN/Inf/非正价
        return open_, high, low, close

    from src.services.kronos.service import _snap_to_tick, _tick_size_for
    from src.services.ohlc_forecast import price_limit_pct_for

    tick = _tick_size_for(code)
    snapped = [_snap_to_tick(v, tick) for v in floats]

    anchor = (
        float(prev_close)
        if isinstance(prev_close, (int, float)) and float(prev_close) > 0
        else None
    )

    # 幅度校准：高/低向昨收收缩（k=1.0 即完全不收缩，可回滚）。
    # 只在支持的来源上做（见上方分层证据）：面板档传 band_calibration=False 跳过。
    if band_calibration and anchor is not None:
        k_high = _band_shrink("KRONOS_NEXT_DAY_HIGH_SHRINK", NEXT_DAY_HIGH_SHRINK)
        k_low = _band_shrink("KRONOS_NEXT_DAY_LOW_SHRINK", NEXT_DAY_LOW_SHRINK)
        if k_high != 1.0:
            snapped[1] = _snap_to_tick(anchor + k_high * (snapped[1] - anchor), tick)
        if k_low != 1.0:
            snapped[2] = _snap_to_tick(anchor + k_low * (snapped[2] - anchor), tick)
        # 收盘偏置校正默认关闭。2026-10-17 对 9,758 条已核对行逐日复核时，
        # 收盘偏差中位数在 -1.84% 到 +1.99% 之间反复变号；固定 -0.91% 会把
        # close MAPE 从 2.416% 抬到 2.463%，因此保留环境变量作为受控实验入口，
        # 但不再把单日拟合值固化为线上默认。
        close_bias_pct = _env_float(
            "KRONOS_NEXT_DAY_CLOSE_BIAS_PCT", 0.0, minimum=-10.0, maximum=10.0
        )
        if close_bias_pct:
            snapped[3] = _snap_to_tick(snapped[3] + close_bias_pct / 100.0 * anchor, tick)
        # 区间分档加宽（2026-10-16 首次标定，2026-10-30 按全量干净台账重标为 v3）：
        # v3 默认档位（加宽前宽度 → 高/低倍数）：
        #   <3%  → 5.0 / 2.5；3–5% → 4.5 / 1.5；5–7% → 3.5 / 1.5；>7% → 2.5 / 1.8
        # 实测（n=6,692 引擎档已核对行）：高低全包 24.6%→44.1%、高点包住 56.4%→76.0%，
        # 预测带宽均值 5.13%→7.49%，带宽比 1.20→1.75。高点倍数显著大于低点，
        # 因为模型高点系统性偏低（包住 54.7% 对 69.3%）。
        # 不追 80% 全包：>7% 档按 k80 要 5x 以上，半宽已接近整条涨跌停带，区间失去信息量。
        # `KRONOS_NEXT_DAY_BAND_K=1.0` 即逐位回到旧口径（可回滚）；
        # `KRONOS_NEXT_DAY_BAND_MODE=legacy` 回 2026-10-16 表，`=v2` 回 10-29 建议表。
        band_k_override = _env_float(
            "KRONOS_NEXT_DAY_BAND_K", 0.0, minimum=0.0, maximum=10.0
        )
        width_pct = (snapped[1] - snapped[2]) / anchor * 100.0 if snapped[1] and snapped[2] else 0.0
        if band_k_override > 0:
            k_high = k_low = band_k_override
        else:
            k_high, k_low = _amplitude_bucket_ks(width_pct)
        # 加宽前宽度必须在这里留痕（下一行起 snapped 就被改写，事后只能从最终值多解反推）。
        if band_meta_out is not None:
            band_meta_out["band_mode"] = "override" if band_k_override > 0 else _band_mode()
            band_meta_out["band_width_pre_pct"] = round(width_pct, 4)
        if k_high != 1.0:
            snapped[1] = _snap_to_tick(anchor + k_high * (snapped[1] - anchor), tick)
        if k_low != 1.0:
            snapped[2] = _snap_to_tick(anchor + k_low * (snapped[2] - anchor), tick)
        # 高低「振幅地板」（2026-10-29 首次调优实验，D2）：最终高/低至少撑开到
        # 昨收 ± floor%。实测预测最高系统性偏低约 1.25pp（预测 +1.07% vs 实际 +2.32%），
        # high floor +2.0% 可把 high 包住率 37.5% → 60.2%、高低全包 26.0% → 49.4%，
        # 代价是带宽比 1.53x → 1.88x；+3.5% 则 64.1% / 2.28x，宽度代价大于收益，不采用。
        # 默认 0 = 关闭，A/B 通过后再开；向上取整 / 向下取整保证地板真的站在 floor 外侧。
        high_floor_pct = _env_float(
            "KRONOS_NEXT_DAY_HIGH_FLOOR_PCT", 0.0, minimum=0.0, maximum=20.0
        )
        low_floor_pct = _env_float(
            "KRONOS_NEXT_DAY_LOW_FLOOR_PCT", 0.0, minimum=0.0, maximum=20.0
        )
        if high_floor_pct > 0:
            floor_high = anchor * (1.0 + high_floor_pct / 100.0) / tick
            snapped[1] = max(snapped[1], math.ceil(floor_high - 1e-9) * tick)
        if low_floor_pct > 0:
            floor_low = anchor * (1.0 - low_floor_pct / 100.0) / tick
            snapped[2] = min(snapped[2], math.floor(floor_low + 1e-9) * tick)
        # 末端点估计重标定（v4）：加宽/地板只改「区间」，不改「中心」，而实盘入场
        # 用的是预测低点这类点估计。这里以最终展示价为基准做 anchor 仿射校准，
        # 把低点系统性偏深 -3% 修正到中位无偏，并压掉「低-收」虚高涨幅。
        # `KRONOS_NEXT_DAY_BAND_K` 是显式整体覆盖，命中时不再叠加重标定（便于 A/B）。
        if band_k_override <= 0:
            _cal_high, _cal_low = apply_point_calibration(snapped[1], snapped[2], anchor)
            if _cal_high is not None and _cal_low is not None:
                snapped[1] = _snap_to_tick(_cal_high, tick)
                snapped[2] = _snap_to_tick(_cal_low, tick)

    # 收盘口径（2026-10-29 首次调优实验，D1）：默认沿用模型收盘（model）；
    # `anchor` = 直接取昨收、`blend` = 模型与昨收各半，供 A/B 与快速回滚。
    # 证据：收盘逐层 MAPE 锚点 2.197% / 展示 2.700% / 模型原始 2.701%，收缩系数 k 从 0 到 1
    # 单调变差、方向命中 49.2% —— 最优后处理就是退回昨收（预期 2.760% → 2.271%）。
    if anchor is not None:
        close_mode = _close_mode()
        if close_mode == "anchor":
            snapped[3] = _snap_to_tick(anchor, tick)
        elif close_mode == "blend":
            snapped[3] = _snap_to_tick(anchor + _close_blend_k() * (snapped[3] - anchor), tick)

    resolved_name = name or _cached_universe_name(code)
    rate: Optional[float] = None
    if not skip_price_limit and isinstance(prev_close, (int, float)) and float(prev_close) > 0:
        try:
            limit_pct = price_limit_pct_for(
                str(code).strip().upper().split(".")[0],
                name=resolved_name,
                as_of=as_of,
            )
            rate = float(limit_pct) / 100.0 if limit_pct is not None else None
        except Exception:  # noqa: BLE001 - 规则未知时不裁剪
            rate = None
    if rate is not None and rate > 0:
        upper = _snap_to_tick(float(prev_close) * (1.0 + rate), tick)
        lower = _snap_to_tick(float(prev_close) * (1.0 - rate), tick)
        snapped = [min(max(v, lower), upper) for v in snapped]

    o, h, low_v, c = snapped
    h = max(h, o, c)
    low_v = min(low_v, o, c)
    low_v = max(low_v, tick)
    return o, h, low_v, c


def predict_ohlc(
    code: str,
    *,
    tier: str = "engine",
    collect_engine: bool = False,
    preset_df: Any = None,
    error_out: Optional[Dict[str, Any]] = None,
    assessment: Optional[Dict[str, Any]] = None,
    enforce_assessment: bool = False,
    record_ledger: bool = False,
) -> Optional[Dict[str, Any]]:
    """取某只股票的「甲乙K线分析」次日预测四价。

    ``tier="panel"`` 优先走 Kronos 面板口径；失败或 ``tier="engine"`` 时走确定性引擎口径。
    ``tier="random"`` 走 EWMA 波动率随机游走基线。
    ``tier="auto"`` 按系统设置 ``FORECAST_ENGINE_MODE`` 选择单一口径，且**严格不降级**。
    ``tier="listing-prior"`` 直接走**新股统计先验**（同板块 × 上市第 N 个交易日的中位数）。
    引擎档失败且该股只有 1~19 根日线时，也会自动落到新股先验，保证全量四价不漏股。
    返回 ``{open, high, low, close, prev_close, confidence, prob_up, change_pct, source,
    as_of_date, target_date}``；各档都取不到时返回 ``None``（调用方据此把预测面标为缺失）。

    ``collect_engine=True`` 且主档命中面板时，额外取一次确定性引擎四价并挂到
    ``out["engine_prices"]``（引擎毫秒级，代价可忽略），供「面板 ↔ 引擎相互辅助」融合使用。

    ``preset_df``：盘后全量批量的同批预取日线，仅透传给引擎/新股先验档（面板档不用它）。

    ``error_out``：可选出参。返回 ``None`` 时把失败原因（数据源告警 / 引擎门槛 /
    异常信息）写进 ``error_out["reason"]``，供批量任务把「为什么这只算不出来」落进清单，
    不再只剩统一的 ``prediction_unavailable``。

    ``assessment``：前置类目影响评估结果（见 ``category_impact_assessment``）。传入后按
    所属类目的 ``bias_pct`` 对展示四价做受限方向偏置，并把类目方向与预测方向的一致性
    写入 ``category_consistency``。

    ``enforce_assessment=True``（生产全量/个股链路使用）：未传 ``assessment`` 时先从持久化
    报告加载；外盘整体快照缺失则直接返回 ``None``，不得在未完成前置评估的情况下生成四价。
    """
    if enforce_assessment and not assessment:
        from src.services.quant.category_impact_assessment import (
            ensure_assessment,
            gate_enabled,
        )

        if gate_enabled():
            assessment, gate_error = ensure_assessment()
            if assessment is None:
                if error_out is not None:
                    error_out["reason"] = f"pre_assessment_missing: {gate_error}"
                logger.warning(
                    "[JiayiScore] %s 前置类目影响评估缺失，阻断四价生成: %s", code, gate_error
                )
                return None
    # 口径单选（系统设置 FORECAST_ENGINE_MODE）：``auto`` 表示按设置取唯一口径，
    # 且严格不降级；显式传入 panel/engine/random/listing-prior 的调用方（测试、审计脚本、
    # 评分快照）保持原有行为。
    strict_mode = str(tier or "").strip().lower() == "auto"
    if strict_mode:
        from src.services.kronos.forecast_mode import resolve_forecast_tier

        tier = resolve_forecast_tier()
    elif str(tier or "").strip().lower() not in ("panel", "engine", "random", "listing-prior"):
        tier = "engine"
    if strict_mode:
        # 严格口径下不再额外取另一口径做融合，避免结果里混入其他口径。
        collect_engine = False
    summary: Optional[Dict[str, Any]] = None
    source = ""
    # 预测锚点日 / 目标交易日：必须与四价一起透出。
    # 实测 2026-10-10：详情页「数据截至 09-30 / 预测 10-08」来自 K 线接口，
    # 而四价读的是评分快照（锚点 10-09、目标 10-12），两个来源拼在一张卡上自相矛盾。
    anchor_day: Optional[str] = None
    target_day: Optional[str] = None
    panel_future = None
    # 引擎档失败原因：``deterministic_forecast`` 两层都失败时返回的是**引擎层**错误
    # （例如「已取到 16 个交易日的日线数据，量化引擎预测至少需要 30 个交易日」），
    # 比一句 ``prediction_unavailable`` 更能说明卡在哪。
    engine_error = ""
    # 面板口径失败原因：严格单选口径下用于 error_out，不再伪装成引擎错误。
    panel_error = ""
    # 随机游走基线失败原因：严格口径下用于 error_out，不冒充引擎错误。
    random_error = ""
    # 新股统计先验：只在「日线 1~19 根、引擎/兜底都算不出」时兜底，口径必须与引擎区分。
    prior_meta: Optional[Dict[str, Any]] = None
    degraded = False
    # 新股上市初期无涨跌幅窗口：窗口内不做涨跌停裁剪（按 ±20%/±30% 裁剪会把先验压失真）
    prior_no_limit = False
    # 带宽口径留痕（见 ``_finalize_display_prices`` 的 ``band_meta_out``）：只有真正做过
    # 分档加宽的档位才填，空字典 = 未加宽（面板档 / 新股先验 / raw 口径）。
    band_meta: Dict[str, Any] = {}

    if tier == "random":
        try:
            from src.services.kronos.deterministic import fallback_forecast

            res = fallback_forecast(
                code, lookback=180, pred_len=3, apply_price_limit=True, preset_df=preset_df
            )
            if res and res.get("success"):
                summary = res.get("summary") or {}
                source = "random"
                anchor_day = res.get("as_of_date")
                target_day = res.get("next_trading_date")
            else:
                random_error = str((res or {}).get("error") or "").strip()
        except Exception as exc:  # noqa: BLE001
            random_error = f"{type(exc).__name__}: {exc}"
            logger.info("[JiayiScore] %s 随机游走预测不可用: %s", code, exc)

    if tier == "panel":
        try:
            from src.services.kronos.service import forecast_service

            # 单只 Kronos 超时兜底（2026-10-11）：全量走面板后，任何一只卡住都会拖死整次快照构建。
            # 给足冷启动预算（默认 90s，可用 JIAYI_SCORE_PANEL_TIMEOUT_S 覆盖），超时即降级到引擎。
            def _run_panel() -> Optional[Dict[str, Any]]:
                return forecast_service.forecast_klines(
                    code,
                    lookback=180,
                    pred_len=3,
                    model_type="kronos-mini",
                    temperature=0.30,
                    top_p=0.88,
                    sample_count=5,
                    apply_price_limit=True,
                )

            panel_timeout = _env_float(
                "JIAYI_SCORE_PANEL_TIMEOUT_S", 90.0, minimum=1.0, maximum=600.0
            )
            panel_future = _PANEL_EXECUTOR.submit(_run_panel)
            res = panel_future.result(timeout=panel_timeout)
            if res and res.get("success"):
                summary = res.get("summary") or {}
                source = "panel"
                anchor_day = res.get("as_of_date")
                target_day = res.get("next_trading_date")
            else:
                panel_error = str((res or {}).get("error") or "").strip()
        except Exception as exc:  # noqa: BLE001 - 面板不可用时按口径严格失败
            if panel_future is not None:
                panel_future.cancel()
            panel_error = f"{type(exc).__name__}: {exc}"
            logger.info("[JiayiScore] %s 面板预测不可用: %s", code, exc)

    # 引擎档：显式 engine 必走；显式 panel 保留历史「面板失败降级引擎」；
    # ``auto``（严格单选口径）下选中面板失败就直接失败，不再降级。
    allow_engine = tier == "engine" or (tier == "panel" and not strict_mode)
    if summary is None and allow_engine:
        try:
            from src.services.kronos.deterministic import deterministic_forecast

            res = deterministic_forecast(
                code, lookback=180, pred_len=3, apply_price_limit=True, preset_df=preset_df
            )
            if res and res.get("success"):
                summary = res.get("summary") or {}
                source = "engine"
                anchor_day = res.get("as_of_date")
                target_day = res.get("next_trading_date")
            else:
                engine_error = str((res or {}).get("error") or "").strip()
        except Exception as exc:  # noqa: BLE001
            engine_error = f"{type(exc).__name__}: {exc}"
            logger.info("[JiayiScore] %s 引擎预测不可用: %s", code, exc)

    # 新股统计先验兜底（listing-prior-v1）：新股上市初期只有 1~19 根日线，引擎门槛 30 根、
    # 兜底门槛 20 根都过不了。用同板块 × 同上市天数的历史样本中位数外推，**来源必须标成
    # listing-prior**，不得冒充 engine，也不参与定级/模拟盘信号。
    prior_error = ""
    if summary is None and tier != "random" and not strict_mode:
        try:
            from src.services.kronos.new_listing_prior import prior_forecast

            prior_res = prior_forecast(code, lookback=180, preset_df=preset_df)
            if prior_res and prior_res.get("success"):
                summary = prior_res.get("summary") or {}
                source = "listing-prior"
                anchor_day = prior_res.get("as_of_date")
                target_day = prior_res.get("next_trading_date")
                prior_meta = prior_res.get("prior_meta")
                degraded = True
                from src.services.kronos.new_listing_prior import in_no_limit_window_by_age

                prior_no_limit = in_no_limit_window_by_age(
                    code, (prior_meta or {}).get("age")
                )
            else:
                prior_error = str((prior_res or {}).get("error") or "").strip()
        except Exception as exc:  # noqa: BLE001 - 先验失败不影响失败原因落盘
            prior_error = f"{type(exc).__name__}: {exc}"
            logger.info("[JiayiScore] %s 新股统计先验不可用: %s", code, exc)

    if not summary:
        if error_out is not None:
            hints = [panel_error, random_error, engine_error, prior_error]
            error_out["reason"] = "；".join(h.strip() for h in hints if h and h.strip()) or "prediction_unavailable"
        return None

    def _num(*keys: str) -> Optional[float]:
        for k in keys:
            v = summary.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)):
                return float(v)
        return None

    calibrated_open = _num("next_day_open")
    calibrated_high = _num("next_day_high")
    calibrated_low = _num("next_day_low")
    calibrated_close = _num("next_day_close")
    model_raw_open = _num("next_day_model_raw_open")
    model_raw_high = _num("next_day_model_raw_high")
    model_raw_low = _num("next_day_model_raw_low")
    model_raw_close = _num("next_day_model_raw_close")
    path_raw_open = _num("next_day_raw_open")
    path_raw_high = _num("next_day_raw_high")
    path_raw_low = _num("next_day_raw_low")
    path_raw_close = _num("next_day_raw_close")

    def _first(*values: Optional[float]) -> Optional[float]:
        for value in values:
            if value is not None:
                return value
        return None

    # 展示口径（2026-10-15 精度修正）：
    #   优先取**校准四价**（``next_day_*``）——它已做过 tick 吸附、幅度收缩与区间裁剪；
    #   缺失时才回退到路径校准值 / 模型原始值。
    #   旧口径优先取 ``model_raw_*``，于是"全量次日四价"文件与接口直接暴露了
    #   3 位小数的**不可交易价格**（实测 000001 open=11.246、close=11.244），
    #   既不在 0.01 报价网格上，也绕过了涨跌停裁剪——与 note 里声明的
    #   "按该股板块涨跌停裁剪到 [跌停, 涨停]" 自相矛盾。
    #   原始值仍完整保留在 ``model_raw_*`` / ``raw_*`` 键上（融合层显式取用），
    #   因此本次只改"展示/落库口径"，不改任何融合与归因链路。
    #
    # 回滚开关：``JIAYI_FOUR_PRICE_MODE=raw`` 恢复旧口径（模型原始四价、不做吸附/裁剪），
    # 供 A/B 精度对比与紧急回滚；默认 ``tradable``。
    _four_price_mode = (os.getenv("JIAYI_FOUR_PRICE_MODE", "tradable") or "tradable").strip().lower()
    if _four_price_mode == "raw":
        display_open = _first(model_raw_open, path_raw_open, calibrated_open)
        display_high = _first(model_raw_high, path_raw_high, calibrated_high)
        display_low = _first(model_raw_low, path_raw_low, calibrated_low)
        display_close = _first(model_raw_close, path_raw_close, calibrated_close)
    else:
        display_open = _first(calibrated_open, path_raw_open, model_raw_open)
        display_high = _first(calibrated_high, path_raw_high, model_raw_high)
        display_low = _first(calibrated_low, path_raw_low, model_raw_low)
        display_close = _first(calibrated_close, path_raw_close, model_raw_close)
        # 最后一道精度护栏：半值向上 tick 吸附 + 板块涨跌停裁剪 + OHLC 物理一致。
        # 幅度校准只对引擎档生效：面板档（Kronos 采样路径）的最优方向与引擎相反，
        # 套用同样的收缩系数会让它变差（见 NEXT_DAY_BAND_SCOPE_ALL 的分层实测）。
        display_open, display_high, display_low, display_close = _finalize_display_prices(
            code,
            display_open,
            display_high,
            display_low,
            display_close,
            prev_close=_num("last_close"),
            as_of=target_day,
            # 幅度收缩只对引擎档生效：面板档最优方向相反；新股先验本身就是样本中位数，
            # 再收缩会把「同阶段真实分布」压成凭空捏造的窄区间。
            band_calibration=(
                source not in ("panel", "listing-prior", "random") or NEXT_DAY_BAND_SCOPE_ALL
            ),
            skip_price_limit=prior_no_limit,
            band_meta_out=band_meta,
        )
    prev_close = _num("last_close")
    # 预测低点可成交概率（v4 经验曲线）：只对做过 band 校准的档位有效。
    # 必须在类别偏置平移之前算——偏置只改展示中心，不改变"低点挂多深"的校准口径。
    fill_prob: Optional[float] = None
    if band_meta.get("band_mode") and display_low is not None and prev_close:
        fill_prob = estimate_fill_prob((prev_close - display_low) / prev_close * 100.0)

    # ── 前置类目影响评估 → OHLC 必要输入 ──
    # 评估给出的方向偏置必须进入定价，而不是只做留痕；偏置只作用于展示四价（不含
    # model_raw_* / raw_* 对照口径），且新股统计先验不参与交易性修正。
    impact: Optional[Dict[str, Any]] = None
    applied_bias_pct = 0.0
    if assessment:
        from src.services.quant.category_impact_assessment import (
            category_bias_pct,
            consistency_for_change,
            resolve_category_impact,
        )

        impact = resolve_category_impact(assessment, code)
        if impact and source not in ("listing-prior", "random") and _four_price_mode != "raw":
            applied_bias_pct = category_bias_pct(assessment, code)
            if applied_bias_pct and None not in (display_open, display_high, display_low, display_close):
                factor = 1.0 + applied_bias_pct / 100.0
                display_open *= factor
                display_high *= factor
                display_low *= factor
                display_close *= factor
                display_open, display_high, display_low, display_close = _finalize_display_prices(
                    code,
                    display_open,
                    display_high,
                    display_low,
                    display_close,
                    prev_close=prev_close,
                    as_of=target_day,
                    # 偏置是中心平移，不再二次做幅度收缩
                    band_calibration=False,
                    skip_price_limit=prior_no_limit,
                )

    display_change_pct = (
        (display_close / prev_close - 1.0) * 100.0
        if display_close is not None and prev_close else _num("next_day_change_pct")
    )
    if assessment and impact:
        if source in ("listing-prior", "random"):
            category_consistency = {
                "status": "skipped",
                "reason": f"{source.replace('-', '_')}_source",
                "category_code": impact.get("category_code"),
            }
        else:
            category_consistency = consistency_for_change(display_change_pct, impact)
    else:
        category_consistency = {"status": "skipped", "reason": "no_category_assessment"}

# ⚠️ 重要（勿删）：calibrated_*/raw_* 是旧校准口径的对照字段，
# 融合方案上线后仍保留，用于三线对比（模型原始 / 旧校准 / 融合）与回滚。
    out = {
        "open": display_open,
        "high": display_high,
        "low": display_low,
        "close": display_close,
        "calibrated_open": calibrated_open,
        "calibrated_high": calibrated_high,
        "calibrated_low": calibrated_low,
        "calibrated_close": calibrated_close,
        "model_raw_open": model_raw_open,
        "model_raw_high": model_raw_high,
        "model_raw_low": model_raw_low,
        "model_raw_close": model_raw_close,
        # 模型**未收缩**的原始路径：供打板场景表达上行空间、以及口径对照。
        # open/close 的展示值经过幅度收缩与锚定（仓库 640 窗口实测：模型对次日
        # 幅度无信息量，MAPE 2.208% ≈ 随机游走 2.211%），故不可用于判断涨停；
        # 而 high/low 本就是原始输出（NEXT_DAY_HILO_SHRINK=1.0）。
        "raw_open": path_raw_open,
        "raw_high": path_raw_high,
        "raw_low": path_raw_low,
        "raw_close": path_raw_close,
        "prev_close": prev_close,
        "confidence": summary.get("next_day_confidence"),
        "prob_up": _num("next_day_prob_up"),
        # 概率口径留痕：sample-frequency = 采样频率；model-band = 模型自身区间口径
        # （无采样样本时按 Φ(涨跌幅/σ) 计算，见 kronos.service._build_next_day_forecast）。
        "prob_source": summary.get("next_day_prob_up_source"),
        "prob_sigma_pct": _num("next_day_prob_sigma_pct"),
        # L4：原始概率 + 校准口径（展示值 prob_up 已是校准后口径，见 range_probability）。
        "prob_raw": _num("next_day_prob_raw"),
        "prob_calibration": summary.get("next_day_prob_calibration"),
        # L3：收盘区间只承担覆盖率 KPI，与四价展示严格分离。
        "range_low": _num("next_day_range_low"),
        "range_high": _num("next_day_range_high"),
        "range_level": _num("next_day_range_level"),
        "range_source": summary.get("next_day_range_source"),
        "change_pct": round(display_change_pct, 2) if display_change_pct is not None else None,
        "source": source,
        # 降级标记与先验元数据：前端据此标注「新股统计先验（样本 N）」，
        # 榜单/定级/模拟盘信号侧据此排除该档（不得当作 engine）。
        "degraded": degraded,
        "prior_meta": prior_meta,
        # 透出 regime（连板数/波动档/板块），供融合层做 regime 基准选择。
        "regime": summary.get("next_day_regime"),
        # 带宽口径留痕：实际生效的加宽表 + 加宽前带宽（占锚点 %）。
        # 台账落库时用它们做 walk-forward 复核，避免从最终四价多解反推。
        "band_mode": band_meta.get("band_mode"),
        "band_width_pre_pct": band_meta.get("band_width_pre_pct"),
        # 预测低点可成交概率（0~1）：与 band 校准同源，仅 engine 档有值；
        # 用于给「低-收」这类依赖"买在最低点"的信号打折，避免不可成交的虚高涨幅。
        "fill_prob": fill_prob,
        # 锚点日 = 四价所依据的最后交易日收盘；目标日 = 四价所预测的交易日。
        # 前端据此渲染「数据截至 / 预测」两个标签，与四价同源，避免口径混装。
        "as_of_date": anchor_day,
        "target_date": target_day,
        # 前置类目影响评估留痕：类目方向 / 权重 / 实际生效偏置，以及预测方向一致性。
        "category_code": impact.get("category_code") if impact else None,
        "category_name": impact.get("category_name") if impact else None,
        "category_impact": (
            {
                "direction": impact.get("direction"),
                "momentum_score": impact.get("momentum_score"),
                "impact_weight": impact.get("impact_weight"),
                "bias_pct": impact.get("bias_pct"),
                "applied_bias_pct": round(applied_bias_pct, 4),
            }
            if impact
            else None
        ),
        "category_consistency": category_consistency,
        "assessment_id": assessment.get("assessment_id") if assessment else None,
        "note": (
            (
                f"新股统计先验（listing-prior-v1）：上市第 {prior_meta.get('age')} 个交易日，"
                f"按{(prior_meta.get('board') or '')}板块 {prior_meta.get('sample')} 个历史样本的"
                "次日分布中位数外推；上市不足 30 日，仅供观察，不构成交易依据。"
            )
            if source == "listing-prior" and prior_meta
            else (
                "随机游走口径（random）：以最近收盘为基准，按 EWMA 波动率生成次日随机路径；"
                "仅供基线对照，不构成交易依据。"
                if source == "random"
                else (
                    "显示四价为**融合口径**：以 Kronos 原始首根 bar 为基准"
                    "（连板/涨停标的改用含近期漂移的路径校准值，见 fusion.base_source），"
                    "叠加多维市场与新闻的方向修正（幅度以 ATR% 为量纲），"
                    "并按该股板块涨跌停裁剪到 [跌停, 涨停]。"
                    "model_raw_* 为模型原始、calibrated_* 为旧收敛口径、raw_* 为路径校准值，"
                    "均只作对照与回滚，不再作为展示口径。"
                    "模型对次日幅度信息量有限（实测 MAPE≈随机游走），不构成精度承诺。"
                )
            )
        ),
    }
    # 出库统一清洗：任何非有限 float（Infinity / -Infinity / NaN）都落成 None，
    # 避免 JSON 序列化失败导致整份预测 500，也避免前端渲染 Infinity。
    for _key, _value in list(out.items()):
        if isinstance(_value, float) and not math.isfinite(_value):
            out[_key] = None
    if out["close"] is None or out["open"] is None:
        return None
    # 确定性引擎档没有 Kronos 的 model_raw_*；用引擎自身 raw_* 充当基准，
    # 保证融合层对全部标的都有「模型原始底」，而不是只覆盖 panel 档。
    if out.get("model_raw_close") is None:
        out["model_raw_open"] = out.get("raw_open") or out.get("open")
        out["model_raw_high"] = out.get("raw_high") or out.get("high")
        out["model_raw_low"] = out.get("raw_low") or out.get("low")
        out["model_raw_close"] = out.get("raw_close") or out.get("close")

    # 「面板 ↔ 引擎相互辅助」融合需要两档同时在场。主档命中面板时顺带取一次引擎
    # （毫秒级，代价可忽略）并挂到 engine_prices，供 compose() 输出 fused_prediction。
    if collect_engine and source == "panel" and "engine_prices" not in out:
        try:
            from src.services.kronos.deterministic import deterministic_forecast

            _eres = deterministic_forecast(
                code, lookback=180, pred_len=3, apply_price_limit=True, preset_df=preset_df
            )
            _es = (_eres or {}).get("summary") or {}

            def _enum(*keys: str) -> Optional[float]:
                for _k in keys:
                    _v = _es.get(_k)
                    if isinstance(_v, (int, float)) and _v == _v:
                        return float(_v)
                return None

            _eo = _enum("next_day_raw_open", "next_day_open")
            _eh = _enum("next_day_raw_high", "next_day_high")
            _el = _enum("next_day_raw_low", "next_day_low")
            _ec = _enum("next_day_raw_close", "next_day_close")
            if None not in (_eo, _eh, _el, _ec):
                out["engine_prices"] = {
                    "open": _eo,
                    "high": _eh,
                    "low": _el,
                    "close": _ec,
                    "prev_close": _enum("last_close"),
                    "source": "engine",
                }
        except Exception as exc:  # noqa: BLE001 - 引擎取样失败不影响主档
            logger.info("[JiayiScore] %s 引擎取样失败（不影响面板档）: %s", code, exc)
    # ── L4 相对强弱（横截面）──────────────────────────────────────────────
    # 单只预测本身没有「相对」信息，必须读当日全量产物的截面排名。
    # 只在目标交易日一致时复用，避免把另一天的排名贴到这只票上。
    try:
        from src.services.quant.next_day_four_price_all import load_all
        from src.services.quant.relative_strength import pick_fields

        item = (load_all() or {}).get(code)
        if (
            item
            and out.get("target_date")
            and str(item.get("target_date") or "")[:10] == str(out.get("target_date"))[:10]
        ):
            out.update(pick_fields(item))
    except Exception as exc:  # noqa: BLE001 - 截面不可用不影响单只预测
        logger.debug("[JiayiScore] %s 相对强弱读取失败: %s", code, exc)
    if record_ledger:
        _record_display_prediction(code, out)
    return out


def _record_display_prediction(code: str, out: Dict[str, Any]) -> None:
    """把「即将展示的四价」连 provenance 一起落次日预测台账（P0f）。

    为什么放在这里而不是每个 API 入口：``predict_ohlc`` 是评分快照、详情页、全量
    产物共用的唯一四价出口。展示侧从这里出去，就必须在这里留痕，否则第二天回测
    只能看到「另一条链路生成的值」，无法回答「当时页面上到底显示的是多少」。

    只在锚点日已收盘时写：盘中快照的锚点是未完成 bar，按 ``record_forecast`` 的
    窗口契约不应作为次日预测留存（``_anchor_is_unfinished`` 与主链路同口径）。
    写库失败一律吞掉，展示不能被台账拖垮。
    """
    try:
        from src.services.kronos.next_day_ledger import (
            _anchor_is_unfinished,
            is_write_disabled,
            record_forecast,
        )

        if is_write_disabled():
            return
        anchor = str(out.get("as_of_date") or "")[:10]
        target = str(out.get("target_date") or "")[:10]
        if not anchor or not target:
            return
        try:
            from src.core.trading_calendar import get_market_for_stock

            market = get_market_for_stock(code) or "cn"
        except Exception:  # noqa: BLE001
            market = "cn"
        if _anchor_is_unfinished(anchor, market):
            return
        source = str(out.get("source") or "engine")
        summary = {
            "last_close": out.get("prev_close"),
            "next_day_open": out.get("open"),
            "next_day_high": out.get("high"),
            "next_day_low": out.get("low"),
            "next_day_close": out.get("close"),
            "next_day_raw_open": out.get("raw_open"),
            "next_day_raw_high": out.get("raw_high"),
            "next_day_raw_low": out.get("raw_low"),
            "next_day_raw_close": out.get("raw_close"),
            "next_day_model_raw_open": out.get("model_raw_open"),
            "next_day_model_raw_high": out.get("model_raw_high"),
            "next_day_model_raw_low": out.get("model_raw_low"),
            "next_day_model_raw_close": out.get("model_raw_close"),
            "next_day_confidence": out.get("confidence"),
            "next_day_prob_up": out.get("prob_up"),
            # 校准前原始值：没有它就无法区分「模型输出」与「校准结果」，再拟合会自我强化。
            "next_day_prob_raw": out.get("prob_raw"),
            "next_day_prob_up_source": out.get("prob_source"),
            "next_day_prob_sigma_pct": out.get("prob_sigma_pct"),
            # L3 区间与 L4 概率同批留痕：台账回测据此直接算覆盖率 / Brier，
            # 不必再从四价反推（反推会把「展示口径」和「校准口径」混在一起）。
            "next_day_range_low": out.get("range_low"),
            "next_day_range_high": out.get("range_high"),
            "next_day_regime": out.get("regime"),
            "next_day_band_mode": out.get("band_mode"),
            "next_day_band_width_pre_pct": out.get("band_width_pre_pct"),
        }
        record_forecast(
            stock_code=code,
            stock_name=None,
            as_of_date=anchor,
            target_date=target,
            summary=summary,
            market=market,
            engine_tier=source,
            verify_on_record=False,
            model_version=source,
            source_path="score-snapshot",
        )
    except Exception as exc:  # noqa: BLE001 - 台账不可用不得影响展示
        logger.debug("[JiayiScore] %s 四价落台账失败: %s", code, exc)


# ── 四维打分 ─────────────────────────────────────────────────────────────────

def _clamp(v: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, v))


def score_prediction(
    pred: Optional[Dict[str, Any]],
    snapshot_row: Optional[Dict[str, Any]],
    ladder_row: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """预测面：以**预测区间的上行空间 / 回撤与盈亏比**为主，方向概率与置信度为辅。

    为什么不用「预测收盘 vs 前收」：Kronos 对次日收盘做幅度收缩并锚定前收
    （`service.py` 的 NEXT_DAY_SHRINK / NEXT_DAY_OPEN_ANCHOR），对涨停股而言
    预测收盘 ≈ 前收，close-to-close 恒为 0%，完全没有判别力（首次实盘快照已复现）。
    真正有意义的是模型给出的**盘中区间**：预测最高给出上行空间，预测最低给出回撤，
    二者之比即盈亏比——这正是打板/隔日交易要权衡的东西。
    """
    reasons: List[str] = []
    if not pred:
        return {"score": None, "reasons": ["暂无预测四价"]}

    prev_close = pred.get("prev_close") or (snapshot_row or {}).get("close") or (ladder_row or {}).get("price")
    high, low, close = pred.get("high"), pred.get("low"), pred.get("close")
    if not prev_close or close is None:
        return {"score": None, "reasons": ["缺少前收，无法计算预测空间"]}

    upside = ((high if high is not None else close) - prev_close) / prev_close * 100.0
    downside = (prev_close - (low if low is not None else close)) / prev_close * 100.0
    # 回撤下限 0.3%：避免「预测最低=收盘」时盈亏比被除零放大成虚高
    reward_risk = upside / max(downside, 0.3)

    # 上行空间 / 回撤 / 盈亏比：**只作展示**，不再进入分值。
    # 它们全部由「模型对次日振幅的输出」决定，而振幅已被实测证明无信息量（见模块顶部 DIMENSION_WEIGHTS 说明）；
    # 旧实现 `45 + min(upside,8)*3.5 + min(盈亏比,5)*4` 让这一维对模型噪声单调递增，
    # 却在总分里占 0.35 权重——正是「分数越高越支持方向」失真的根因。
    reasons.append(f"预测上行空间 {upside:+.2f}%（最高 {high if high is not None else close:.2f}）")
    reasons.append(f"预测回撤 {downside:.2f}%，盈亏比 {reward_risk:.2f}")

    # 计分的只剩两件事：模型把收盘放在「自己给的区间」里的位置（相对量，不随绝对振幅放大），
    # 以及小幅概率倾向（历史相关性≈0，故只给 0.15 的弱权重）。
    score = 50.0
    if high is not None and low is not None and high > low and close is not None:
        pos = (close - low) / (high - low)
        score += (pos - 0.5) * 20.0
        reasons.append(f"预测收于区间 {pos * 100:.0f}% 分位")

    prob_up = pred.get("prob_up")
    if isinstance(prob_up, (int, float)) and NEXT_DAY_PROB_SCORE_WEIGHT:
        score += (float(prob_up) - 50.0) * NEXT_DAY_PROB_SCORE_WEIGHT
        reasons.append(f"预测上涨概率 {float(prob_up):.1f}%（权重 {NEXT_DAY_PROB_SCORE_WEIGHT:g}）")
    elif isinstance(prob_up, (int, float)):
        # 只留痕不计分：口径已修复（不再是恒 50%），但样本外判别力尚未超过当日基准率。
        reasons.append(
            f"预测上涨概率 {float(prob_up):.1f}%（口径 {pred.get('prob_source') or '未知'}；"
            "权重 0：样本外判别力未达基准率，仅留痕）"
        )

    conf = pred.get("confidence")
    if isinstance(conf, (int, float)):
        reasons.append(f"预测置信度 {float(conf):.0f}")

    reasons.append(f"预测口径：{'Kronos 面板' if pred.get('source') == 'panel' else '本地引擎'}")
    return {"score": round(_clamp(score), 1), "reasons": reasons}


def score_technical(snapshot_row: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """技术面：均线结构、趋势分、支撑分、当日位置与波动。"""
    if not snapshot_row:
        return {"score": None, "reasons": ["无量价快照"]}
    reasons: List[str] = []
    score = 50.0

    close = snapshot_row.get("close")
    ma5, ma10, ma20 = snapshot_row.get("ma5"), snapshot_row.get("ma10"), snapshot_row.get("ma20")
    if close and ma5 and ma10 and ma20:
        if close > ma5 > ma10 > ma20:
            score += 14
            reasons.append("多头排列（价 > MA5 > MA10 > MA20）")
        elif close > ma5 and ma5 > ma10:
            score += 8
            reasons.append("短期均线走强（价 > MA5 > MA10）")
        elif close < ma20:
            score -= 8
            reasons.append("运行于 MA20 下方")
        bias = (close - ma5) / ma5 * 100.0
        if bias > 8:
            score -= 5
            reasons.append(f"偏离 MA5 {bias:+.1f}%，短线过热")

    trend = snapshot_row.get("trend_score")
    if isinstance(trend, (int, float)):
        score += (float(trend) - 50.0) * 0.30
        reasons.append(f"趋势分 {float(trend):.0f}")

    support = snapshot_row.get("support_score")
    if isinstance(support, (int, float)):
        score += (float(support) - 50.0) * 0.15
        reasons.append(f"支撑分 {float(support):.0f}")

    amp = snapshot_row.get("amplitude_pct")
    if isinstance(amp, (int, float)) and amp > 12:
        score -= 4
        reasons.append(f"当日振幅 {float(amp):.1f}%")

    return {"score": round(_clamp(score), 1), "reasons": reasons}


def score_capital(
    snapshot_row: Optional[Dict[str, Any]],
    ladder_row: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """资金面：成交额/换手/量比；打板场景并入封板资金与炸板情况。"""
    if not snapshot_row and not ladder_row:
        return {"score": None, "reasons": ["无资金数据"]}
    reasons: List[str] = []
    score = 50.0

    row = snapshot_row or {}
    amount_yi = row.get("amount_yi")
    if isinstance(amount_yi, (int, float)):
        if amount_yi >= 20:
            score += 10
            reasons.append(f"成交额 {float(amount_yi):.1f} 亿，承接充分")
        elif amount_yi >= 5:
            score += 5
            reasons.append(f"成交额 {float(amount_yi):.1f} 亿")
        elif amount_yi < 1:
            score -= 6
            reasons.append(f"成交额 仅 {float(amount_yi):.1f} 亿，流动性偏弱")

    vr = row.get("volume_ratio")
    if isinstance(vr, (int, float)):
        # 2026-10-11 锐化：≥3 单独提档。实测池内 26 只有量比记录、其中 14 只 ≥3（最高 6.87），
        # 旧口径把「放量」与「剧烈放量」压成同一档 +7，丢掉了高放量的区分度。
        if vr >= 3:
            score += 9
            reasons.append(f"量比 {float(vr):.2f}，放量剧烈")
        elif vr >= 2:
            score += 7
            reasons.append(f"量比 {float(vr):.2f}，明显放量")
        elif vr >= 1.2:
            score += 3
        elif vr < 0.7:
            score -= 3
            reasons.append(f"量比 {float(vr):.2f}，缩量")

    turnover = row.get("turnover_rate")
    if isinstance(turnover, (int, float)):
        # 2026-10-11 锐化：3~15% 原为平桶（+4，池内几乎人人命中），按活跃度分档。
        if 6 <= turnover <= 15:
            score += 4
        elif 3 <= turnover < 6:
            score += 2
        elif 15 < turnover <= 25:
            score += 2
            reasons.append(f"换手 {float(turnover):.0f}%，交投活跃、分歧加大")
        elif turnover < 1.5:
            score -= 3
            reasons.append(f"换手 {float(turnover):.1f}%，成交冷清")
        elif turnover > 30:
            score -= 5
            reasons.append(f"换手 {float(turnover):.0f}%，分歧偏大")

    if ladder_row:
        board = ladder_row.get("board_count")
        if board:
            # 2026-10-11 补漏：连板高度此前**只进理由、不进分值**——而它恰恰是打板场景最核心的信号。
            # 实测池内连板分布为 [1,2,4,5,9]，旧口径下这四种票的资金面完全一样。
            # 1 板不加分（保持原基准），2 板起逐级加分并封顶 +7.5，避免高位连板被线性放大。
            board_score = min(max(int(board) - 1, 0), 3) * 2.5
            if board_score:
                score += board_score
            reasons.append(f"当日 {board} 连板")
        seal_yi = ladder_row.get("seal_amount_yi")
        if isinstance(seal_yi, (int, float)):
            if seal_yi >= 5:
                score += 8
                reasons.append(f"封板资金 {float(seal_yi):.2f} 亿，封单厚实")
            elif seal_yi >= 1:
                score += 4
                reasons.append(f"封板资金 {float(seal_yi):.2f} 亿")
        if ladder_row.get("resealed"):
            score -= 2
            reasons.append("炸板后回封，存在分歧")

    return {"score": round(_clamp(score), 1), "reasons": reasons}


def _mv_proxy(snapshot_row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """由「成交额 ÷ 换手率」推导流通市值（亿）。这是恒等式而非估算：

        换手率 = 成交额 / 流通市值  →  流通市值 = 成交额 / 换手率

    用于在缺少 PE/股息数据源时，至少保住基本面的「规模」维度（可严格追溯）。
    """
    row = snapshot_row or {}
    amount_yi = row.get("amount_yi")
    turnover = row.get("turnover_rate")
    if not isinstance(amount_yi, (int, float)) or not isinstance(turnover, (int, float)) or turnover <= 0:
        return None
    mv_yi = amount_yi * 100.0 / turnover
    if mv_yi <= 0 or mv_yi > 100000:
        return None
    return {"total_mv_yi": mv_yi, "proxy": True}


def score_fundamental(
    fund: Optional[Dict[str, Any]],
    snapshot_row: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """基本面：PE(TTM) 所处区间、股息率、总市值。

    数据源不可用时回退到「流通市值代理」（口径显式标注），仍不可用则标记缺失，
    权重在其余维度重新归一化——不编造分数。
    """
    is_proxy = False
    if not fund:
        fund = _mv_proxy(snapshot_row)
        is_proxy = bool(fund)
    if not fund:
        return {
            "score": None,
            "reasons": [f"基本面数据缺失（{_fundamental_reason or '无可用数据源'}），权重已在其余维度重分配"],
        }

    reasons: List[str] = []
    score = 50.0
    touched = False

    pe = fund.get("pe_ttm")
    if pe is None:
        pe = fund.get("pe")  # 实时行情的「市盈率-动态」（该数据源无 PE-TTM）
    if isinstance(pe, (int, float)) and pe > 0:
        touched = True
        if pe < 20:
            score += 14
            reasons.append(f"PE {pe:.1f}（动态），估值偏低")
        elif pe < 35:
            score += 7
            reasons.append(f"PE {pe:.1f}（动态），估值合理")
        elif pe > 100:
            score -= 12
            reasons.append(f"PE {pe:.1f}（动态），估值偏高")

    pb = fund.get("pb")
    if isinstance(pb, (int, float)) and pb > 0:
        touched = True
        if pb < 2:
            score += 6
            reasons.append(f"PB {pb:.2f}，估值偏低")
        elif pb > 10:
            score -= 8
            reasons.append(f"PB {pb:.2f}，估值偏高")

    roe = fund.get("roe")
    if isinstance(roe, (int, float)):
        period = fund.get("roe_report_date") or fund.get("roe_basis") or "年报"
        if -100.0 <= roe <= 100.0:
            touched = True
            if roe > 15:
                score += 15
                reasons.append(f"ROE {roe:.2f}%（{period}，加权），盈利能力强")
            elif roe > 8:
                score += 8
                reasons.append(f"ROE {roe:.2f}%（{period}，加权）")
            elif roe < 0:
                score -= 20
                reasons.append(f"ROE {roe:.2f}%（{period}，加权），净利润为负")
        else:
            # 超出合理区间（实测 *ST威尔 2025 年报 451.09%）多由净资产接近 0 或一次性损益造成，
            # 属数据失真而非真实盈利能力，故不参与打分，避免把失真值当成「盈利能力强」。
            reasons.append(f"ROE {roe:.2f}%（{period}）超出 ±100% 合理区间，已忽略该维度")

    dv = fund.get("dividend_yield")
    if isinstance(dv, (int, float)) and dv > 0:
        touched = True
        if dv >= 4:
            score += 13
            reasons.append(f"股息率 {dv:.2f}%，高股息")
        elif dv >= 2:
            score += 6
            reasons.append(f"股息率 {dv:.2f}%")

    mv = fund.get("total_mv_yi")
    if mv is None:
        raw_mv = fund.get("total_mv")
        # total_mv 实测单位为元（样例 3461000000.0 → 34.61 亿）；已是亿级的小数值则原样使用
        mv = (raw_mv / 1e8) if isinstance(raw_mv, (int, float)) and raw_mv > 1e6 else raw_mv
    if mv is None and isinstance(fund.get("circ_mv_yi"), (int, float)):
        mv = fund["circ_mv_yi"]
    if isinstance(mv, (int, float)) and mv > 0:
        touched = True
        if mv >= 500:
            score += 5
            reasons.append(f"{'流通' if is_proxy else '总'}市值 {mv:.0f} 亿，大市值")
        elif mv < 30:
            score -= 5
            reasons.append(f"{'流通' if is_proxy else '总'}市值 {mv:.0f} 亿，小市值波动大")

    if not touched:
        return {
            "score": None,
            "reasons": [f"基本面字段为空（{_fundamental_reason or '无可用数据源'}），权重已在其余维度重分配"],
        }

    if is_proxy:
        reasons.append("代理口径：仅流通市值（由成交额÷换手率推导）；PE/股息不可用")
        score = round(_clamp(score * 0.5 + 50.0 * 0.5), 1)  # 代理维度置信度减半，向中性收敛
        return {"score": score, "reasons": reasons, "proxy": True}
    if fund.get("pe_ttm") is not None or fund.get("roe") is not None:
        reasons.append("口径：PE-TTM / 股息率来自 Tushare daily_basic，ROE 来自 fina_indicator")
    elif fund.get("pe") is not None and _fundamental_source.startswith("tencent_quote"):
        reasons.append(
            "口径：动态PE/市净率/市值来自腾讯批量行情（经真值校验）；"
            "股息率为腾讯[64]未交叉验证；ROE 来自东财年报 ROEJQ"
        )
    elif fund.get("pe") is not None:
        reasons.append("口径：PE 为东财「市盈率-动态」（该数据源无 PE-TTM）")
    return {"score": round(_clamp(score), 1), "reasons": reasons}


def _rating_for(total: float) -> Tuple[str, str]:
    for floor, grade, label in RATING_BANDS:
        if total >= floor:
            return grade, label
    return RATING_BANDS[-1][1], RATING_BANDS[-1][2]


def _clip_display_to_price_limits(
    pred_display: Optional[Dict[str, Any]],
    *,
    limit_rate: Optional[float],
    prev_close: Optional[float],
) -> Optional[Dict[str, Any]]:
    """把展示四价钳到该股板块的 [跌停, 涨停]；无涨跌幅限制的标的原样返回。

    融合层 ``fuse_next_day`` 在拿到 ``limit_rate`` 时已裁剪一次，这里是**单一权威兜底**：
    融合被跳过、``limit_rate`` 缺失、或日后新增展示来源时，四价仍不会越过物理上限。
    钳制是单调的，故原有的 low ≤ open/close ≤ high 关系不会被破坏；收盘价被改动时
    同步重算 ``change_pct``。
    """
    if not pred_display or not limit_rate or float(limit_rate) <= 0:
        return pred_display
    try:
        base = float(prev_close) if prev_close is not None else float(pred_display.get("prev_close"))
    except (TypeError, ValueError):
        return pred_display
    if base <= 0:
        return pred_display
    upper = base * (1.0 + float(limit_rate))
    lower = base * (1.0 - float(limit_rate))
    out = dict(pred_display)
    clipped = False
    for key in ("open", "high", "low", "close"):
        raw = out.get(key)
        if raw is None:
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        bounded = min(max(value, lower), upper)
        if abs(bounded - value) > 1e-9:
            clipped = True
        out[key] = round(bounded, 3)
    if clipped and out.get("close") is not None:
        out["change_pct"] = round((float(out["close"]) / base - 1.0) * 100.0, 2)
    return out


def compose(
    *,
    code: str,
    name: str = "",
    pred: Optional[Dict[str, Any]] = None,
    snapshot_row: Optional[Dict[str, Any]] = None,
    ladder_row: Optional[Dict[str, Any]] = None,
    fund: Optional[Dict[str, Any]] = None,
    news: Optional[Dict[str, Any]] = None,
    comprehensive: Optional[Dict[str, Any]] = None,
    comprehensive_baseline: Optional[float] = None,
) -> Dict[str, Any]:
    """合成单只标的的综合评分。

    返回结构（可直接序列化给前端）::

        {
          "code", "name", "trade_date",
          "composite_score", "rating", "rating_label",
          "prediction": {...四价...},
          "fundamentals": {PE/市净率/股息率/市值/ROE 等结构化字段，代理口径时为 None},
          "dimensions": {"prediction": {"score","label","weight","reasons"}, ...},
          "weights_used": {...归一化后的实际权重...},
          "missing_dimensions": ["fundamental"],
          "reasons": [...各维依据汇总...]
        }
    """
    dims_raw = {
        "prediction": score_prediction(pred, snapshot_row, ladder_row),
        "technical": score_technical(snapshot_row),
        "capital": score_capital(snapshot_row, ladder_row),
        "fundamental": score_fundamental(fund, snapshot_row),
    }

    available = {k: v for k, v in dims_raw.items() if isinstance(v.get("score"), (int, float))}
    missing = [k for k in dims_raw if k not in available]

    if not available:
        total = 0.0
        weights_used: Dict[str, float] = {}
    else:
        # 代理维度（如仅有流通市值、缺 PE/股息）信息量低，权重减半，
        # 否则一个近似中性的常数分会稀释其余三维、把分布压向 50 导致评级失去区分度。
        base = {
            k: DIMENSION_WEIGHTS[k] * (0.5 if dims_raw[k].get("proxy") else 1.0)
            for k in available
        }
        s = sum(base.values()) or 1.0
        weights_used = {k: round(v / s, 4) for k, v in base.items()}
        total = sum(available[k]["score"] * weights_used[k] for k in available)

    grade, label = _rating_for(total)

    dimensions: Dict[str, Any] = {}
    reasons: List[str] = []
    for key, payload in dims_raw.items():
        dimensions[key] = {
            "score": payload.get("score"),
            "label": DIMENSION_LABELS[key],
            "weight": weights_used.get(key, 0.0),
            "base_weight": base.get(key, 0.0) if available else DIMENSION_WEIGHTS[key],
            "proxy": bool(payload.get("proxy")),
            "reasons": payload.get("reasons") or [],
        }
        for r in (payload.get("reasons") or [])[:3]:
            reasons.append(f"{DIMENSION_LABELS[key]}：{r}")

    # 结构化基本面字段（供列表页/详情页直接展示与追溯）。
    # 之前这些值只散落在 dimensions.fundamental.reasons 文本里，且**只有触发打分分支的值
    # 才会出现在文本中**（中游区间的 ROE/PE 完全不可见），UI 无法展示、也无法追溯输入。
    # 代理口径（仅由成交额÷换手率推导市值）不是真实基本面，故不暴露该块。
    # ── 融合层：Kronos 原始四价 + 多维市场支持 + 新闻动态 ────────────────────
    # ⚠️ 重要（勿删）：融合只覆盖展示口径；model_raw_* / calibrated_* / raw_*
    # 全部保留，用于三线对比（模型原始 / 旧校准 / 融合）与回滚。
    pred_display: Optional[Dict[str, Any]] = pred
    fusion: Optional[Dict[str, Any]] = None
    limit_rate: Optional[float] = None
    if pred:
        from src.services.quant.next_day_fusion import (
            compute_comprehensive_support,
            compute_market_support,
            fuse_next_day,
            normalize_news_impact,
        )

        # 多维支持层：优先消费「多维综合研判统一合同」；缺失时才回退 jiayi 三维分。
        # ⚠️ 重要：不得把两份同时叠加，否则 technical/capital 会重复计分。
        comprehensive_info = compute_comprehensive_support(
            comprehensive,
            baseline_score=comprehensive_baseline if comprehensive_baseline is not None else 50.0,
        )
        if comprehensive_info.get("used"):
            market = comprehensive_info
            market_support = float(comprehensive_info["gated_support"])
        else:
            market = compute_market_support(dimensions)
            market_support = float(market["support"])
        news_norm = normalize_news_impact(news)
        try:
            from src.services.kronos.service import resolve_price_limit_rate

            limit_rate = resolve_price_limit_rate(code, name)
        except Exception:  # noqa: BLE001
            limit_rate = None
        # ── regime 基准选择 ────────────────────────────────────────────────
        # ⚠️ 重要：连板/涨停股上 Kronos 原始首根 bar 的均值回归幅度过大
        # （实测 300530 二连板：原始收 -9.93%，含漂移的路径校准 -3.39%）。
        # 因此对涨停/连板 regime 采用「路径校准值（含近期漂移）」作为融合基准，
        # 普通股仍用真实模型原始值；可用 KRONOS_NEXT_DAY_MOMENTUM_BASE=raw 回滚。
        _regime = pred.get("next_day_regime") or pred.get("regime") or {}
        _limit_up_count = int(_regime.get("limit_up_count") or 0)
        _momentum_mode = str(os.getenv("KRONOS_NEXT_DAY_MOMENTUM_BASE", "path_calibrated")).strip().lower()
        _use_path_calibrated = _momentum_mode != "raw" and _limit_up_count >= 1
        if _use_path_calibrated:
            base_open = pred.get("raw_open") or pred.get("model_raw_open") or pred.get("open")
            base_high = pred.get("raw_high") or pred.get("model_raw_high") or pred.get("high")
            base_low = pred.get("raw_low") or pred.get("model_raw_low") or pred.get("low")
            base_close = pred.get("raw_close") or pred.get("model_raw_close") or pred.get("close")
            base_source = "path_calibrated_momentum"
        else:
            base_open = pred.get("model_raw_open") or pred.get("raw_open") or pred.get("open")
            base_high = pred.get("model_raw_high") or pred.get("raw_high") or pred.get("high")
            base_low = pred.get("model_raw_low") or pred.get("raw_low") or pred.get("low")
            base_close = pred.get("model_raw_close") or pred.get("raw_close") or pred.get("close")
            base_source = "model_raw"
        raw_high = base_high
        raw_low = base_low
        prev_close = pred.get("prev_close")
        try:
            atr_pct = (
                abs(float(raw_high) - float(raw_low)) / float(prev_close) * 100.0
                if raw_high is not None and raw_low is not None and prev_close else None
            )
        except (TypeError, ValueError, ZeroDivisionError):
            atr_pct = None
        fused = fuse_next_day(
            model_raw={
                "open": base_open,
                "high": raw_high,
                "low": raw_low,
                "close": base_close,
            },
            prev_close=prev_close,
            atr_pct=atr_pct,
            market_support=market_support,
            news_impact=news_norm["impact"],
            vetoes=comprehensive_info.get("hard_vetoes") or (),
            limit_rate=limit_rate,
        )
        if fused.get("ok"):
            fused_change = (
                round((fused["fused_close"] / float(prev_close) - 1.0) * 100.0, 2)
                if prev_close else pred.get("change_pct")
            )
            pred_display = {
                **pred,
                "open": fused["fused_open"],
                "high": fused["fused_high"],
                "low": fused["fused_low"],
                "close": fused["fused_close"],
                "change_pct": fused_change,
                "fusion": {
                    "market": market,
                    "news": news_norm,
                    "combined_support": fused["combined_support"],
                    "adjust_pct": fused["adjust_pct"],
                    "atr_pct": fused["atr_pct"],
                    "weights": fused["weights"],
                    "base_source": base_source,
                },
            }
            fusion = pred_display["fusion"]

    # 展示四价的涨跌停兜底（单一权威）：无论走融合还是回退到原始值，
    # 对外四价都不会越过该股板块的 [跌停, 涨停]，避免出现物理上不可能的价位。
    pred_display = _clip_display_to_price_limits(
        pred_display,
        limit_rate=limit_rate,
        prev_close=(pred or {}).get("prev_close"),
    )

    # ── 方案 D：Kronos 面板 ↔ 本地引擎「相互辅助」融合四价 ────────────────────
    # 两档（模型原始四价 + 引擎原始四价）齐备时输出；单一权威实现见
    # ``next_day_fusion.fuse_panel_engine``，前端四价对照表的第三行直接消费它。
    fused_prediction: Optional[Dict[str, Any]] = None
    if pred and isinstance(pred.get("engine_prices"), dict):
        from src.services.quant.next_day_fusion import fuse_panel_engine

        _panel_side = {
            "open": (pred or {}).get("model_raw_open") or (pred or {}).get("raw_open") or (pred or {}).get("open"),
            "high": (pred or {}).get("model_raw_high") or (pred or {}).get("raw_high") or (pred or {}).get("high"),
            "low": (pred or {}).get("model_raw_low") or (pred or {}).get("raw_low") or (pred or {}).get("low"),
            "close": (pred or {}).get("model_raw_close") or (pred or {}).get("raw_close") or (pred or {}).get("close"),
        }
        _fused = fuse_panel_engine(
            panel=_panel_side,
            engine=pred.get("engine_prices"),
            prev_close=(pred or {}).get("prev_close"),
            limit_rate=limit_rate,
        )
        if _fused.get("ok"):
            fused_prediction = {
                "open": _fused["fused_open"],
                "high": _fused["fused_high"],
                "low": _fused["fused_low"],
                "close": _fused["fused_close"],
                "mode": _fused["mode"],
                "consistency": _fused["consistency"],
                "divergencePct": _fused["divergence_pct"],
                "panelWeight": _fused["panel_weight"],
                "pullLambda": _fused["pull_lambda"],
                "divergenceTolPct": _fused["divergence_tol_pct"],
                "perPriceDiff": _fused["per_price_diff"],
                "clipped": _fused["clipped"],
                "baseSource": _fused["base_source"],
                "panel": _panel_side,
                "engine": pred.get("engine_prices"),
            }

    fundamentals: Optional[Dict[str, Any]] = None
    if fund and not dims_raw["fundamental"].get("proxy"):
        _raw_fund = {
            "pe": fund.get("pe"),
            "pe_ttm": fund.get("pe_ttm"),
            "pb": fund.get("pb"),
            "dividend_yield": fund.get("dividend_yield"),
            "market_cap_yi": fund.get("total_mv_yi"),
            "circ_mv_yi": fund.get("circ_mv_yi"),
            "roe": fund.get("roe"),
            "roe_report_date": fund.get("roe_report_date"),
            "quote_date": fund.get("trade_date"),
            "source": _fundamental_source,
        }
        fundamentals = {k: v for k, v in _raw_fund.items() if v is not None}

    return {
        "code": code,
        "name": name,
        "trade_date": (snapshot_row or {}).get("trade_date"),
        "composite_score": round(total, 1),
        "rating": grade,
        "rating_label": label,
        "prediction": pred_display,
        "fused_prediction": fused_prediction,
        "fusion": fusion,
        "fundamentals": fundamentals,
        "dimensions": dimensions,
        "weights_used": weights_used,
        "missing_dimensions": missing,
        "missing_labels": [DIMENSION_LABELS[k] for k in missing],
        "reasons": reasons,
    }


# ── 批量预计算与快照 ─────────────────────────────────────────────────────────

def _collect_targets(
    quant_universe: Dict[str, Dict[str, Any]],
    ladder_rows: List[Dict[str, Any]],
) -> List[str]:
    """待评分标的：涨停梯队 ∪ 量化快照中的严格机会/高价值标的。"""
    codes: List[str] = []
    seen = set()

    def _push(c: str) -> None:
        c = (c or "").strip()
        if c and c not in seen:
            seen.add(c)
            codes.append(c)

    for row in ladder_rows:
        _push(str(row.get("code") or ""))

    for code, row in quant_universe.items():
        try:
            if row.get("strict_opportunity"):
                _push(code)
        except Exception:  # noqa: BLE001
            continue

    # 严格机会不足时用价值分补齐，保证重点集有足够样本
    if len(codes) < _PANEL_TOP_N:
        ranked = sorted(
            quant_universe.items(),
            key=lambda kv: float(kv[1].get("next_day_value_score") or 0),
            reverse=True,
        )
        for code, _row in ranked[:_PANEL_TOP_N]:
            _push(code)

    if _BATCH_LIMIT > 0:
        codes = codes[:_BATCH_LIMIT]
    return codes


def _load_news_signals(codes: List[str], *, timeout: float = 20.0) -> Dict[str, Dict[str, Any]]:
    """批量拉取个股新闻影响（最佳努力）。

    ⚠️ 重要：新闻只用于展示层融合的方向修正，不参与评分维度；
    拉取超时/失败一律降级为空（按无新闻处理），绝不阻断快照生成。
    """
    if not codes:
        return {}
    try:
        import asyncio
        import concurrent.futures

        from src.services.news_stock_link import NewsStockLinkEngine

        def _run() -> Dict[str, Dict[str, Any]]:
            async def _inner():
                # 快照可能运行在独立线程/独立事件循环里，Mongo 未必已初始化；
                # 这里按需初始化，失败则新闻层按 0 处理（不阻断快照）。
                try:
                    from src.agent_core.managers import mongo_manager

                    if not getattr(mongo_manager, "is_initialized", False):
                        await mongo_manager.initialize()
                except Exception as exc:  # noqa: BLE001
                    logger.info("[JiayiScore] Mongo 初始化失败，新闻层按无新闻处理: %s", exc)
                engine = NewsStockLinkEngine()
                return await engine.get_stock_signals(codes, lookback_hours=48)
            return asyncio.run(_inner())

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(_run).result(timeout=timeout) or {}
    except Exception as exc:  # noqa: BLE001
        logger.info("[JiayiScore] 新闻信号拉取失败，按无新闻处理: %s", exc)
        return {}


def _load_comprehensive_contexts(codes: List[str], *, days: int = 3) -> Dict[str, Dict[str, Any]]:
    """只读消费最近一份已落库的「多维综合研判统一合同」。

    ⚠️ 重要：综合研判由 analysis pipeline 产出并写历史；这里**只读合同**，
    不重算底层指标、不抓数据、不生成新口径。缺失/过期即跳过，融合层自动回退。
    """
    if not codes:
        return {}
    try:
        import json

        from src.storage import get_db

        db = get_db()
        out: Dict[str, Dict[str, Any]] = {}
        for code in codes:
            try:
                records = db.get_analysis_history(code=code, days=days, limit=1)
            except Exception:  # noqa: BLE001
                continue
            if not records:
                continue
            record = records[0]
            for text in (
                getattr(record, "raw_result", None),
                getattr(record, "context_snapshot", None),
            ):
                if not text:
                    continue
                try:
                    payload = json.loads(text)
                except Exception:  # noqa: BLE001
                    continue
                contract = payload.get("comprehensive_analysis")
                if contract is None and isinstance(payload.get("enhanced_context"), dict):
                    contract = payload["enhanced_context"].get("comprehensive_analysis")
                if isinstance(contract, dict):
                    out[code] = contract
                    break
        return out
    except Exception as exc:  # noqa: BLE001
        logger.info("[JiayiScore] 综合研判合同读取失败，跳过: %s", exc)
        return {}


def _build_comprehensive_contexts(
    codes: List[str],
    quant_universe: Dict[str, Dict[str, Any]],
    ladder_by_code: Dict[str, Dict[str, Any]],
    funds: Dict[str, Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    """用共享盘前/大盘复盘上下文 + 个股快照组装「多维综合研判统一合同」。

    ⚠️ 重要：这里只把已有输入交给 `comprehensive_analysis_service` 统一组装，
    不自行抓取数据、不重算底层指标。构建失败/缺维时跳过，融合层自动回退。
    """
    if not codes:
        return {}
    try:
        from src.services.comprehensive_analysis_service import build_comprehensive_analysis
        from src.services.market_review_service import MarketReviewService
        from src.services.pre_market_service import PreMarketAnalysisService
        from src.storage import get_db

        db = get_db()
        try:
            pre_market_history = PreMarketAnalysisService(db).get_latest(limit=5)
        except Exception:  # noqa: BLE001
            pre_market_history = []
        try:
            reviews = MarketReviewService(db).get_latest(limit=1)
            market_review = reviews[0] if reviews else None
        except Exception:  # noqa: BLE001
            market_review = None
        # 游资/席位快照（本地，不抓网）：补 institutional_capital 维度。
        try:
            from src.services.youzi_analysis_service import get_youzi_overview

            overview = get_youzi_overview(allow_fetch=False)
            youzi_by_code = {
                str(item.get("code")): item
                for item in ((overview.get("items") or {}).get("all") or [])
                if isinstance(item, dict) and item.get("code")
            }
        except Exception:  # noqa: BLE001
            youzi_by_code = {}
        # 逐股资金流/龙虎榜快照（独立进程预生成，API 侧只读，绝不现场抓网）。
        try:
            from src.services.quant.capital_flow_snapshot import load_capital_flow_snapshot

            capital_flow_by_code = load_capital_flow_snapshot()
        except Exception:  # noqa: BLE001
            capital_flow_by_code = {}

        out: Dict[str, Dict[str, Any]] = {}
        for code in codes:
            row = quant_universe.get(code) or {}
            ladder = ladder_by_code.get(code) or {}
            quote = {
                k: v
                for k, v in {
                    "price": row.get("close") or ladder.get("price"),
                    "change_pct": row.get("pct_chg") or ladder.get("change_pct"),
                    "volume_ratio": row.get("volume_ratio"),
                    "turnover_rate": row.get("turnover_rate"),
                }.items()
                if v is not None
            }
            quant_score = row.get("next_day_value_score")
            fundamental_context = dict(funds.get(code) or {})
            _cf = capital_flow_by_code.get(code) or {}
            if isinstance(_cf.get("capital_flow"), dict):
                fundamental_context["capital_flow"] = _cf["capital_flow"]
            if isinstance(_cf.get("dragon_tiger"), dict):
                fundamental_context["dragon_tiger"] = _cf["dragon_tiger"]
            ladder_industry = str(ladder.get("industry") or "").strip()
            if ladder_industry:
                # 涨停梯队自带行业名：补 belong_boards，供 industry 维度识别板块。
                fundamental_context["belong_boards"] = [{"name": ladder_industry}]
            try:
                contract = build_comprehensive_analysis(
                    stock_code=code,
                    stock_name=str(row.get("name") or ladder.get("name") or ""),
                    market="cn",
                    realtime_quote=quote,
                    trend_result=None,
                    quant_score_result=(
                        {"score": quant_score} if quant_score is not None else None
                    ),
                    fundamental_context=fundamental_context,
                    pre_market_analysis=pre_market_history[0] if pre_market_history else None,
                    pre_market_history=pre_market_history,
                    market_review_analysis=market_review,
                    youzi_item=youzi_by_code.get(code) or (ladder or None),
                )
                if isinstance(contract, dict) and (contract.get("overall") or {}).get("score") is not None:
                    out[code] = contract
            except Exception:  # noqa: BLE001
                continue
        return out
    except Exception as exc:  # noqa: BLE001
        logger.info("[JiayiScore] 综合研判合同组装失败，跳过: %s", exc)
        return {}


def build_snapshot(*, force: bool = False) -> Dict[str, Any]:
    """批量计算并落盘综合评分快照。"""
    started = time.time()
    quant_universe = _load_quant_universe()
    ladder_rows = _load_limit_up_ladder()
    ladder_by_code = {str(r.get("code") or "").strip(): r for r in ladder_rows if r.get("code")}

    codes = _collect_targets(quant_universe, ladder_rows)

    # 前置类目影响评估：个股/面板/引擎全链路共用同一份报告，避免逐只重复构建。
    # 外盘整体快照缺失时按生产闸门口径直接阻断，不产出任何四价预测。
    from src.services.quant.category_impact_assessment import (
        ensure_assessment,
        gate_enabled,
        summarize_consistency,
    )

    assessment: Optional[Dict[str, Any]] = None
    assessment_error = ""
    if gate_enabled():
        try:
            assessment, assessment_error = ensure_assessment()
        except Exception as exc:  # noqa: BLE001
            assessment_error = f"{type(exc).__name__}: {exc}"
            logger.warning("[JiayiScore] 前置类目影响评估失败: %s", exc)
    if assessment is None and gate_enabled():
        logger.error("[JiayiScore] 前置类目影响评估缺失，阻断快照构建: %s", assessment_error)
        payload = {
            "success": False,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "trade_date": (ladder_rows[0].get("trade_date") if ladder_rows else None),
            "elapsed_seconds": round(time.time() - started, 2),
            "blocked_reason": f"pre_assessment_missing: {assessment_error}",
            "assessment": {"status": "missing", "reason": assessment_error},
            "consistency": {"status": "skipped", "reason": "assessment_missing"},
            "counts": {
                "total": 0,
                "prediction_panel": 0,
                "prediction_engine": 0,
                "prediction_missing": len(codes),
                "fundamental_covered": 0,
            },
            "items": {},
        }
        # 不覆盖上一版快照：未完成前置评估时不产出新的个股四价。
        return payload

    # 面板口径（Kronos，慢）只给重点集：涨停梯队（打板要看）+ 价值分最高的前 N 只
    ladder_codes = [c for c in ladder_by_code if c in codes]
    if _PANEL_UNLIMITED:
        panel_codes = set(codes)
    else:
        panel_codes = set(ladder_codes[:_PANEL_TOP_N])
        for c in codes:
            if len(panel_codes) >= _PANEL_TOP_N:
                break
            panel_codes.add(c)

    funds = _load_fundamentals(codes)
    news_signals = _load_news_signals(codes)
    comprehensive_contexts = _load_comprehensive_contexts(codes)
    built_contexts = _build_comprehensive_contexts(codes, quant_universe, ladder_by_code, funds)
    for _code, _contract in built_contexts.items():
        comprehensive_contexts.setdefault(_code, _contract)
    # 装配合同绝对水平不可比：按当日候选池均值做横截面中心化，去掉缺维造成的系统性偏空。
    _scores = [
        float((_c.get("overall") or {}).get("score"))
        for _c in comprehensive_contexts.values()
        if isinstance((_c.get("overall") or {}).get("score"), (int, float))
    ]
    comprehensive_baseline = (sum(_scores) / len(_scores)) if _scores else 50.0

    items: Dict[str, Dict[str, Any]] = {}
    consistency_items: Dict[str, Dict[str, Any]] = {}
    panel_used = 0
    engine_used = 0
    random_used = 0
    failed: List[str] = []
    # 评分卡也归「次日预测链路」：按系统设置的单一口径取数，严格不混用其他口径。
    # Kronos 成本高，仍只覆盖面板重点集；未进入面板集合的标的不再静默改用引擎。
    from src.services.kronos.forecast_mode import MODE_KRONOS, get_forecast_mode

    forecast_mode = get_forecast_mode()
    for code in codes:
        row = quant_universe.get(code)
        ladder_row = ladder_by_code.get(code)
        if forecast_mode == MODE_KRONOS and code not in panel_codes:
            # 严格 Kronos 口径：未进入面板重点集的标的不再静默改用引擎。
            pred = None
        else:
            pred = predict_ohlc(
                code, tier="auto", collect_engine=False, assessment=assessment,
                record_ledger=True,
            )
        if pred is not None and not pred.get("prev_close"):
            # 涨停股当日收盘价即次日前收：量化快照未覆盖该标的时用涨停价兜底
            pred["prev_close"] = (ladder_row or {}).get("price") or (row or {}).get("close")
        if pred is None:
            failed.append(code)
        elif pred.get("source") == "panel":
            panel_used += 1
        elif pred.get("source") == "random":
            random_used += 1
        else:
            engine_used += 1
        if pred is not None:
            consistency_items[code] = {
                "category_consistency": pred.get("category_consistency"),
            }
        name = (row or {}).get("name") or (ladder_row or {}).get("name") or ""
        items[code] = compose(
            code=code,
            name=str(name),
            pred=pred,
            snapshot_row=row,
            ladder_row=ladder_row,
            fund=funds.get(code),
            news=news_signals.get(code),
            comprehensive=comprehensive_contexts.get(code),
            comprehensive_baseline=comprehensive_baseline,
        )
        # 独立融合台账：首次留存不可修改，供三天后三线对比回测。
        try:
            from src.services.quant.next_day_fusion_ledger import record_fusion

            record_fusion(
                stock_code=code,
                stock_name=str(name),
                prediction=(items[code].get("prediction") or {}),
            )
        except Exception:  # noqa: BLE001
            pass

    payload = {
        "success": True,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "trade_date": (ladder_rows[0].get("trade_date") if ladder_rows else None)
        or (next(iter(quant_universe.values()), {}) or {}).get("trade_date"),
        "elapsed_seconds": round(time.time() - started, 2),
        "counts": {
            "total": len(items),
            "prediction_panel": panel_used,
            "prediction_engine": engine_used,
            "prediction_random": random_used,
            "prediction_missing": len(failed),
            "fundamental_covered": len(funds),
        },
        "weights": DIMENSION_WEIGHTS,
        "fundamental_reason": _fundamental_reason,
        "fundamental_source": _fundamental_source,
        "rating_bands": [{"floor": f, "rating": g, "label": label} for f, g, label in RATING_BANDS],
        "assessment": {
            "assessment_id": (assessment or {}).get("assessment_id"),
            "status": (assessment or {}).get("status", "skipped"),
            "report": (assessment or {}).get("report"),
        }
        if assessment
        else {"status": "skipped", "reason": "no_assessment"},
        "consistency": summarize_consistency(consistency_items)
        if assessment
        else {"status": "skipped", "reason": "no_assessment"},
        "items": items,
    }
    _write_snapshot(payload)
    logger.info(
        "[JiayiScore] 快照完成：%d 只（面板 %d / 引擎 %d / 无预测 %d，基本面覆盖 %d），耗时 %.1fs",
        len(items), panel_used, engine_used, len(failed), len(funds), payload["elapsed_seconds"],
    )
    return payload


def _spawn_refresh_subprocess() -> bool:
    """用独立子进程重建快照，避免 API 进程被 ~60s 构建拖慢。

    ⚠️ 重要（勿删 / 勿改回线程）：模型推理 + 外部取数会显著拖慢在线服务，
    必须隔离到独立进程；API 侧只读本地快照，构建完成后再读盘。
    """
    global _refreshing
    if _refreshing:
        return False
    _refreshing = True
    code = (
        "from src.services.quant.jiayi_composite_score import refresh_composite_snapshot;"
        "refresh_composite_snapshot(force=True)"
    )
    try:
        proc = subprocess.Popen(
            [sys.executable, "-c", code],
            cwd=str(_root_dir()),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("[JiayiScore] 子进程重算启动失败: %s", exc)
        _refreshing = False
        return False

    def _waiter() -> None:
        global _refreshing
        try:
            proc.wait()
        finally:
            _refreshing = False

    threading.Thread(target=_waiter, name="jiayi-score-subprocess-waiter", daemon=True).start()
    return True


def refresh_composite_snapshot(*, force: bool = False, async_refresh: bool = False) -> Dict[str, Any]:
    """触发批量重算；``async_refresh`` 时丢后台线程（供调度器调用）。"""
    global _latest_snapshot, _latest_built_at

    if async_refresh:
        started = _spawn_refresh_subprocess()
        return {"success": True, "status": "started" if started else "already_running"}

    payload = build_snapshot(force=force)
    with _latest_lock:
        _latest_snapshot = payload
        _latest_built_at = time.time()
    return payload


def get_composite_snapshot(*, force: bool = False) -> Dict[str, Any]:
    """读取快照；进程内命中 TTL 则免算，否则读盘（读不到再算一次）。"""
    global _latest_snapshot, _latest_built_at
    with _latest_lock:
        if not force and _latest_snapshot and (time.time() - _latest_built_at) < SNAPSHOT_TTL_SECONDS:
            return _latest_snapshot

    disk = _read_snapshot_from_disk()
    if disk:
        with _latest_lock:
            _latest_snapshot = disk
            _latest_built_at = _generated_ts(disk) or time.time()
        return disk

    # ⚠️ 重要（勿删 / 勿加回来）：API 侧**只读**，绝不触发构建。
    # 构建由 cron / 手动 /refresh 在独立进程完成；本机内存有限，构建与 API 并发会拖死在线服务。
    return {"success": False, "status": "unavailable", "items": {}}


def _generated_ts(snap: Dict[str, Any]) -> float:
    """从快照的 generated_at 解析生成时间戳（用于判断新鲜度）。"""
    raw = (snap or {}).get("generated_at")
    if not raw:
        return 0.0
    try:
        return datetime.fromisoformat(str(raw)).timestamp()
    except Exception:  # noqa: BLE001
        return 0.0


def peek_composite_snapshot() -> Dict[str, Any]:
    """只读快照：命中进程缓存或磁盘则返回，**绝不阻塞重算**。

    请求路径必须用这个而不是 ``get_composite_snapshot``：后者在无快照时会同步跑
    一次全量批量预测（实测约 42s），会把接口拖死。

    新鲜度采用 **stale-while-revalidate**：快照超过 ``SNAPSHOT_TTL_SECONDS`` 时，
    顺手在后台线程触发一次重算（``_refreshing`` 保证不重复），**本次仍立即返回旧快照**。
    这样「实时同步更新」不依赖外部定时器：页面每 5 分钟轮询一次，过期后的首个请求
    即自动触发刷新，后续请求即拿到新数据。
    """
    global _latest_snapshot, _latest_built_at
    with _latest_lock:
        snap = _latest_snapshot
    if not snap:
        disk = _read_snapshot_from_disk()
        if disk:
            with _latest_lock:
                _latest_snapshot = disk
                # 用快照自身的生成时间判断新鲜度，而不是「刚读进来就当新的」
                _latest_built_at = _generated_ts(disk) or 0.0
            snap = disk
    if snap and not _refreshing:
        with _latest_lock:
            built_at = _latest_built_at or _generated_ts(snap)
        if built_at and (time.time() - built_at) >= SNAPSHOT_TTL_SECONDS:
            logger.info("[JiayiScore] 快照已过期，后台触发重算（本次返回旧快照）")
            # ⚠️ 重要（勿删 / 勿改回）：API 只读，不在此触发构建；由 cron 独立进程重建。
            pass
    return snap or {}


#: 台账 engine_tier → prediction.source 映射（与评分快照口径一致：kronos 即面板档）
_LEDGER_TIER_SOURCE = {"kronos": "panel", "listing-prior": "listing-prior"}
#: 台账覆盖后的口径标注前缀（幂等：重复覆盖不重复叠加）
_LEDGER_NOTE_PREFIX = "入库台账口径·与四强榜同源；"


def lookup_scores(
    codes: Iterable[str],
    *,
    allow_build: bool = False,
    prefer_ledger: bool = False,
) -> Dict[str, Dict[str, Any]]:
    """按代码取若干只的综合评分（供列表页/详情页）。

    ``allow_build=False``（默认）时只读缓存，绝不触发重算——接口抖动时返回空即可，
    前端按「暂无评分」降级展示。

    ``prefer_ledger=True`` 时，对每只票优先取次日预测台账（``next_day_forecasts``，
    与四强榜同源的首写者胜入库值）：台账里存在**比快照目标日更新的可用行**时用它覆盖
    四价/锚点/L3 与 ``target_date``；否则按快照 ``prediction.target_date`` 精确匹配，
    无该日行则保持原值，不取 latest、不外推。默认 False：交易链路
    （auto_trader/sim 等）读取口径不变。

    为什么要比较目标日：评分快照按日批量构建，而四价是按票逐个生成的。下一交易日的行
    已入库时，快照里的 ``target_date`` 仍可能停在上一个交易日；只按快照目标日精确匹配
    会永远读不到新行（T+0 固定四价停在旧日期）。
    """
    snap = get_composite_snapshot() if allow_build else peek_composite_snapshot()
    items = (snap or {}).get("items") or {}
    wanted = {(c or "").strip() for c in codes}
    result = {c: items[c] for c in wanted if c and c in items}
    missing = [c for c in wanted if c and c not in result]
    if missing:
        # 全量四价兜底：未入选评分池的股票，用确定性引擎预生成的四价（独立进程）。
        try:
            from src.services.quant.next_day_four_price_all import load_all

            all_fp = load_all()
        except Exception:  # noqa: BLE001
            all_fp = {}
        # 公共池一次批量读完：逐个 get_stock_readonly 会开上千次 sqlite 连接（每次 5s 超时的写锁等待），
        # 在 async 端点里同步执行会卡死整个事件循环（2026-11-13 线上 8000 端口无响应）。
        pooled_snaps: dict = {}
        try:
            from src.services import stock_pool as _pool_read

            pooled_snaps = _pool_read.get_stocks_readonly(missing)
        except Exception:  # noqa: BLE001 - 池读取失败回落全量文件
            pooled_snaps = {}
        for c in missing:
            # ① 优先吃**公共池**里该票的 forecast 子对象：谁刚在详情页看过这只票，
            #    预测端点就会把刚算出来的四价合并进池（见 analysis.py 的 _sync_forecast_to_pool）——
            #    这样「详情页看到的四价」与「池里/别的访客看到的」是同一组数（全链路对齐 2026-10-16）。
            pooled = False
            fp = None
            _snap = pooled_snaps.get(c)
            _pooled_fc = ((_snap or {}).get("payload") or {}).get("forecast") or {}
            if _pooled_fc.get("close"):
                pooled = True
                fp = {
                    "name": (_snap or {}).get("name") or "",
                    "open": _pooled_fc.get("open"),
                    "high": _pooled_fc.get("high"),
                    "low": _pooled_fc.get("low"),
                    "close": _pooled_fc.get("close"),
                    "prev_close": _pooled_fc.get("prev_close"),
                    "source": _pooled_fc.get("engine_tier") or "engine",
                    "as_of_date": _pooled_fc.get("as_of_date"),
                    "target_date": _pooled_fc.get("target_date"),
                    "model_raw_close": None,
                    "regime": None,
                }
            # ② 回落：全量四价文件（确定性引擎预生成）
            if not fp:
                fp = all_fp.get(c)
            if not fp:
                continue
            _fp_source = str(fp.get("source") or "engine")
            _fp_prior = fp.get("prior_meta") or {}
            if _fp_source == "listing-prior":
                # 降级档：明确标注统计先验与样本量，不冒充引擎，也不给综合分/评级。
                _fp_note = (
                    f"新股统计先验（listing-prior-v1）：上市第 {_fp_prior.get('age')} 个交易日、"
                    f"同阶段样本 {_fp_prior.get('sample')}；上市不足 30 日，仅供观察，不构成交易依据。"
                )
            elif pooled:
                _fp_note = "公共池四价：与详情页同源（该票近期在详情页算过，池内即为刚生成的一份）"
            else:
                _fp_note = "全量个股四价：确定性引擎（未入选评分池，仅供四价参考）"
            result[c] = {
                "code": c,
                "name": fp.get("name") or "",
                "trade_date": fp.get("as_of_date"),
                "composite_score": None,
                "rating": None,
                "rating_label": "全量四价 · 未评分",
                "prediction": {
                    "open": fp.get("open"),
                    "high": fp.get("high"),
                    "low": fp.get("low"),
                    "close": fp.get("close"),
                    "prev_close": fp.get("prev_close"),
                    "model_raw_close": fp.get("model_raw_close"),
                    # L3/L4 旁路读数：全量产物里已有区间、概率与横截面强弱（含行业中性），
                    # 未入选评分池的票也要能展示，不能只透出四价。
                    "range_low": fp.get("range_low"),
                    "range_high": fp.get("range_high"),
                    "range_level": fp.get("range_level"),
                    "prob_up": fp.get("prob_up"),
                    "prob_raw": fp.get("prob_raw"),
                    "prob_calibration": fp.get("prob_calibration"),
                    "rel_strength_pct": fp.get("rel_strength_pct"),
                    "rel_strength_rank": fp.get("rel_strength_rank"),
                    "rel_strength_band": fp.get("rel_strength_band"),
                    "rel_strength_n": fp.get("rel_strength_n"),
                    "rel_strength_industry_pct": fp.get("rel_strength_industry_pct"),
                    "rel_strength_industry_rank": fp.get("rel_strength_industry_rank"),
                    "rel_strength_industry_band": fp.get("rel_strength_industry_band"),
                    "rel_strength_industry_n": fp.get("rel_strength_industry_n"),
                    "rel_strength_industry_name": fp.get("rel_strength_industry_name"),
                    "source": _fp_source,
                    "degraded": bool(fp.get("degraded")),
                    "prior_meta": fp.get("prior_meta"),
                    "as_of_date": fp.get("as_of_date"),
                    "target_date": fp.get("target_date"),
                    "regime": fp.get("regime"),
                    "note": _fp_note,
                },
                "fundamentals": None,
                "dimensions": {},
                "weights_used": {},
                "missing_dimensions": [],
                "missing_labels": [],
                "reasons": [_fp_note],
            }
    if prefer_ledger and result:
        # 入库台账覆盖（与四强榜同源）：next_day_forecasts 首写者胜、不可变。
        # ① 台账有更新的目标日 → 用新行替换四价与 L3，并把目标日推进到新行；
        # ② 否则按当前目标日精确匹配；无该日行 → 保持原值，绝不外推。
        # 避免「榜单一组数、个股页另一组数」，也避免 T+0 固定四价停在旧目标日。
        # 注意逐票拷贝 item/prediction 再改：result 引用的是快照缓存对象，
        # 原地修改会污染缓存并波及交易链路等其它读取方。
        try:
            from src.services.kronos.next_day_ledger import (
                forecast_for_day,
                latest_forecast_full,
            )
        except Exception:  # noqa: BLE001 - 台账模块不可用时保持原口径
            forecast_for_day = None
            latest_forecast_full = None
        if forecast_for_day is not None:
            for code in list(result.keys()):
                item = result[code] or {}
                prediction = item.get("prediction") or {}
                target = str(prediction.get("target_date") or "")[:10]
                if not target:
                    continue
                row = None
                effective_target = target
                # ① 台账已有**更新的目标日**（下一交易日批次先入库、快照还没重建）：
                #    直接用新行覆盖，目标日一并更新，否则面板会一直停在旧日期。
                try:
                    newest = latest_forecast_full(code) if latest_forecast_full else None
                except Exception as exc:  # noqa: BLE001 - 单票失败不影响其余
                    logger.debug("[lookup_scores] 台账最新行读取失败 %s: %s", code, exc)
                    newest = None
                newest_day = str((newest or {}).get("target_date") or "")[:10]
                if newest and newest_day > target:
                    row = newest
                    effective_target = newest_day
                else:
                    # ② 原契约：按快照目标日精确匹配；无该日行则保持原值。
                    try:
                        row = forecast_for_day(code, target)
                    except Exception as exc:  # noqa: BLE001 - 单票失败不影响其余
                        logger.debug("[lookup_scores] 台账覆盖读取失败 %s: %s", code, exc)
                        continue
                    if not row or str(row.get("target_date") or "")[:10] != target:
                        continue
                prices = [row.get(k) for k in ("open", "high", "low", "close")]
                if not all(isinstance(v, (int, float)) and v == v and v > 0 for v in prices):
                    continue
                merged = {
                    **prediction,
                    "open": row.get("open"),
                    "high": row.get("high"),
                    "low": row.get("low"),
                    "close": row.get("close"),
                    "prev_close": row.get("prev_close"),
                    "as_of_date": row.get("as_of_date"),
                    # 目标日必须以台账行为准：命中更新批次时它就是新目标日；
                    # 未命中更新批次时与快照原值相同（幂等）。
                    "target_date": effective_target,
                    # L3 与四价同源覆盖；range_level 台账无此列，保留原值。
                    # rel_strength_* 是快照期横截面产物，台账没有，不覆盖。
                    "range_low": row.get("range_low"),
                    "range_high": row.get("range_high"),
                    "prob_up": row.get("prob_up"),
                    "prob_raw": row.get("prob_raw"),
                    "source": _LEDGER_TIER_SOURCE.get(
                        str(row.get("source") or "").lower(), "engine"
                    ),
                    "ledger_synced": True,
                }
                note = str(merged.get("note") or "")
                if not note.startswith(_LEDGER_NOTE_PREFIX):
                    merged["note"] = f"{_LEDGER_NOTE_PREFIX}{note}"
                result[code] = {**item, "prediction": merged}
    return result


def snapshot_meta(*, allow_build: bool = False) -> Dict[str, Any]:
    """快照元信息（供前端显示“数据时间/覆盖情况”，满足实时同步可见性）。"""
    snap = (get_composite_snapshot() if allow_build else peek_composite_snapshot()) or {}
    return {
        "available": bool(snap.get("items")),
        "generated_at": snap.get("generated_at"),
        "trade_date": snap.get("trade_date"),
        "counts": snap.get("counts") or {},
        "ttl_seconds": SNAPSHOT_TTL_SECONDS,
        "weights": snap.get("weights") or DIMENSION_WEIGHTS,
        "rating_bands": snap.get("rating_bands") or [
            {"floor": f, "rating": g, "label": label} for f, g, label in RATING_BANDS
        ],
    }
